from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from cursor_atlas.deletion import (
    DeleteError,
    build_delete_plan,
    execute_delete_plan,
    recycle_path,
    remove_recent_history,
)
from cursor_atlas.models import CatalogReport, ROLE_ORDER, SchemeRecord, SchemeVariant, SkinCard, SourceRef


def _variant(name: str, path: Path, digest: str) -> SchemeVariant:
    return SchemeVariant(
        scheme_name=name,
        source=SourceRef("zip", str(path), f"{name}/"),
        roles={role: f"{name}/{role}.ani" for role in ROLE_ORDER},
        missing_roles=[],
        digest=digest,
        content_key=digest,
    )


def _report(records: list[tuple[str, str, str, SchemeVariant]]) -> CatalogReport:
    cards: list[SkinCard] = []
    all_records: list[SchemeRecord] = []
    for index, (uid, title, family, variant) in enumerate(records):
        record = SchemeRecord(
            scheme_name=variant.scheme_name,
            primary=variant,
            family_key=family,
            uid=f"r{index:04d}",
            origin="author",
            directory_family_key=family,
        )
        all_records.append(record)
        cards.append(
            SkinCard(
                uid=uid,
                title=title,
                subtitle="1 个方案",
                family_key=family,
                primary=record,
                members=[record],
                author="作者订阅",
                series=title,
            )
        )
    return CatalogReport(scanned_roots=[], active=all_records[0], cards=cards, notices=[], stats=SimpleNamespace())


