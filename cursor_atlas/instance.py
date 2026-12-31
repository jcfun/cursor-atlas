"""Single-instance channel used by the Windows desktop context-menu entry.

The native IExplorerCommand launches ``CursorAtlas.exe --switch-skin``.  If a
Cursor Atlas window is already open, the short-lived second process sends a
small authenticated message over a loopback-only socket and exits.  The first
process brings its window to the foreground and opens the skin overview.
"""

from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Callable


MUTEX_NAME = "Local\\CursorAtlas.SwitchSkin.SingleInstance.v1"


def instance_file() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "CursorAtlas" / "instance.json"


class InstanceServer:
    def __init__(self, on_action: Callable[[str], None]):
        self._on_action = on_action
        self._stop = threading.Event()
        self._token = secrets.token_hex(24)
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self._sock.settimeout(0.35)
        self._port = int(self._sock.getsockname()[1])
        self._path = instance_file()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temp = self._path.with_name(f".{self._path.name}.{os.getpid()}.tmp")
            temp.write_text(json.dumps({"pid": os.getpid(), "port": self._port, "token": self._token}), encoding="utf-8")
            os.replace(temp, self._path)
        except OSError:
            pass
        self._thread = threading.Thread(target=self._serve, name="cursor-atlas-instance", daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                with conn:
                    conn.settimeout(1.0)
                    payload = conn.recv(4096)
                    request = json.loads(payload.decode("utf-8"))
                    if not isinstance(request, dict) or request.get("token") != self._token:
                        conn.sendall(b'{"ok":false}\n')
                        continue
                    action = str(request.get("action", ""))
                    if action == "switch-skin":
                        self._on_action(action)
                        conn.sendall(b'{"ok":true}\n')
                    elif action == "ping":
                        conn.sendall(b'{"ok":true}\n')
                    else:
                        conn.sendall(b'{"ok":false}\n')
            except (OSError, ValueError, TypeError):
                continue

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            current = json.loads(self._path.read_text(encoding="utf-8"))
            if current.get("token") == self._token:
                self._path.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError):
            pass


def notify_existing(action: str = "switch-skin", timeout: float = 0.8) -> bool:
    """Send *action* to the running instance, returning True when acknowledged."""

    path = instance_file()
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
        port = int(info["port"])
        token = str(info["token"])
        if not (1 <= port <= 65535) or len(token) < 16:
            return False
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
            conn.settimeout(timeout)
            conn.sendall(json.dumps({"token": token, "action": action}).encode("utf-8"))
            response = json.loads(conn.recv(1024).decode("utf-8"))
            return bool(response.get("ok"))
    except (OSError, ValueError, TypeError, KeyError):
        return False


class LaunchMutex:
    """Serializes simultaneous ``--switch-skin`` starts during app startup."""

    def __init__(self) -> None:
        self.handle: int | None = None
        self.already_existed = False
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
            self.handle = int(handle) if handle else None
            self.already_existed = ctypes.get_last_error() == 183

    def close(self) -> None:
        if self.handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.handle))
            except Exception:
                pass
            self.handle = None


def acquire_switch_launch_mutex(wait_for_existing: float = 6.0) -> LaunchMutex | None:
    """Return an owned LaunchMutex, or None when an existing window was notified."""

    if notify_existing("switch-skin"):
        return None
    mutex = LaunchMutex()
    if mutex.already_existed:
        deadline = time.monotonic() + wait_for_existing
        while time.monotonic() < deadline:
            if notify_existing("switch-skin"):
                mutex.close()
                return None
            time.sleep(0.15)
        # The previous owner may be shutting down; try once more to become owner.
        mutex.close()
        mutex = LaunchMutex()
    return mutex
