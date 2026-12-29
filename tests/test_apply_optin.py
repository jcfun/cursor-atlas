import os
import shutil
import unittest
import winreg

from cursor_atlas.applier import _capture_registry, apply_scheme, data_root, restore_snapshot, undo_apply
from cursor_atlas.catalog import scan_catalog
from cursor_atlas.win_cursors import read_active_cursors


@unittest.skipUnless(os.environ.get("CURSOR_ATLAS_RUN_APPLY_TESTS") == "1", "opt-in per-user apply integration")
class ApplyIntegrationTest(unittest.TestCase):
    def test_apply_switch_undo_and_restore(self):
        original = _capture_registry("ORIGINAL")
        original_name = str(original.values[""][0])
        original.roles = read_active_cursors().roles_all
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors\Schemes", 0, winreg.KEY_READ) as key:
            original_names = {winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])}
        app_root = data_root().parent
        existed = app_root.exists()
        try:
            report = scan_catalog()
            silver = next(card for card in report.cards if any(m.scheme_name == "SilverWolf Animated B" and m.edition == "animated" for m in card.members))
            rec_b = next(m for m in silver.members if m.scheme_name == "SilverWolf Animated B" and m.edition == "animated")
            first = apply_scheme(rec_b)
            current = read_active_cursors()
            self.assertEqual(current.scheme_name, "SilverWolf Animated B")
            self.assertEqual(len(current.roles_existing), 17)
            self.assertTrue(current.roles_existing["Arrow"].lower().startswith(str(data_root()).lower()))
            self.assertTrue(all(os.path.isfile(p) for p in current.roles_existing.values()))
            rec_b.is_active = True
            velina = next(card for card in report.cards if card.title == "绝区零-维琳娜").primary
            second = apply_scheme(velina)
            current = read_active_cursors()
            self.assertEqual(current.scheme_name, "Velina Ratio A Animated")
            self.assertEqual(second.previous.scheme_name, "SilverWolf Animated B")
            self.assertTrue(all(os.path.isfile(p) for p in current.roles_existing.values()))
            rec_b.is_active = False
            undo_apply(second)
            self.assertEqual(read_active_cursors().scheme_name, "SilverWolf Animated B")
            self.assertEqual(first.previous.scheme_name, original_name)
        finally:
            snapshot = original
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Cursors\Schemes", 0, winreg.KEY_READ) as key:
                now_names = {winreg.EnumValue(key, i)[0] for i in range(winreg.QueryInfoKey(key)[1])}
            for name in now_names - original_names:
                snapshot.registrations[name] = (False, None, None)
            restore_snapshot(snapshot)
            if not existed and app_root.exists():
                shutil.rmtree(app_root)
            current = read_active_cursors()
            self.assertEqual(current.scheme_name, original_name)
            self.assertEqual(current.roles_all, original.roles)


if __name__ == "__main__":
    unittest.main()
