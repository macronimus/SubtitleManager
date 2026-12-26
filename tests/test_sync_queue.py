from unittest.mock import patch
import unittest

from tests import test_health_repair as base
from tests.test_subtitle_sync import evidence
from tests.test_download_strategy import offline_providers
from backend import main
from backend.settings import SettingsUpdate, normalize_settings_update
from execution import download_subtitles as worker, subtitle_sync, subtitle_backups, video_evidence
from fastapi import HTTPException


class SyncQueueTests(unittest.TestCase):
    def setUp(self):
        base.HealthRepairTests.setUp(self)
        self.settings.sync_apply_enabled = True
        self.settings.automation_sync_enabled = True
        self.settings.providers = ["slow"]
        self.enterContext(patch.object(main, "sync_store", main.SyncStore(self.root / "sync.json")))
        self.enterContext(patch.object(main, "_run_download_script_via_process_runner", side_effect=worker.download_batch))
        self.enterContext(patch.object(video_evidence, "_timing", return_value=(24, 200)))
        self.enterContext(patch.object(subtitle_sync.shutil, "which", return_value="subsyncer"))
        self.engine = self.enterContext(patch.object(subtitle_sync, "invoke", return_value=evidence()))
        self.enterContext(offline_providers())
        self.original = "".join(f"{n+1}\n00:{n//60:02}:{n%60:02},000 --> 00:{n//60:02}:{n%60:02},800\nCue {n}\n\n"
                                for n in range(78)).encode()
        base.HealthRepairTests.prepare(self, self.original)

    def mark(self):
        main._subtitle_operations_for_current_library().set_bad_sync(self.video, str(self.target), True,
            main.subtitle_file_fingerprint(self.target, "en"))

    def search(self, providers=None):
        config = main.build_download_config([self.video], ["en"], self.settings, mode="auto")
        config.update(providers=providers or ["slow"])
        return main.run_download_script(config)

    def run_queue(self, cancel=False):
        with patch.object(main, "_start_deferred_automation_worker") as start:
            main.start_sync()
            try:
                if cancel:
                    main.stop_sync()
                with self.assertRaises(HTTPException):
                    main.start_sync()
            finally:
                start.call_args.args[0]()
        self.assertFalse(main.sync_status()["running"])

    def test_bad_sync_search_first_persist_cancel_and_recover(self):
        self.mark()
        self.run_queue()
        self.engine.assert_not_called()
        result = self.search()
        self.assertEqual(["en"], result["results"][0]["exhausted_languages"])
        self.assertEqual(1, main.sync_status()["pending"])
        main.sync_store = main.SyncStore(main.sync_store.path)
        self.run_queue(cancel=True)
        self.assertTrue(main.sync_status()["cancelled"])
        self.assertEqual(self.original, self.target.read_bytes())
        self.run_queue()
        self.engine.assert_called_once()
        self.assertEqual(0, main.sync_status()["pending"])
        self.assertTrue(self.target.read_bytes().startswith(b"1\n00:00:02,000"))
        self.assertFalse(main.library_manager.get_by_path(self.video)["subtitles"][0]["bad_sync"])
        self.assertEqual(1, len(subtitle_backups.listing()))
        self.assertEqual(1, self.client.get(self.url).json()["counts"]["recovered"])

    def test_outage_and_valid_replacement_invalidate_prior_fallback(self):
        self.mark()
        self.search()
        self.assertEqual(1, main.sync_status()["pending"])
        self.search(["limited", "slow"])
        self.assertEqual(0, main.sync_status()["pending"])
        self.run_queue()
        self.engine.assert_not_called()
        self.search()
        self.search(["best"])
        self.assertEqual(0, main.sync_status()["pending"])
        self.assertIn(b"Hello", self.target.read_bytes())
        main._recover_subtitles()

    def test_healthy_deep_work_reuses_manual_analysis_never_applies(self):
        main._queue_deep_sync(self.ids, self.settings)
        main._queue_deep_sync(self.ids, self.settings)
        self.assertEqual(1, main.sync_status()["pending"])
        response = self.client.post("/api/subtitles/timing/analyze",
            json={"video_path": self.video, "subtitle_path": str(self.target)})
        self.assertEqual(200, response.status_code, response.text)
        self.run_queue()
        main._queue_deep_sync(self.ids, self.settings)
        self.assertEqual(0, main.sync_status()["pending"])
        self.engine.assert_called_once()
        self.assertEqual(self.original, self.target.read_bytes())

    def test_selected_bad_sync_repair_uses_the_same_search_gate(self):
        self.mark()
        base.HealthRepairTests.prepare(self, self.original)
        self.assertEqual("bad_sync", self.row["reason"])
        response = self.client.post(self.url + "/repair", json=self.selection)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(1, main.sync_status()["pending"])
        self.assertEqual(self.original, self.target.read_bytes())
        self.settings.providers = ["limited", "slow"]
        response = self.client.post(self.url + "/repair", json=self.selection)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(0, main.sync_status()["pending"])
        self.engine.assert_not_called()

    def test_multiple_shifts_and_stale(self):
        self.mark()
        self.search()
        self.engine.return_value = evidence(splits=2)
        self.run_queue()
        self.assertIn("cut", main.sync_status()["history"][0]["message"])
        self.assertEqual(self.original, self.target.read_bytes())
        self.search()
        self.target.write_bytes(b"edited")
        self.run_queue()
        self.assertEqual(b"edited", self.target.read_bytes())
        self.assertFalse(subtitle_backups.listing())

    def test_schedule_and_disabled_writes(self):
        with self.assertRaises(HTTPException):
            normalize_settings_update(SettingsUpdate(automation_sync_schedule="25:10"), self.settings,
                                      effective_mode="portable")
        self.assertIn("sync", main.build_settings_automation_signatures(self.settings))
        self.mark()
        self.search()
        self.settings.automation_download_dry_run = True
        self.run_queue()
        self.assertEqual(self.original, self.target.read_bytes())
        self.assertFalse(subtitle_backups.listing())
