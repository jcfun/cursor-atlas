from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cursor_atlas import self_update
from cursor_atlas.updater import UpdateAsset, UpdateResult


GOOD = b"new-verified-binary-" * 4096
BAD = b"tampered" * 4096


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        payload = BAD if self.path.startswith("/bad/") else GOOD
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class SelfUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _result(self, url: str, digest: str) -> UpdateResult:
        asset = UpdateAsset("CursorAtlas-0.8.1-win64-portable.exe", url, len(GOOD), "sha256:" + digest)
        return UpdateResult("update_available", "0.8.0", "0.8.1", release_url="https://github.com/ly15285252659/cursor-atlas/releases/tag/v0.8.1", assets=(asset,))

    def test_candidate_order_prefers_official_api_and_keeps_verified_mirrors(self):
        asset = UpdateAsset("x.exe", "https://github.com/o/r/releases/download/v0.8.1/x.exe", api_url="https://api.github.com/repos/o/r/releases/assets/1")
        urls = self_update.candidate_urls(asset, ["https://mirror.example/"])
        self.assertEqual(urls[0], asset.api_url)
        self.assertEqual(urls[1], asset.url)
        self.assertEqual(urls[2], "https://mirror.example/" + asset.url)
        self.assertEqual(self_update.asset_name_for("0.8.1", "onedir"), "CursorAtlas-0.8.1-win64.zip")
        self.assertEqual(self_update.asset_name_for("0.8.1", "portable"), "CursorAtlas-0.8.1-win64-portable.exe")

    def test_download_records_progress_verifies_sha_and_fails_over_from_corrupt_source(self):
        digest = hashlib.sha256(GOOD).hexdigest()
        bad_url = f"http://127.0.0.1:{self.port}/bad/CursorAtlas-0.8.1-win64-portable.exe"
        good_prefix = f"http://127.0.0.1:{self.port}/"
        progress = []
        with tempfile.TemporaryDirectory() as temp:
            downloaded = self_update.download_update(self._result(bad_url, digest), "portable", progress=lambda got, total: progress.append((got, total)), mirrors=[good_prefix], directory=Path(temp))
            self.assertEqual(downloaded.path.read_bytes(), GOOD)
            self.assertEqual(downloaded.sha256, digest)
            self.assertIn("/http://127.0.0.1:", downloaded.source_url)
            self.assertTrue(progress and progress[-1] == (len(GOOD), len(GOOD)))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(self_update.UpdateInstallError):
                self_update.download_update(self._result(bad_url, "0" * 64), "portable", mirrors=[], directory=Path(temp), timeout=3)

    def test_portable_helper_replaces_target_and_keeps_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "source.exe"
            target = base / "光标图鉴.exe"
            source.write_bytes(b"NEW")
            target.write_bytes(b"OLD")
            plan = {"source": str(source), "target": str(target), "log": str(base / "updates" / "update.log")}
            self_update._install_portable(plan, lambda _text: None)
            self.assertEqual(target.read_bytes(), b"NEW")
            self.assertFalse(source.exists())
            self.assertEqual((base / "updates" / "backup" / "光标图鉴.exe").read_bytes(), b"OLD")

    def test_onedir_helper_updates_changed_files_and_backs_up_old_ones(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            staged = base / "staged"
            target = base / "installed"
            (staged / "_internal").mkdir(parents=True)
            target.mkdir()
            (staged / "CursorAtlas.exe").write_bytes(b"new-exe")
            (staged / "_internal" / "lib.dll").write_bytes(b"new-lib")
            (staged / "_internal" / "added.dat").write_bytes(b"added")
            (target / "CursorAtlas.exe").write_bytes(b"old-exe")
            (target / "_internal").mkdir()
            (target / "_internal" / "lib.dll").write_bytes(b"old-lib")
            (target / "_internal" / "unchanged.txt").write_bytes(b"keep")
            plan = {"source": str(staged), "target_dir": str(target), "log": str(base / "updates" / "update.log")}
            self_update._install_onedir(plan, lambda _text: None)
            self.assertEqual((target / "CursorAtlas.exe").read_bytes(), b"new-exe")
            self.assertEqual((target / "_internal" / "lib.dll").read_bytes(), b"new-lib")
            self.assertEqual((target / "_internal" / "added.dat").read_bytes(), b"added")
            self.assertEqual((target / "_internal" / "unchanged.txt").read_bytes(), b"keep")
            self.assertEqual((base / "updates" / "backup" / "CursorAtlas.exe").read_bytes(), b"old-exe")
            self.assertFalse(list(target.rglob("*.old-update")))


if __name__ == "__main__":
    unittest.main()
