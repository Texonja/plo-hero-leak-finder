"""Regression checks for model integrity and CoinPoker Splash pots."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from leakfinder import distill_runtime, line_ranking, luck
from leakfinder.analysis import analyze
from leakfinder.mistakes import load_index
from leakfinder.review_queue import guide_revision
from leakfinder.storage import connect, data_revision, import_file, initialize, set_profile
from leakfinder.ui import Workspace
from tests.test_library import original


class ReviewIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)
        initialize(self.db)
        set_profile(self.db, {"CoinPoker": ["Hero"]})
        self.normal = original("coin-30.hh")
        self.splash = self.normal.replace("cec82e0e: posts ante", "SPLASH dropped ₮7\ncec82e0e: posts ante")

    def ingest(self, name, text):
        source = self.root / name
        source.write_text(text, encoding="utf-8")
        return import_file(self.db, source)

    def review(self):
        return load_index(self.db, guide_revision(Workspace.library_key(self.db)))

    def test_missing_or_modified_model_cannot_save_a_partial_review(self):
        self.ingest("regular.txt", self.normal)
        distill_runtime.load.cache_clear()
        self.addCleanup(distill_runtime.load.cache_clear)
        with patch.object(distill_runtime, "DATA", self.root):
            for text in (None, "{", '{"threshold": 0.1}'):
                if text is not None:
                    (self.root / "model.json").write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "Extract the complete Windows ZIP"):
                    self.review()
                self.assertIsNone(self.db.execute("SELECT 1 FROM review_guide_cache").fetchone())
                self.assertIsNone(self.db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='mistake_view_v1'").fetchone())
        self.assertEqual(self.review().played["CoinPoker"], 1)

    def test_previous_rules_only_cache_cannot_mask_the_restored_model(self):
        self.ingest("regular.txt", self.normal)
        self.review()
        old = json.dumps((21, Workspace.library_key(self.db)), separators=(",", ":"))
        with self.db:
            for table in ("review_guide_cache", "mistake_view_v1"):
                self.db.execute(f"UPDATE {table} SET revision=?", (old,))
        with patch("leakfinder.review_queue.distilled_critique", wraps=distill_runtime.distilled_critique) as check:
            self.review()
            self.assertTrue(check.called)
            check.reset_mock()
            self.review()
            check.assert_not_called()

    def assert_splash_excluded(self):
        index = self.review()
        self.assertEqual(index.select("Both", "All hands", "All streets"), ((), 0))
        self.assertFalse(index.monthly("Both"))
        self.assertEqual(analyze(self.db), ([], 0, 1))
        self.assertEqual(line_ranking.report(self.db)[1], (0, 0))
        for table in ("spot_hands", "spot_refs"):
            self.assertIsNone(self.db.execute(f"SELECT 1 FROM {table}").fetchone())
        self.assertEqual(self.db.execute("SELECT coalesce(sum(tries),0) FROM spot_actions").fetchone()[0], 0)
        luck.refresh(self.db)
        self.assertEqual(luck.report(self.db)["hands"], 1)

    def test_splash_fee_is_regular_but_later_copy_with_drop_removes_prior_results(self):
        self.assertIn("Splash Fee", self.normal)
        self.ingest("regular.txt", self.normal)
        self.assertEqual(self.review().played["CoinPoker"], 1)
        self.assertEqual(analyze(self.db)[1], 1)
        self.assertEqual(line_ranking.report(self.db)[1], (1, 0))
        self.ingest("extra.txt", self.splash)
        self.assert_splash_excluded()

    def test_upgrade_finds_drop_in_stored_sources_and_updates_existing_indexes(self):
        self.ingest("splash.txt", self.splash)
        with self.db:
            self.db.execute("DELETE FROM splash_hands")
        self.assertEqual(self.review().played["CoinPoker"], 1)
        self.assertEqual(line_ranking.report(self.db)[1], (1, 0))
        before = data_revision(self.db)
        with self.db:
            self.db.execute("DROP TABLE splash_hands")
            self.db.execute("PRAGMA user_version=7")
        initialize(self.db)
        self.assertGreater(data_revision(self.db), before)
        self.assert_splash_excluded()
        initialize(self.db)
        self.assertEqual(data_revision(self.db), before + 1)
