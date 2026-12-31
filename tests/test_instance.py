from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from cursor_atlas.instance import InstanceServer, instance_file, notify_existing


class InstanceChannelTests(unittest.TestCase):
    def test_switch_skin_command_reaches_running_instance(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {"LOCALAPPDATA": temp}):
            received: list[str] = []
            event = threading.Event()

            def on_action(action: str) -> None:
                received.append(action)
                event.set()

            server = InstanceServer(on_action)
            try:
                self.assertTrue(instance_file().is_file())
                self.assertTrue(notify_existing("switch-skin", timeout=2.0))
                self.assertTrue(event.wait(2.0))
                self.assertEqual(received, ["switch-skin"])
                self.assertTrue(notify_existing("ping", timeout=2.0))
                self.assertEqual(received, ["switch-skin"])
            finally:
                server.close()
            self.assertFalse(instance_file().exists())
            self.assertFalse(notify_existing("switch-skin", timeout=0.2))


if __name__ == "__main__":
    unittest.main()
