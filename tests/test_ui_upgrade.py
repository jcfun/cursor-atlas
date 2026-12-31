from __future__ import annotations

import json
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cursor_atlas import ui
from cursor_atlas.models import CatalogReport, ROLE_ORDER, SchemeRecord, SchemeVariant, SkinCard, SourceRef


def _fake_report(total: int, parent: Path) -> CatalogReport:
    cards: list[SkinCard] = []
    records: list[SchemeRecord] = []
    for index in range(total):
        name = f"Demo Style {index} Animated"
        variant = SchemeVariant(
            scheme_name=name,
            source=SourceRef("zip", str(parent / f"style-{index}.zip"), ""),
            roles={},
            missing_roles=list(ROLE_ORDER),
            digest=f"{index:024x}",
        )
        record = SchemeRecord(
            scheme_name=name,
            primary=variant,
            family_key=f"demostyle{index}",
            uid=f"r{index:04d}",
            origin="author",
            edition="animated",
            directory_family_key=f"demostyle{index}",
        )
        records.append(record)
        cards.append(
            SkinCard(
                uid=f"c{index:04d}",
                title=f"演示皮肤 {index}",
                subtitle="1 个方案",
                family_key=record.family_key,
                primary=record,
                members=[record],
                author="作者订阅",
                series="演示系列",
            )
        )
    stats = SimpleNamespace(cards=total, schemes_recognized=total)
    return CatalogReport(scanned_roots=[], active=records[0], cards=cards, notices=[], stats=stats)


class _Wheel:
    def __init__(self, delta: int):
        self.delta = delta


