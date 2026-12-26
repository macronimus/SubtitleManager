import json
import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tests.test_download_strategy import offline_providers
from fastapi.testclient import TestClient
from backend import main
from backend.library import LibraryManager
from backend.settings import SettingsManager
from execution import download_subtitles as worker, provider_statistics as stats


def search(**values):
    return dict(dict(stage="search", provider="example", media="movie", languages=["en", "sl"],
                     outcome="success", duration_seconds=.24, candidate_count=2, language_counts={"en": 2}), **values)


class StatisticsTests(unittest.TestCase):
    def test_one_search_per_provider_and_distinct_language_outcomes(self):
        state = {}
        events = [search(), search(stage="selection", eligible=2, languages=["en"], reasons={"fps": 3}),
                  search(stage="download", languages=["en"], content_downloaded=True),
                  search(stage="save"), search(outcome="cooldown_skip"),
                  search(media="episode", outcome="error", kind="authentication", error="SECRET")]
        stats.accumulate(state, events, "SECRET")
        for operation in ("preview", "probe", "browse"):
            stats.accumulate(state, events[:3], operation, operation=operation)
        self.assertNotIn("SECRET", json.dumps(state))
        row, = stats.report(state, 30)["items"]
        self.assertEqual((2, 1, 2, 1, 0), tuple(row[k] for k in ("attempts", "matched", "eligible", "fetched", "saved")))
        self.assertEqual({"authentication": 1}, row["failures"])
        self.assertEqual({"fps": 3}, row["rejections"])
        self.assertEqual(240, row["mean_ms"])
        self.assertEqual(1, row["cooldown"])
        self.assertTrue(all(row[k] == 1 for k in ("preview", "probe", "browse")))
        self.assertIsNone(row["warning"])
        sl, = stats.report(state, 7, "sl", "movie")["items"]
        self.assertEqual((1, 1, 0, 0), tuple(sl[k] for k in ("attempts", "empty", "eligible", "fetched")))

    def test_retention_and_warnings_require_history(self):
        state = {}
        today = date(2026, 12, 21)
        for offset in range(100, 0, -1):
            event = search() if offset > 3 else search(candidate_count=0, language_counts={})
            stats.accumulate(state, [event] * 5, offset, today=today - timedelta(days=offset))
        stats.accumulate(state, [search()], "today", today=today)
        self.assertEqual(90, len(state["days"]))
        self.assertEqual(90, len(state["receipts"]))
        self.assertEqual("match_drop", stats.report(state, 7, today=today)["items"][0]["warning"])
        self.assertIsNone(stats.report(state, 7, alerts=False, today=today)["items"][0]["warning"])
        for kind in ("dns", "rate_limit", "authentication"):
            sample = {}
            stats.accumulate(sample, [search(outcome="error", kind=kind)] * 4, "failed", today=today)
            self.assertEqual(kind, stats.report(sample, 1, today=today)["items"][0]["warning"])

    def test_offline_worker_restart_idempotence_and_attribution(self):
        tmp = TemporaryDirectory(dir=Path("cache").resolve())
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, CONFIG_DIR=tmp.name, CACHE_DIR=tmp.name))
        self.enterContext(patch.object(main.automation_retry_store, "path", root / "retry.json"))
        self.enterContext(patch.multiple(main, library_manager=LibraryManager(root / "library.json"),
            settings_manager=SettingsManager(root / "settings.json"), storage_diagnostics_initialized=True,
            automation_retry_storage_error=None, provider_runtime_storage_error=None,
            runtime_admission_state={"owner": None, "reason": None}, subtitle_recovery_failed=False,
            automation_retry_state=main.default_automation_retry_state(),
            automation_retry_durable_snapshot=main.default_automation_retry_state(),
            AUTOMATION_RETRY_STATE_PATH=root / "retry.json", PROVIDER_RUNTIME_STATE_PATH=root / "runtime.json",
            provider_runtime_state=main.default_provider_runtime_state(), provider_runtime_durable_snapshot={}))
        self.enterContext(patch.object(main, "automation_retry_coordinator",
            main.AutomationRetryCoordinator(main.automation_retry_state, main.automation_retry_lock)))
        video = root / "Film.mkv"
        video.write_bytes(b"fixture")
        main.library_manager.update_file(dict(path=str(video), type="movie", subtitles=[]))
        with offline_providers():
            result = worker.download_batch(dict(paths=[str(video)], providers=["best"], languages=["en"]))
        self.assertTrue(result["results"][0]["success"])
        for _ in range(2):
            main.update_provider_runtime_after_download(strategy_used="balanced", provider_summary={},
                provider_timing_summary={}, provider_errors={}, cooldown_skipped={}, rate_limited_providers=[],
                cooldown_minutes=0, statistics_batch=(result["provider_events"], "batch:test", "normal"))
            main._recover_subtitles()
            main.initialize_provider_runtime_state()
        client = TestClient(main.app)
        self.addCleanup(client.close)
        url = "/api/providers/statistics?language=en&media=movie"
        row, = client.get(url).json()["items"]
        self.assertEqual((1, 1, 1, 1), tuple(row[k] for k in ("attempts", "eligible", "fetched", "saved")))
        target = video.with_suffix(".en.srt")
        original = target.read_bytes()
        for data, expected in ((b"edited", 0), (original, 1), (original, 1)):
            target.write_bytes(data)
            response = client.post("/api/subtitles/bad-sync", json={
                "video_path": str(video), "subtitle_path": str(target), "bad_sync": True})
            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual(expected, client.get(url).json()["items"][0]["bad_sync"])
        self.assertEqual(422, client.get("/api/providers/statistics?period=91").status_code)
        self.assertNotIn(str(video), json.dumps(main.provider_runtime_state["statistics"]))
