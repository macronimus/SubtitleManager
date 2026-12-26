import asyncio
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from backend.settings import AppSettings


class AutomationReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.runtime_dir = tempfile.TemporaryDirectory(
            dir=str(Path("cache").resolve()),
            prefix="test-automation-readonly-",
        )
        self.retry_path = Path(self.runtime_dir.name) / "automation_retry_state.json"
        self.retry_path.write_text(
            json.dumps(main.default_automation_retry_state(), indent=2),
            encoding="utf-8",
        )
        self.original_retry_path = main.AUTOMATION_RETRY_STATE_PATH
        self.original_retry_state = copy.deepcopy(main.automation_retry_state)
        self.original_library = main.library_manager
        self.original_settings = main.settings_manager
        self.original_ignored = main.ignored_manager
        main.dashboard_summary_cache.clear()
        main.AUTOMATION_RETRY_STATE_PATH = self.retry_path
        main.automation_retry_state.clear()
        main.automation_retry_state.update(main.default_automation_retry_state())

        self.media = {
            "path": r"C:\media\movie.mkv",
            "subtitles": [],
            "subtitle_languages": [],
            "embedded_subtitle_languages": [],
        }
        self.settings = AppSettings(
            languages=["en"],
            automation_download_enabled=True,
            automation_download_backoff_enabled=True,
        )
        main.library_manager = SimpleNamespace(get_all=lambda: [self.media], get_by_path=lambda path: copy.deepcopy(self.media), revision=lambda: 1)
        main.settings_manager = SimpleNamespace(get=lambda: self.settings, revision=lambda: 1)
        main.ignored_manager = SimpleNamespace(
            is_ignored=lambda path: False,
            get_all_paths=lambda: [],
            revision=lambda: 1,
        )

    def tearDown(self):
        main.AUTOMATION_RETRY_STATE_PATH = self.original_retry_path
        main.automation_retry_state.clear()
        main.automation_retry_state.update(self.original_retry_state)
        main.library_manager = self.original_library
        main.settings_manager = self.original_settings
        main.ignored_manager = self.original_ignored
        main.dashboard_summary_cache.clear()
        self.runtime_dir.cleanup()

    def test_status_queue_and_detail_reads_do_not_change_retry_state_or_save(self):
        item = {
            "path": self.media["path"],
            "identity_key": "",
            "first_seen_at": "2026-01-01T00:00:00",
            "last_seen_at": "2026-09-01T00:00:00",
            "languages": {
                "en": {
                    "attempt_count": 2,
                    "last_attempt_at": "2026-09-01T00:00:00",
                    "next_eligible_at": 0.0,
                    "last_result": "failed",
                }
            },
            "last_download": None,
            "subtitle_provenance": {},
        }
        main.automation_retry_state["items"][main.normalize_fs_path(self.media["path"])] = item
        before_state = copy.deepcopy(main.automation_retry_state)
        before_bytes = self.retry_path.read_bytes()
        before_mtime = self.retry_path.stat().st_mtime_ns

        with mock.patch.object(main, "save_automation_retry_state_locked") as save, \
             mock.patch.object(main, "require_storage_ready"), \
             mock.patch.object(main, "extract_next_run_times", return_value=[]):
            main.refresh_dashboard_summary_cache()
            for _ in range(2):
                asyncio.run(main.get_automation_status())
                main.build_automation_download_queue_summary(self.settings)
                main.build_automation_backoff_payload(
                    self.media["path"], self.settings.languages, media=self.media
                )

        self.assertEqual(before_state, main.automation_retry_state)
        self.assertEqual(before_bytes, self.retry_path.read_bytes())
        self.assertEqual(before_mtime, self.retry_path.stat().st_mtime_ns)
        save.assert_not_called()

    def test_dry_run_selects_projected_candidates_once_and_skips_clean_saves(self):
        self.settings.automation_download_dry_run = True
        self.settings.automation_download_max_items_per_run = 1
        other = dict(self.media, path="another.mkv")
        main.library_manager.get_all = lambda: [self.media, other]
        state = {"priority_paths": [other["path"]], "download_cursor": 0}
        with mock.patch.object(main, "ensure_storage_ready"), \
                mock.patch.object(main, "automation_download_status", {"running": False}), \
                mock.patch.object(main, "load_automation_state", return_value=state), \
                mock.patch.object(main, "save_automation_state") as cursor_save, \
                mock.patch.object(main, "save_automation_retry_state_locked") as retry_save, \
                mock.patch.object(main, "_evaluate_download_eligibility", wraps=main._evaluate_download_eligibility) as evaluate:
            main.run_automation_download()
            self.assertEqual([other["path"]], main.automation_download_status["last_result"]["selected_paths"])
            main.run_automation_download()
            self.assertEqual([self.media["path"]], main.automation_download_status["last_result"]["selected_paths"])
            self.assertEqual(4, evaluate.call_count)
            self.assertEqual(2, cursor_save.call_count)
            retry_save.assert_called_once()

    def test_preview_matches_dry_run_without_writes_or_worker_calls(self):
        self.settings.automation_download_dry_run = True
        self.settings.automation_download_max_items_per_run = 2
        self.settings.automation_download_release_max_age_years = 5
        upgrade = dict(self.media, path="priority.mkv", subtitle_languages=["en"],
                       subtitles=[{"path": "priority.en.srt", "language": "en"}])
        media = [self.media, upgrade, dict(self.media, path="next.mkv"),
                 dict(self.media, path="old.mkv", year=1990), dict(self.media, path="waiting.mkv"),
                 dict(self.media, path="ignored.mkv")]
        main.library_manager.get_all = lambda: media
        main.ignored_manager.is_ignored = lambda path: path == "ignored.mkv"
        retry = main.automation_retry_state["items"]
        retry[main.normalize_fs_path("priority.mkv")] = {
            "path": "priority.mkv", "subtitle_provenance": {
                main.normalize_fs_path("priority.en.srt"): {"score_raw": 40, "score_percent": 50}
            }
        }
        retry[main.normalize_fs_path("waiting.mkv")] = {
            "path": "waiting.mkv", "languages": {"en": {"next_eligible_at": 4102444800}}
        }
        state = {"priority_paths": ["priority.mkv"], "download_cursor": 1}
        before = copy.deepcopy(main.automation_retry_state)
        with (
            mock.patch.object(main, "require_storage_ready"),
            mock.patch.object(main, "automation_state_durable_snapshot", copy.deepcopy(state)),
            mock.patch.object(main, "load_automation_state", return_value=copy.deepcopy(state)) as load,
            mock.patch.object(main, "save_automation_state") as save,
            mock.patch.object(main, "save_automation_retry_state_locked") as retry_save,
            mock.patch.object(main, "run_download_script") as download,
            mock.patch.object(main, "automation_scheduler") as scheduler,
            mock.patch.object(main, "automation_download_status", {"running": False}),
        ):
            preview = main.preview_automation_download()
            self.assertEqual(preview, main.preview_automation_download())
            self.assertEqual(state, main.automation_state_durable_snapshot)
            self.assertEqual(before, main.automation_retry_state)
            self.assertEqual([], scheduler.mock_calls)
            for operation in (load, save, retry_save, download):
                operation.assert_not_called()
            self.assertEqual(2, preview["limit"])
            self.assertEqual({"blocked_age": 1, "blocked_backoff": 1, "retired": 0,
                              "run_limit": 1, "outside_queue": 1}, preview["skipped"])
            self.assertEqual([
                {"path": "priority.mkv", "languages": ["en"], "upgrade_languages": ["en"]},
                {"path": "next.mkv", "languages": ["en"], "upgrade_languages": []},
            ], preview["items"])
            with mock.patch.object(main, "ensure_storage_ready"):
                main.run_automation_download()
            result = main.automation_download_status["last_result"]
            self.assertEqual(result["selected_paths"], [item["path"] for item in preview["items"]])
            self.assertEqual(result["requested_languages"], preview["requested_languages"])

    def test_explicit_download_lifecycle_creates_and_persists_retry_item(self):
        records, _ = main._collect_download_queue_records(
            self.settings,
            media_items=[self.media],
            now_ts=datetime.now().timestamp(),
        )
        self.assertEqual(1, len(records))

        with mock.patch.object(main, "save_automation_retry_state_locked") as save:
            main._apply_download_retry_lifecycle(
                queue_records=records,
                media_items=[self.media],
                settings=self.settings,
                now_ts=datetime.now().timestamp(),
            )

        path_key = main.normalize_fs_path(self.media["path"])
        self.assertIn(path_key, main.automation_retry_state["items"])
        self.assertEqual({}, main.automation_retry_state["items"][path_key]["languages"])
        save.assert_called_once()

    def test_explicit_download_lifecycle_retires_due_retry_and_persists(self):
        self.settings.automation_retire_min_age_days = 30
        self.settings.automation_retire_min_attempts = 2
        path_key = main.normalize_fs_path(self.media["path"])
        main.automation_retry_state["items"][path_key] = {
            "path": self.media["path"],
            "identity_key": "",
            "first_seen_at": (datetime.now() - timedelta(days=31)).isoformat(),
            "last_seen_at": datetime.now().isoformat(),
            "languages": {
                "en": {
                    "attempt_count": 2,
                    "last_result": "no_result",
                    "next_eligible_at": 0.0,
                }
            },
            "last_download": None,
            "subtitle_provenance": {},
        }
        records, _ = main._collect_download_queue_records(
            self.settings,
            media_items=[self.media],
            now_ts=datetime.now().timestamp(),
        )
        self.assertEqual("retired", records[0]["eligibility_bucket"])
        self.assertNotIn("retired_at", main.automation_retry_state["items"][path_key]["languages"]["en"])

        with mock.patch.object(main, "save_automation_retry_state_locked") as save:
            main._apply_download_retry_lifecycle(
                queue_records=records,
                media_items=[self.media],
                settings=self.settings,
                now_ts=datetime.now().timestamp(),
            )

        language_state = main.automation_retry_state["items"][path_key]["languages"]["en"]
        self.assertEqual("min_age_and_attempts", language_state["retire_reason"])
        self.assertIsNotNone(language_state["retired_at"])
        save.assert_called_once()

    def test_projected_retirement_is_shared_by_reads_without_mutation(self):
        now_ts = datetime.now().timestamp()
        self.settings.automation_retire_min_age_days = 30
        self.settings.automation_retire_min_attempts = 2
        path_key = main.normalize_fs_path(self.media["path"])
        main.automation_retry_state["items"][path_key] = {
            "path": self.media["path"],
            "identity_key": "",
            "first_seen_at": (datetime.now() - timedelta(days=31)).isoformat(),
            "last_seen_at": datetime.now().isoformat(),
            "languages": {
                "en": {
                    "attempt_count": 2,
                    "last_result": "no_result",
                    "next_eligible_at": now_ts + 86400,
                }
            },
            "last_download": None,
            "subtitle_provenance": {},
        }
        before_state = copy.deepcopy(main.automation_retry_state)

        with mock.patch.object(main, "save_automation_retry_state_locked") as save, \
             mock.patch.object(main, "require_storage_ready"), \
             mock.patch.object(main, "extract_next_run_times", return_value=[]), \
             mock.patch.object(main, "time") as clock:
            clock.time.return_value = now_ts
            main.refresh_dashboard_summary_cache()
            status = asyncio.run(main.get_automation_status())
            records, _ = main._collect_download_queue_records(
                self.settings,
                media_items=[self.media],
                now_ts=now_ts,
            )
            candidates, _ = main._collect_download_candidates(
                self.settings,
                media_items=[self.media],
                now_ts=now_ts,
            )
            details = main.get_media_details(self.media["path"])

        self.assertEqual(1, status["download"]["queue_summary"]["missing_backlog"]["retired_count"])
        self.assertEqual("retired", records[0]["eligibility_bucket"])
        self.assertEqual([], candidates)
        self.assertEqual(["en"], details["next_auto_attempt"]["retired_languages"])
        self.assertEqual("Retired after automation lifecycle limits", details["next_auto_attempt"]["reason"])
        self.assertEqual("min_age_and_attempts", details["automation_backoff"]["en"]["retire_reason"])
        self.assertEqual(before_state, main.automation_retry_state)
        save.assert_not_called()

    def test_backoff_disabled_does_not_delay_next_attempt_projection(self):
        now_ts = datetime.now().timestamp()
        self.settings.automation_download_backoff_enabled = False
        scheduler_ts = now_ts + 3600
        path_key = main.normalize_fs_path(self.media["path"])
        main.automation_retry_state["items"][path_key] = {
            "path": self.media["path"],
            "identity_key": "",
            "first_seen_at": datetime.now().isoformat(),
            "last_seen_at": datetime.now().isoformat(),
            "languages": {
                "en": {
                    "attempt_count": 1,
                    "last_result": "failed",
                    "next_eligible_at": scheduler_ts + 86400,
                }
            },
            "last_download": None,
            "subtitle_provenance": {},
        }
        scheduler_iso = datetime.fromtimestamp(scheduler_ts).isoformat()

        with mock.patch.object(main, "require_storage_ready"), \
             mock.patch.object(main, "extract_next_run_times", return_value=[scheduler_iso]), \
             mock.patch.object(main, "time") as clock:
            clock.time.return_value = now_ts
            details = main.get_media_details(self.media["path"])
            candidates, _ = main._collect_download_candidates(
                self.settings,
                media_items=[self.media],
                now_ts=now_ts,
            )

        next_attempt = details["next_auto_attempt"]
        self.assertEqual("Eligible on next automation run", next_attempt["reason"])
        self.assertEqual(scheduler_iso, next_attempt["next_scheduler_run"])
        self.assertIsNotNone(next_attempt["next_attempt_at"])
        self.assertLessEqual(main.to_unix_ts_from_iso(next_attempt["next_attempt_at"]), scheduler_ts + 1)
        self.assertLess(next_attempt["next_eligible_at"] and main.to_unix_ts_from_iso(next_attempt["next_eligible_at"]) or 0, scheduler_ts)
        self.assertEqual(1, len(candidates))

    def test_status_and_candidate_selection_share_pure_eligibility_policy(self):
        records, _ = main._collect_download_queue_records(
            self.settings,
            media_items=[self.media],
            now_ts=100.0,
        )
        candidates, _ = main._collect_download_candidates(
            self.settings,
            media_items=[self.media],
            now_ts=100.0,
        )

        self.assertEqual("eligible", records[0]["eligibility_bucket"])
        self.assertEqual(records[0]["eligibility_bucket"], candidates[0]["eligibility_bucket"])
        self.assertEqual(records[0]["eligible_languages"], candidates[0]["eligible_languages"])


if __name__ == "__main__":
    unittest.main()