@unittest.skipUnless(os.name == "nt", "Tkinter desktop UI tests run on Windows")
class UpgradeUiTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.base = Path(self._temp.name)
        self._env = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "Local"), "USERPROFILE": str(self.base / "Home")})
        self._env.start()
        self.report = _fake_report(18, self.base / "source")
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self._env.stop()
            self._temp.cleanup()
            self.skipTest(f"Tk display unavailable: {exc}")
        with mock.patch("cursor_atlas.ui.scan_workspace", return_value=self.report):
            self.app = ui.CursorAtlasApp(self.root, initial_scan=[str(self.base / "source")], view_mode="half")
        self.app._developer_notice_ack = True
        deadline = time.monotonic() + 4
        while self.app.report is None and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertIs(self.app.report, self.report)
        self.root.update()

    def tearDown(self):
        try:
            self.app._on_close()
        except Exception:
            pass
        self._env.stop()
        self._temp.cleanup()

    def test_scroll_moves_header_search_and_cards_together_without_overlap(self):
        canvas = self.app.canvas
        self.assertGreater(self.app._grid_max_scroll, self.app.TOPBAR_H)
        before_header = canvas.bbox("scroll_header")
        before_grid = canvas.bbox("grid")
        before_search = canvas.coords(self.app._search_window_id)
        self.assertIsNotNone(before_header)
        self.assertIsNotNone(before_grid)
        self.assertLessEqual(before_header[3], before_grid[1] + 1)

        self.app._scroll_grid_by(-240)
        self.root.update()
        moved = self.app._grid_scroll
        self.assertGreaterEqual(moved, 180)
        after_header = canvas.bbox("scroll_header")
        after_grid = canvas.bbox("grid")
        after_search = canvas.coords(self.app._search_window_id)
        self.assertAlmostEqual(after_header[1], before_header[1] - moved, delta=1)
        self.assertAlmostEqual(after_grid[1], before_grid[1] - moved, delta=1)
        self.assertAlmostEqual(after_search[1], before_search[1] - moved, delta=1)
        self.assertAlmostEqual(after_search[0], before_search[0], delta=1)
        self.assertLessEqual(after_header[3], after_grid[1] + 1)

        # Further wheel input over the embedded search Entry must reach the
        # same scroll container, even though its events do not bubble to Canvas.
        previous = self.app._grid_scroll
        self.app.search_entry.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertGreater(self.app._grid_scroll, previous)
        self.assertEqual(canvas.itemcget(self.app._search_window_id, "state"), "hidden")

        self.app._scroll_grid_by(120 * 20)
        self.root.update()
        self.assertEqual(self.app._grid_scroll, 0)
        self.assertEqual(canvas.itemcget(self.app._search_window_id, "state"), "normal")
        restored = canvas.bbox("scroll_header")
        self.assertAlmostEqual(restored[1], before_header[1], delta=1)

    def test_rerender_keeps_header_offset_in_sync(self):
        self.app._scroll_grid_by(-300)
        self.root.update()
        moved = self.app._grid_scroll
        self.assertGreater(moved, 0)
        topbar = self.app.canvas.bbox("scroll_header")
        self.app._render_report(self.report)
        self.root.update()
        rerendered = self.app.canvas.bbox("scroll_header")
        grid = self.app.canvas.bbox("grid")
        self.assertAlmostEqual(rerendered[1], topbar[1], delta=1)
        self.assertLessEqual(rerendered[3], grid[1] + 1)
        self.assertAlmostEqual(self.app.canvas.coords(self.app._search_window_id)[1], 42 - moved, delta=1)

    def test_recent_right_click_removes_only_history(self):
        record = self.report.cards[0].primary
        original = self.base / "source" / "keep-original.zip"
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(b"source must stay")
        self.app._recent = ["Other Animated", record.scheme_name]
        self.app._save_prefs()
        prefs_file = self.app._prefs_path
        self.app._open_recent_menu(SimpleNamespace(x_root=200, y_root=200), record)
        self.root.update()
        self.assertIsInstance(self.app._popup, ui.ActionMenu)
        items = self.app._popup.items
        self.assertTrue(any(item[0] == "item" and item[3] is True and "保留原文件" in item[1] for item in items))
        callback = next(item[2] for item in items if item[0] == "item" and item[3] is True)
        self.app._popup.close()
        callback()
        self.root.update()
        self.assertEqual(self.app._recent, ["Other Animated"])
        self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8"))["recent"], ["Other Animated"])
        self.assertEqual(original.read_bytes(), b"source must stay")
        self.assertEqual(len(self.report.cards), 18)

    def test_drawer_and_right_click_detail_expose_red_real_delete(self):
        uid = self.report.cards[0].uid
        self.app._select_card(uid)
        self.root.update()
        drawer_del = f"drawer_delete_{uid}"
        items = self.app.canvas.find_withtag(drawer_del)
        self.assertTrue(items)
        self.assertTrue(any("删除皮肤及原文件" in str(self.app.canvas.itemcget(item, "text")) for item in items if self.app.canvas.type(item) == "text"))
        self.assertTrue(self.app.canvas.find_withtag("drawer_size_slider"))
        danger, _bg, _line = ui.danger_colors(self.app.theme)
        self.assertTrue(any(self.app.canvas.itemcget(item, "fill") == danger for item in items if self.app.canvas.type(item) == "text"))
        self.assertTrue(self.app.canvas.tag_bind(drawer_del, "<Button-1>"))

        self.app._right_click_card(None, uid)
        self.root.update()
        self.assertIsNotNone(self.app._detail)
        detail = self.app._detail
        self.assertTrue(detail.window.winfo_exists())
        self.assertTrue(detail.record.scheme_name.startswith("Demo Style 0"))
        detail_items = detail.canvas.find_withtag("detail_delete")
        self.assertTrue(detail_items)
        self.assertTrue(any("删除皮肤及原文件" in str(detail.canvas.itemcget(item, "text")) for item in detail_items if detail.canvas.type(item) == "text"))
        self.assertTrue(detail.canvas.tag_bind("detail_delete", "<Button-1>"))
        detail.close()

    def test_deleting_active_skin_switches_to_another_complete_skin_first(self):
        from cursor_atlas.deletion import DeletePlan

        for card in self.report.cards:
            variant = card.members[0].primary
            variant.roles = {role: f"Demo/{role}.ani" for role in ROLE_ORDER}
            variant.missing_roles = []
            card.members[0].is_active = card.uid == self.report.cards[0].uid
        active_card = self.report.cards[0]
        plan = DeletePlan(
            card_uid=active_card.uid,
            title=active_card.title,
            scheme_names=(active_card.primary.scheme_name,),
            originals=("X:/placeholder/original.zip",),
            managed_links=(),
            derived_dirs=(),
        )
        calls = []

        def fake_apply(record, size):
            calls.append((record.scheme_name, size))

        with mock.patch("cursor_atlas.ui.apply_scheme", side_effect=fake_apply):
            chosen = self.app._switch_away_before_delete(active_card, plan)
        self.assertEqual(chosen, self.report.cards[1].primary.scheme_name)
        self.assertEqual([name for name, _size in calls], [self.report.cards[1].primary.scheme_name])
        self.assertGreaterEqual(calls[0][1], 32)


if __name__ == "__main__":
    unittest.main()
