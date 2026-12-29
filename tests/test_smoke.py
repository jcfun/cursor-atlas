from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cursor_atlas.ani import load_cover, parse_cursor
from cursor_atlas.inf_parser import parse_install_inf
from cursor_atlas.models import ROLE_ORDER, SourceReadError
from cursor_atlas.scanner import scan_library
from cursor_atlas.sources import ArchiveReader, read_variant_bytes
from cursor_atlas.win_cursors import read_active_cursors


def snapshot_tree(root: str) -> list[tuple[str, str, int, int]]:
    result: list[tuple[str, str, int, int]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(dirnames):
            full = os.path.join(dirpath, name)
            result.append(("d", os.path.relpath(full, root), 0, 0))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            stat = os.stat(full)
            result.append(("f", os.path.relpath(full, root), stat.st_size, stat.st_mtime_ns))
    return result


class ActualCursorPackSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = str(Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "windows鼠标指针")
        cls.before_tree = snapshot_tree(cls.root)
        cls.before_registry = read_active_cursors().roles_all
        cls.report = scan_library(cls.root)

    def test_active_scheme_from_registry(self) -> None:
        active = self.report.active
        self.assertTrue(active.is_active)
        self.assertEqual(active.scheme_name, "SilverWolf Animated A")
        self.assertEqual(active.primary_label, "使用中")
        self.assertEqual(active.primary.roles_found, 17)
        self.assertTrue(active.complete)
        self.assertTrue(active.primary.roles["Arrow"].endswith("\\SilverWolf_Animated_A\\Normal.ani"))
        self.assertEqual(active.primary.source.kind, "registry")
        self.assertIn("动态", active.tags)

    def test_default_cover_is_arrow_first_frame(self) -> None:
        active = self.report.active
        self.assertIsNotNone(active.cover)
        cover = active.cover
        self.assertEqual(cover.source_role, "Arrow")
        self.assertEqual(cover.source_file, "Normal.ani")
        self.assertEqual(cover.image.mode, "RGBA")
        self.assertEqual(cover.image.size, (256, 256))
        self.assertEqual(cover.frame_count, 24)
        self.assertEqual(cover.embedded_width, 256)
        self.assertEqual(cover.embedded_sizes, (32, 48, 64, 80, 96, 128, 256))
        self.assertAlmostEqual(cover.duration_ms, 2000.0, places=3)
        self.assertTrue(cover.animated)

    def test_archive_copy_is_collapsed_into_active(self) -> None:
        copies = self.report.active.copies
        self.assertEqual(len(copies), 1)
        copy = copies[0].variant
        self.assertEqual(copy.source.kind, "zip")
        self.assertEqual(copy.source.archive_name, "动态皮肤_标准指针_大角色.zip")
        self.assertEqual(copy.scheme_name, "SilverWolf Animated A")
        self.assertEqual(copy.digest, self.report.active.primary.digest)
        self.assertEqual(copy.file_hashes, self.report.active.primary.file_hashes)
        self.assertEqual(len(copy.file_hashes), 17)
        self.assertEqual(self.report.stats.copies_collapsed, 1)
        self.assertEqual(self.report.stats.same_location_hits, 1)
        self.assertEqual(len(self.report.recommendations), 2)

    def test_b_and_c_are_complete_same_series_in_priority_order(self) -> None:
        recs = self.report.recommendations
        self.assertEqual([r.scheme_name for r in recs], ["SilverWolf Animated B", "SilverWolf Animated C"])
        self.assertEqual([r.variant_token for r in recs], ["B", "C"])
        for rec in recs:
            self.assertEqual(rec.primary_label, "同系列 · 完整方案")
            self.assertIn("同系列 · 完整方案", rec.tags)
            self.assertIn("视觉高度相近", rec.tags)
            self.assertTrue(rec.same_series)
            self.assertTrue(rec.complete)
            self.assertEqual(rec.priority, 10)
            self.assertEqual(rec.primary.roles_found, 17)
            self.assertEqual(rec.primary.missing_roles, [])
            self.assertEqual(rec.primary.source.kind, "zip")
            self.assertEqual(rec.cover.source_role, "Arrow")
            self.assertEqual(rec.cover.source_file, "Normal.ani")
            self.assertEqual(rec.cover.image.mode, "RGBA")
            self.assertEqual(rec.cover.frame_count, 24)
            self.assertIsNotNone(rec.visual)
            self.assertGreater(rec.visual.total, 0.85)
            self.assertEqual(rec.visual.label, "视觉高度相近")

    def test_visual_scores_are_not_pixel_identity(self) -> None:
        b, c = self.report.recommendations
        for rec, minimum_silhouette in ((b, 0.88), (c, 0.80)):
            self.assertGreater(rec.visual.palette, 0.98)
            self.assertGreater(rec.visual.silhouette, minimum_silhouette)
            self.assertLess(rec.visual.silhouette, 0.999)
            self.assertGreater(rec.visual.composition, 0.90)
        self.assertGreater(b.visual.total, c.visual.total)

    def test_inf_is_only_data_and_non_obvious_mapping_is_respected(self) -> None:
        data = Path(self.report.active.primary.roles["Arrow"]).with_name("Install.inf").read_bytes()
        parsed = parse_install_inf(data)
        self.assertEqual(parsed.name, "SilverWolf Animated A")
        self.assertEqual(len(parsed.roles), 17)
        self.assertEqual(parsed.roles["Hand"], "Link.ani")
        self.assertEqual(parsed.roles["NWPen"], "HandWriting.ani")
        zipped = self.report.recommendations[0].primary
        self.assertEqual(zipped.roles["Arrow"], "SilverWolf_Animated_B/Normal.ani")
        self.assertEqual(set(zipped.roles), set(ROLE_ORDER))

    def test_archive_listing_and_single_entry_read(self) -> None:
        archive = self.report.active.copies[0].variant.source.location
        reader = ArchiveReader(archive)
        entries = reader.list_entries()
        self.assertEqual(len(entries), 18)
        self.assertTrue(all(not e.is_dir for e in entries))
        self.assertIn("SilverWolf_Animated_A/Normal.ani", [e.name for e in entries])
        head = reader.read_entry("SilverWolf_Animated_A/Normal.ani")[:12]
        self.assertEqual(head[:4], b"RIFF")
        self.assertEqual(head[8:12], b"ACON")
        with self.assertRaises(SourceReadError):
            reader.read_entry("SilverWolf_Animated_A/NotThere.ani")

    def test_ani_structure(self) -> None:
        data = read_variant_bytes(self.report.active.primary, "Arrow")
        parsed = parse_cursor(data)
        self.assertEqual(parsed.kind, "ANI")
        self.assertEqual(parsed.frame_count, 24)
        self.assertEqual(parsed.steps, 24)
        self.assertEqual(parsed.embedded_sizes, (32, 48, 64, 80, 96, 128, 256))
        image, chosen = parsed.render(0, 80)
        self.assertEqual((image.mode, image.size, chosen), ("RGBA", (80, 80), 80))
        image2, parsed2, chosen2 = load_cover(data, 128)
        self.assertEqual((image2.size, parsed2.frame_count, chosen2), ((128, 128), 24, 128))

    def test_no_skipped_items_for_actual_pack(self) -> None:
        self.assertEqual(self.report.notices, [])
        self.assertEqual(self.report.stats.skipped, 0)
        self.assertEqual(self.report.stats.zips_seen, 3)
        self.assertEqual(self.report.stats.zips_inspected, 3)
        self.assertEqual(self.report.stats.representations_seen, 4)

    def test_scan_is_read_only(self) -> None:
        after_tree = snapshot_tree(self.root)
        after_registry = read_active_cursors().roles_all
        self.assertEqual(self.before_tree, after_tree)
        self.assertEqual(self.before_registry, after_registry)
        self.assertFalse(any(p.name.startswith(".import-") for p in Path(self.root).rglob("*")))


if __name__ == "__main__":
    unittest.main()
