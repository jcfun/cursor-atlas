import os
import unittest
from pathlib import Path

from cursor_atlas.catalog import parse_variant_name, scan_catalog
from cursor_atlas.win_cursors import read_active_cursors


class AuthorCatalogTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = read_active_cursors().roles_all
        cls.report = scan_catalog()

    def test_name_rules(self):
        cases = {
            "SilverWolf Animated B": ("silverwolf", "animated", "B"),
            "Velina Ratio B Animated": ("velina", "animated", "B"),
            "Phrolova C Static": ("phrolova", "static", "C"),
            "Kamisato Ayaka Pointer Only": ("kamisatoayaka", "pointer_only", ""),
            "Fu Hua Static E": ("fuhua", "static", "E"),
            "Changfeng Animated D": ("changfeng", "animated", "D"),
            "OrangeCat Animated": ("orangecat", "animated", ""),
            "胡桃·动态版": ("胡桃", "animated", ""),
            "胡桃·静态加载版": ("胡桃", "static", ""),
        }
        for name, expected in cases.items():
            info = parse_variant_name(name)
            self.assertEqual((info.base_key, info.edition, info.ratio), expected, name)

    def test_active_family_and_legacy_variants_are_one_main_card(self):
        self.assertEqual(self.report.active.scheme_name, "SilverWolf Animated A")
        card = next(card for card in self.report.cards if card.active_member() is not None)
        self.assertIn(card.title, ("SilverWolf", "崩铁-银狼"))
        animated = [m.scheme_name for m in card.members if m.edition == "animated"]
        self.assertEqual(animated, ["SilverWolf Animated A", "SilverWolf Animated B", "SilverWolf Animated C"])
        self.assertEqual(card.tiers, ("A", "B", "C"))
        self.assertTrue(card.has_size_tiers)
        self.assertIs(self.report.cards[0], card)
        self.assertGreaterEqual(len(card.members), 3)

    def test_author_sources_are_discovered_and_read(self):
        roots = [Path(p) for p in self.report.scanned_roots]
        self.assertTrue(any(p.name == "windows鼠标指针" for p in roots))
        self.assertTrue(any(p.name == "鼠标指针皮肤（订阅）" for p in roots))
        self.assertEqual(self.report.notices, [])
        self.assertGreaterEqual(self.report.stats.cards, 45)
        self.assertGreaterEqual(self.report.stats.schemes_recognized, 170)
        self.assertGreater(self.report.stats.copies_collapsed, 60)
        self.assertGreaterEqual(self.report.stats.multi_tier_cards, 17)
        for record in self.report.all_records():
            self.assertEqual(record.primary.roles_found, 17, record.scheme_name)
        for card in self.report.cards:
            self.assertIsNotNone(card.primary.cover, card.title)
            if card.active_member() is None:
                self.assertIsNotNone(card.primary.visual, card.title)

    def test_known_ratio_families_fold_all_editions(self):
        by_title = {card.title: card for card in self.report.cards}
        velina = by_title["绝区零-维琳娜"]
        self.assertEqual(len(velina.members), 7)
        self.assertTrue(velina.has_size_tiers)
        self.assertEqual(velina.tiers, ("A", "B", "C"))
        self.assertEqual(velina.editions, ("动态", "静态", "纯指针"))
        self.assertEqual(velina.primary.scheme_name, "Velina Ratio A Animated")
        names = {m.scheme_name for m in velina.members}
        for letter in "ABC":
            self.assertIn(f"Velina Ratio {letter} Animated", names)
            self.assertIn(f"Velina Ratio {letter} Static", names)
        self.assertIn("Velina Pointer Only", names)
        chisa = by_title["鸣潮-千咲"]
        self.assertEqual(len(chisa.members), 7)
        self.assertEqual(chisa.primary.variant_label, "默认款（推荐）")
        fu = by_title["崩坏3-符华"]
        self.assertEqual(fu.tiers, ("A", "B", "C", "D", "E"))
        self.assertTrue(fu.has_size_tiers)
        self.assertEqual(fu.primary.scheme_name, "Fu Hua Animated C")
        for letter in "ABCDE":
            self.assertIn(f"Fu Hua Animated {letter}", {m.scheme_name for m in fu.members})
        self.assertIn("Fu Hua Pointer", {m.scheme_name for m in fu.members})
        self.assertIn("纯指针", fu.editions)

    def test_pointer_only_is_an_edition_and_unknown_stays_independent(self):
        fu = next(card for card in self.report.cards if card.title == "崩坏3-符华")
        self.assertIn("Fu Hua Pointer", {m.scheme_name for m in fu.members})
        orange = next(card for card in self.report.cards if card.title == "原创-橘猫娘")
        self.assertEqual(len(orange.members), 3)
        self.assertFalse(orange.has_size_tiers)
        self.assertEqual(orange.tiers, ())
        self.assertEqual(orange.primary.scheme_name, "OrangeCat Animated")
        self.assertIsNotNone(orange.primary.cover)

    def test_scan_did_not_write_active_registry(self):
        self.assertEqual(self.before, read_active_cursors().roles_all)


if __name__ == "__main__":
    unittest.main()
