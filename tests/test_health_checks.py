import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.support_runtime import configure_test_runtime
configure_test_runtime()

from backend import main
from backend.health import HealthStore
from backend.settings import AppSettings, SettingsUpdate, normalize_settings_update
from execution import health_checks as checks
from fastapi import HTTPException


class HealthJobTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(dir="cache"))).resolve()
        self.store = HealthStore(root / "checks.json")
        self.media = []
        for i in range(3):
            video = root / f"Show.S01E0{i+1}.mkv"
            video.write_bytes(b"fixture")
            sub = video.with_suffix(".en.srt")
            sub.write_text("1\n00:00:02,000 --> 00:00:03,000\nHello there\n")
            os.utime(sub, (100, 100))
            self.media.append(dict(path=str(video), type="episode", series="Show", season=1, episode=i+1,
                                   subtitles=[dict(language="en", path=str(sub), source="local")]))

    def test_selective_cache_and_offline(self):
        rows = {}
        self.assertEqual(3, checks.run(self.media, rows)["checked"])
        self.assertEqual(3, checks.run(self.media, rows)["reused"])
        first = self.media[0]
        path = Path(first["subtitles"][0]["path"])
        path.write_bytes(b"")
        os.utime(path, (200, 200))
        self.assertEqual(1, checks.run(self.media, rows)["checked"])
        self.assertEqual("empty", next(iter(rows.values()))["reason"])
        first["subtitles"][0]["language"] = "sl"
        first["duration"] = 1200
        self.assertEqual(1, checks.run(self.media, rows)["checked"])
        with patch.object(checks.health, "VERSION", 77):
            self.assertEqual(3, checks.run(self.media, rows)["checked"])
        Path(first["path"]).unlink()
        checks.run(self.media, rows)
        self.assertEqual("unavailable", next(iter(rows.values()))["reason"])
        self.assertEqual(1, checks.run(self.media, rows)["checked"])

    def test_upgrade_rechecks_cached_bom_without_reopening_unchanged_findings(self):
        video, other = self.media[:2]
        path = Path(video["subtitles"][0]["path"])
        path.write_bytes(b"\xef\xbb\xbf" * 2 + path.read_bytes())
        os.utime(path, (100, 100))
        rows = {}
        checks.run([video, other], rows)
        old, unchanged = rows.values()
        old.update(version=1, status="healthy", reason="valid", action="none")
        unchanged.update(version=1)
        key = checks.item_key(other["path"], other["subtitles"][0]["path"])
        ticket = checks.finding_id(key, unchanged)
        self.assertEqual(2, checks.run([video, other], rows)["checked"])
        self.assertEqual("duplicate_bom", next(iter(rows.values()))["reason"])
        self.assertEqual(ticket, checks.finding_id(key, rows[key]))
        self.assertEqual(2, checks.run([video, other], rows)["reused"])

    def test_restart_cancel_rotation_duplicates(self):
        store = self.store
        store.begin("deep")
        store.check(self.media, self.media, limit=2)
        self.assertEqual(2, len(store.snapshot()["duplicates"]))
        store = HealthStore(store.path)
        store.begin("deep")
        store.check(self.media, self.media, limit=2, cancelled=lambda: store.status["done"] == 1)
        self.assertTrue(store.status["cancelled"])
        self.assertEqual(3, len(store.snapshot()["records"]))
        store.begin("incremental")
        store.check(self.media, self.media)
        self.assertEqual(3, store.status["reused"])
        self.assertEqual(3, len(store.snapshot()["duplicates"]))

    def test_shared_admission_and_stop(self):
        self.enterContext(patch.object(main, "health_store", self.store))
        self.enterContext(patch.object(main, "ensure_storage_ready"))
        with main._runtime_mutation_reservation("scan") as admitted:
            self.assertTrue(admitted)
            with self.assertRaises(HTTPException) as busy:
                main.start_deep_health()
            self.assertEqual(409, busy.exception.status_code)
        with (patch.object(main, "_start_deferred_automation_worker") as start,
              patch.object(main.library_manager, "get_all", return_value=self.media),
              patch.object(main.ignored_manager, "is_ignored", return_value=False)):
            self.assertTrue(main.start_deep_health()["running"])
            main.stop_health()
            start.call_args.args[0]()
            self.assertTrue(main.health_status()["cancelled"])
            self.assertFalse(main.health_status()["running"])
            self.assertFalse(main.runtime_admission_state.get("owner"))

    def test_review_filters_cross_page_preview_and_changed_file(self):
        self.enterContext(patch.object(main, "health_store", self.store))
        self.enterContext(patch.object(main.library_manager, "get_by_path",
            side_effect=lambda path: next(row for row in self.media if row["path"] == path)))
        self.enterContext(patch.object(main.ignored_manager, "is_ignored", return_value=False))
        self.store.begin("deep")
        self.store.check(self.media, self.media, limit=3)
        first = main.health_page("review", 1, 2, "")
        last = main.health_page("review", 2, 2, "")
        self.assertEqual((3, 3, 1), (first["total"], first["counts"]["review"], len(last["items"])))
        rows = [first["items"][0], last["items"][0]]
        selection = main.HealthSelection(tickets=[r["ticket"] for r in rows])
        self.assertEqual({r["path"] for r in rows}, {r["path"] for r in main.preview_health(selection)["items"]})
        main.accept_health(selection)
        self.store = HealthStore(self.store.path)
        self.assertEqual(2, checks.page(self.store.snapshot(), "accepted", 1, 25)["total"])
        path = Path(rows[0]["path"])
        path.write_text("1\n00:00:03,000 --> 00:00:02,000\nChanged\n")
        os.utime(path, (200, 200))
        with self.assertRaises(HTTPException) as stale:
            main.preview_health(selection)
        self.assertEqual(409, stale.exception.status_code)
        self.store.begin("incremental")
        self.store.check(self.media, self.media)
        data = self.store.snapshot()
        self.assertEqual(0, checks.page(data, "accepted", 1, 25, path.name)["total"])
        self.assertEqual(1, checks.page(data, "review", 1, 25, path.name)["total"])

    def test_schedule(self):
        settings = AppSettings()
        self.assertFalse(settings.automation_health_enabled)
        for text in ("", "every:0h", "cron:99 3 * * *"):
            with self.assertRaises(HTTPException):
                normalize_settings_update(SettingsUpdate(automation_health_enabled=True,
                    automation_health_schedule=text), settings, effective_mode="portable")
        settings.automation_health_enabled = True
        self.assertIn("cron", main.build_settings_automation_signatures(settings)["health"])
        with patch.object(main, "collect_storage_diagnostics", return_value={}), \
                patch.object(main.settings_manager, "get", return_value=settings), \
                patch.object(main, "_configure_automation_jobs_for_key") as jobs:
            main.update_scheduler({"health"})
            jobs.assert_called_once()
            self.assertIs(main.run_deep_health, jobs.call_args.kwargs["worker_fn"])