class HistoryOnlyDeletionTests(unittest.TestCase):
    def test_history_removal_never_touches_source_file(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "keep-me.zip"
            source.write_bytes(b"original skin bytes")
            before = source.read_bytes()
            self.assertEqual(remove_recent_history(["Alpha Animated", "Beta Static", "Alpha Animated"], "Alpha Animated"), ["Beta Static"])
            self.assertTrue(source.is_file())
            self.assertEqual(source.read_bytes(), before)


class RealDeletionTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.base = Path(self._temp.name)
        self.root_a = self.base / "素材A"
        self.root_b = self.base / "素材B"
        self.work = self.base / "CursorAtlas"
        self.library = self.work / "Library"
        self.root_a.mkdir()
        self.root_b.mkdir()
        self.library.mkdir(parents=True)
        self._env = mock.patch.dict(os.environ, {"CURSOR_ATLAS_DATA_DIR": str(self.work / "Schemes")})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._temp.cleanup()

    def _linked_fixture(self, root: Path, name: str, payload: bytes) -> tuple[Path, Path]:
        original = root / name
        original.write_bytes(payload)
        mirror = self.library / root.name / name
        mirror.parent.mkdir(parents=True, exist_ok=True)
        os.link(original, mirror)
        return original, mirror

    def test_card_plan_resolves_hardlinks_and_executes_full_delete(self):
        original_a, mirror_a = self._linked_fixture(self.root_a, "alpha.zip", b"A" * 2048)

        # A cross-volume copy fallback is represented by an independent copy
        # with the same size and mtime. It must still resolve to the real source.
        original_b = self.root_b / "beta.zip"
        original_b.write_bytes(b"B" * 1024)
        mirror_b = self.library / self.root_b.name / "beta.zip"
        mirror_b.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original_b, mirror_b)

        original_other, mirror_other = self._linked_fixture(self.root_a, "other.zip", b"C" * 512)
        digest_a = "a" * 24
        digest_b = "b" * 24
        stage_a = self.work / "Schemes" / digest_a
        stage_b = self.work / "Schemes" / digest_b
        stage_a.mkdir(parents=True)
        stage_b.mkdir(parents=True)
        (stage_a / "Arrow.ani").write_bytes(b"staged")
        (stage_b / "Arrow.ani").write_bytes(b"keep")

        alpha_1 = _variant("Alpha Animated", mirror_a, digest_a + "0")
        alpha_2 = _variant("Alpha Static", mirror_b, digest_a + "1")
        other = _variant("Other Static", mirror_other, digest_b + "0")
        report = _report([
            ("c0000", "阿尔法", "alpha", alpha_1),
            ("c0001", "其他", "other", other),
        ])
        report.cards[0].members.append(report.cards[0].primary.__class__(
            scheme_name=alpha_2.scheme_name,
            primary=alpha_2,
            family_key="alpha",
            uid="r0009",
            origin="author",
            directory_family_key="alpha",
        ))

        plan = build_delete_plan(report, "c0000", [str(self.root_a), str(self.root_b)], workspace=self.work)
        self.assertEqual(Path(plan.originals[0]).name, "alpha.zip")
        self.assertCountEqual([Path(p).name for p in plan.originals], ["alpha.zip", "beta.zip"])
        self.assertCountEqual([Path(p).name for p in plan.managed_links], ["alpha.zip", "beta.zip"])
        self.assertEqual(plan.derived_dirs, (str(stage_a),))
        self.assertEqual(plan.original_bytes, 3072)
        self.assertNotIn(str(original_other), plan.originals)
        self.assertEqual(plan.affected_titles, ("阿尔法",))

        trash = self.base / "fake-recycle-bin"
        trash.mkdir()
        outcome = execute_delete_plan(plan, trash=lambda path: shutil.move(str(path), str(trash / path.name)))
        self.assertEqual(outcome.failed, [])
        self.assertTrue(outcome.success)
        self.assertFalse(original_a.exists())
        self.assertFalse(original_b.exists())
        self.assertFalse(mirror_a.exists())
        self.assertFalse(mirror_b.exists())
        self.assertFalse(stage_a.exists())
        self.assertEqual((trash / "alpha.zip").read_bytes(), b"A" * 2048)
        self.assertEqual((trash / "beta.zip").read_bytes(), b"B" * 1024)

        # Unrelated skin, its mirror and staging files are untouched.
        self.assertEqual(original_other.read_bytes(), b"C" * 512)
        self.assertEqual(mirror_other.read_bytes(), b"C" * 512)
        self.assertTrue((stage_b / "Arrow.ani").exists())

    def test_shared_source_reports_affected_card_and_outside_path_is_refused(self):
        original, mirror = self._linked_fixture(self.root_a, "shared.zip", b"shared")
        shared = _variant("Shared Animated", mirror, "c" * 24)
        report = _report([
            ("c0000", "共享甲", "shared", shared),
            ("c0001", "共享乙", "shared-copy", _variant("Shared Static", original, "d" * 24)),
        ])
        plan = build_delete_plan(report, "c0000", [str(self.root_a)], workspace=self.work)
        self.assertEqual(set(plan.affected_titles), {"共享甲", "共享乙"})

        outside = self.base / "outside.zip"
        outside.write_bytes(b"must stay")
        rogue = _variant("Rogue Static", outside, "e" * 24)
        rogue_report = _report([("c0000", "越界", "rogue", rogue)])
        with self.assertRaises(DeleteError):
            build_delete_plan(rogue_report, "c0000", [str(self.root_a)], workspace=self.work)
        self.assertEqual(outside.read_bytes(), b"must stay")

    def test_failed_trash_keeps_app_mirror_for_retry(self):
        original, mirror = self._linked_fixture(self.root_a, "locked.zip", b"locked")
        report = _report([("c0000", "锁定文件", "locked", _variant("Locked Static", mirror, "f" * 24))])
        plan = build_delete_plan(report, "c0000", [str(self.root_a)], workspace=self.work)

        def deny(_path):
            raise PermissionError("in use")

        outcome = execute_delete_plan(plan, trash=deny)
        self.assertFalse(outcome.success)
        self.assertEqual(len(outcome.failed), 1)
        self.assertTrue(original.exists())
        self.assertTrue(mirror.exists())


@unittest.skipUnless(os.environ.get("CURSOR_ATLAS_RUN_RECYCLE_TESTS") == "1", "opt-in real Recycle Bin smoke test")
class RecycleBinIntegrationTests(unittest.TestCase):
    def test_scratch_file_goes_to_recycle_bin(self):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp) / "cursor-atlas-recycle-smoke.txt"
            scratch.write_text("scratch", encoding="ascii")
            recycle_path(scratch)
            self.assertFalse(scratch.exists())


if __name__ == "__main__":
    unittest.main()
