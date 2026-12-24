from codecs import BOM_UTF8
import os
from unittest.mock import patch
import unittest

from tests import test_subtitle_recovery as base
from tests.test_download_strategy import offline_providers
from backend import main
from execution import download_subtitles as worker, subtitle_edits, subtitle_backups, subtitle_recovery

DAMAGED = (b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n\r\n"
           b"2\r\n00:00:04,000 --> 00:00:03,000\r\n<i>World</i>\r\n\r\n"
           b"3\r\n00:00:05,000 --> 00:00:06,000\r\nBye\r\n")
FIXED = DAMAGED.replace(b"04,000 --> 00:00:03", b"03,000 --> 00:00:04")


class HealthRepairTests(unittest.TestCase):
    def setUp(self):
        base.RecoveryTests.setUp(self)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(os.environ, CACHE_DIR=str(self.root)))
        self.enterContext(patch.object(main, "health_store", main.HealthStore(self.root / "health.json")))
        self.enterContext(patch.object(main, "automation_retry_coordinator",
            main.AutomationRetryCoordinator(main.automation_retry_state, main.automation_retry_lock)))
        self.enterContext(patch.object(main.ignored_manager, "is_ignored", return_value=False))
        self.settings = main.AppSettings(health_repair_enabled=True, automation_download_enabled=True,
            automation_replace_if_better_score=True, providers=["best"], languages=["en"],
            provider_statistics_enabled=False, download_min_score_percent=0)
        self.enterContext(patch.object(main.settings_manager, "get", return_value=self.settings))
        main.library_manager.update_file(dict(path=self.video, type="movie", subtitles=[
            dict(path=str(self.target), language="en", source="local")]))
        self.url = "/api/subtitles/health"

    def prepare(self, content=DAMAGED, managed=True):
        self.target.write_bytes(content)
        os.utime(self.target, (100, 100))
        if managed:
            item = main.ensure_retry_item_locked(self.video)
            item["subtitle_provenance"] = {main.normalize_fs_path(str(self.target)): dict(
                provider="example", language="en", score_raw=100, published_digest=subtitle_recovery.digest(self.target))}
        media = main.library_manager.get_all()
        main.health_store.begin("incremental")
        self.ids = main.health_store.check(media, media)
        main._project_health(media, self.ids)
        self.row = self.client.get(self.url).json()["items"][0]
        self.selection = {"tickets": [self.row["ticket"]]}

    def test_interruption_metadata_and_restore(self):
        self.prepare()
        self.assertTrue(main.library_manager.get_by_path(self.video)["subtitles"][0]["health_problem"])
        output = subtitle_edits.repair(self.row)
        backup = main._subtitle_backup_metadata(self.video, str(self.target))
        subtitle_edits.publish(self.row, output, backup, "repair")
        self.assertEqual(FIXED, self.target.read_bytes())
        main._recover_subtitles()
        self.assertFalse(main.subtitle_recovery_failed)
        self.assertFalse(main.library_manager.get_by_path(self.video)["subtitles"][0].get("health_problem"))
        self.assertEqual(1, self.client.get(self.url).json()["counts"]["recovered"])
        self.assertEqual("repair", main._subtitle_backup_metadata(self.video, str(self.target))["provenance"]["edited"])
        restored = self.client.post("/api/subtitles/backups/restore", json={"id": subtitle_backups.listing()[0]["id"]})
        self.assertEqual(200, restored.status_code, restored.text)
        self.assertEqual(DAMAGED, self.target.read_bytes())
        self.assertEqual(1, self.client.get(self.url).json()["counts"]["confirmed"])
        with patch.object(main.time, "time", return_value=2_000_000_000):
            main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(DAMAGED, self.target.read_bytes())

    def test_duplicate_bom_preview_repair_and_restore(self):
        body = FIXED.replace(b"Hello", "Živjo\ufeff!".encode())
        original = BOM_UTF8 * 2 + body
        self.prepare(original, managed=False)
        preview = self.client.post(self.url + "/preview", json=self.selection).json()["items"][0]
        self.assertEqual(("confirmed", "duplicate_bom", "repair"),
                         (preview["status"], preview["reason"], preview["action"]))
        self.assertEqual(original, self.target.read_bytes())
        with patch.object(main, "run_download_script") as download:
            response = self.client.post(self.url + "/repair", json=self.selection)
            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual("Removed extra UTF-8 BOMs", response.json()["results"][0]["message"])
            download.assert_not_called()
        self.assertEqual(BOM_UTF8 + body, self.target.read_bytes())
        self.assertEqual(1, self.client.get(self.url).json()["counts"]["recovered"])
        restored = self.client.post("/api/subtitles/backups/restore", json={"id": subtitle_backups.listing()[0]["id"]})
        self.assertEqual(200, restored.status_code, restored.text)
        self.assertEqual(original, self.target.read_bytes())

    def test_duplicate_bom_automatic_repair_without_provider(self):
        self.prepare(BOM_UTF8 * 3 + FIXED)
        self.settings.automation_download_enabled = False
        main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(BOM_UTF8 + FIXED, self.target.read_bytes())

    def test_automatic_only_confirmed_managed_and_not_cancelled(self):
        self.prepare(managed=False)
        main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(DAMAGED, self.target.read_bytes())
        with patch.object(main, "_repair_health_item") as again:
            main._automatic_health_repair(self.ids, self.settings)
            again.assert_not_called()
        response = self.client.post(self.url + "/repair", json=self.selection)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(FIXED, self.target.read_bytes())
        self.assertEqual(409, self.client.post(self.url + "/repair", json=self.selection).status_code)
        self.prepare()
        main._automatic_health_repair(self.ids, self.settings, cancelled=lambda: True)
        self.assertEqual(DAMAGED, self.target.read_bytes())
        self.settings.automation_download_dry_run = True
        main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(DAMAGED, self.target.read_bytes())
        self.settings.automation_download_dry_run = False
        main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(FIXED, self.target.read_bytes())

    def test_failure_stale_and_review(self):
        self.prepare()
        with patch.object(subtitle_backups, "save", side_effect=OSError("disk full")):
            main._automatic_health_repair(self.ids, self.settings)
        self.assertEqual(DAMAGED, self.target.read_bytes())
        self.target.write_bytes(b"edited")
        self.assertEqual(409, self.client.post(self.url + "/repair", json=self.selection).status_code)
        self.prepare(DAMAGED.split(b"3\r\n00:00:05")[0])
        self.assertEqual("review", self.row["status"])
        self.assertEqual(422, self.client.post(self.url + "/repair", json=self.selection).status_code)
        self.assertFalse(subtitle_backups.listing())

    def test_worker_replaces_empty_at_exact_path(self):
        self.prepare(b"")
        with offline_providers(), patch.object(main, "run_download_script", side_effect=worker.download_batch):
            main._automatic_health_repair(self.ids, self.settings)
        self.assertIn(b"Hello", self.target.read_bytes())
        self.assertEqual(0, subtitle_backups.listing()[0]["size_bytes"])
        self.assertEqual(1, self.client.get(self.url).json()["counts"]["recovered"])
