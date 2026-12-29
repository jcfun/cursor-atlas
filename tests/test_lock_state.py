import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cursor_atlas import lock_state
from cursor_atlas.models import ROLE_ORDER


class LockStateTests(unittest.TestCase):
    def test_lock_round_trip_and_unlock(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                roles = {role: str(Path(temp) / f"{role}.ani") for role in ROLE_ORDER}
                saved = lock_state.save_lock("Demo Animated A", 64, roles)
                self.assertTrue(saved.locked)
                loaded = lock_state.read_lock()
                self.assertTrue(loaded.locked)
                self.assertEqual(loaded.scheme_name, "Demo Animated A")
                self.assertEqual(loaded.cursor_size, 64)
                self.assertEqual(loaded.roles, roles)
                self.assertEqual(lock_state.lock_path(), Path(temp) / "CursorAtlas" / "cursor-lock.json")
                self.assertFalse(lock_state.locked_cursor_intact(loaded))
                lock_state.clear_lock()
                self.assertFalse(lock_state.read_lock().locked)
                self.assertFalse(lock_state.lock_path().exists())

    def test_corrupt_lock_is_reported_as_unlocked_error(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                path = lock_state.lock_path()
                path.parent.mkdir(parents=True)
                path.write_text("{broken", encoding="utf-8")
                state = lock_state.read_lock()
                self.assertFalse(state.locked)
                self.assertIn("无法读取", state.error)

    def test_guard_command_uses_background_flag(self):
        self.assertIn("--lock-guard", lock_state.guard_command())


if __name__ == "__main__":
    unittest.main()
