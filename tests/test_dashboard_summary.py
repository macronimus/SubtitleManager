import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from fastapi import HTTPException

from backend import main
from backend.dashboard import DashboardSummaryCache
from backend.settings import AppSettings
from backend.storage import JsonStore, StorageUnavailableError
from execution.dashboard_summary import aggregate_automation_queue, aggregate_library_coverage, subtitle_coverage


class DashboardSummaryTests(unittest.TestCase):
    def test_coverage_matches_dashboard_language_rules(self):
        summary = aggregate_library_coverage(
            [
                {"type": " Movie ", "subtitle_languages": [" EN ", "en-us"]},
                {"type": "episode", "subtitle_languages": ["en-GB"]},
                {"type": "unrecognized", "subtitle_languages": ["sl"]},
            ],
            [" EN ", "en", "sl"],
        )

        self.assertEqual(3, summary["total"])
        self.assertEqual({"total": 1, "has": 0, "partial": 1, "missing": 0}, summary["movie"])
        self.assertEqual({"total": 1, "has": 0, "partial": 1, "missing": 0}, summary["episode"])
        self.assertEqual({"total": 1, "has": 0, "partial": 1, "missing": 0}, summary["video"])
        self.assertEqual("has", subtitle_coverage({"subtitle_languages": [], "has_subtitle": True}, []))
        self.assertEqual("missing", subtitle_coverage({"subtitle_languages": ["en"]}, ["sl"]))

    def test_three_letter_languages_cannot_block_dashboard_refresh(self):
        # "the" is a valid ISO 639-3 code outside the bibliographic converter.
        rows = [
            {"path": "/media/a.mkv", "type": "movie", "embedded_subtitle_languages": ["the"]},
            {"path": "/media/b.mkv", "type": "movie", "subtitle_languages": ["zzz", "ger"]},
        ]
        summary, _ = main._build_dashboard_summary_payload(
            rows, AppSettings(languages=["de"]), set(), {}, 1700000000
        )
        self.assertEqual({"total": 2, "has": 1, "partial": 0, "missing": 1}, summary["library"]["movie"])
        self.assertEqual("has", subtitle_coverage(rows[0], ["the"]))
        self.assertEqual(1, summary["worklist"]["missing"])

    def test_queue_shape_counts_pending_without_retired_rows(self):
        summary = aggregate_automation_queue(
            [
                {"queue_domain": "missing_backlog", "eligibility_bucket": "eligible"},
                {"queue_domain": "missing_backlog", "eligibility_bucket": "blocked_backoff"},
                {"queue_domain": "missing_backlog", "eligibility_bucket": "retired"},
                {"queue_domain": "upgrade_candidates", "eligibility_bucket": "blocked_age"},
            ]
        )

        self.assertEqual(
            {
                "eligible_now_count": 1,
                "blocked_backoff_count": 1,
                "blocked_age_count": 0,
                "retired_count": 1,
                "pending_total_count": 2,
            },
            summary["missing_backlog"],
        )
        self.assertEqual(1, summary["upgrade_candidates"]["pending_total_count"])
        self.assertEqual(3, summary["combined_pending_total_count"])

    def test_snapshot_aggregation_uses_frozen_corrections_and_performs_no_file_io(self):
        corrected_path = "/media/corrected.mkv"
        missing_path = "/media/missing.mkv"
        ignored_path = "/media/ignored.mkv"
        corrected = {
            "path": corrected_path,
            "type": "video",
            "title": "Scanned",
            "year": 2016,
            "subtitles": [{"path": "/media/corrected.en.srt", "language": "en", "source": "local"}],
            "subtitle_languages": ["en"],
        }
        missing = {"path": missing_path, "type": "episode", "subtitle_languages": []}
        ignored = {"path": ignored_path, "type": "movie", "subtitle_languages": []}
        retry_item = {
            "path": corrected_path,
            "first_seen_at": "2026-01-01T00:00:00",
            "languages": {},
            "search_overrides": {
                "version": 1,
                "revision": 1,
                "values": {"type": "movie", "title": "Corrected", "year": 2016},
                "updated_at": None,
            },
            "subtitle_provenance": {
                "/media/corrected.en.srt": {"score_raw": 10, "score_percent": 50}
            },
        }
        retry_items = {main.normalize_fs_path(corrected_path): retry_item}
        settings = AppSettings(languages=["en"])

        with mock.patch.object(main, "_get_retry_item_for_media_readonly", side_effect=AssertionError("live retry read")), \
             mock.patch.object(main.os.path, "isfile", side_effect=AssertionError("filesystem stat")), \
             mock.patch.object(main, "save_automation_retry_state_locked") as save:
            summary, _ = main._build_dashboard_summary_payload(
                [corrected, missing, ignored],
                settings,
                {main.normalize_fs_path(ignored_path)},
                retry_items,
                datetime(2026, 10, 4).timestamp(),
            )

        self.assertEqual(2, summary["library"]["total"])
        self.assertEqual(1, summary["library"]["movie"]["has"])
        self.assertEqual(1, summary["library"]["episode"]["missing"])
        self.assertEqual({"missing": 1, "upgrade": 1, "total": 2}, summary["worklist"])
        self.assertEqual(1, summary["queue"]["upgrade_candidates"]["eligible_now_count"])
        save.assert_not_called()

    def test_store_revisions_advance_only_after_successful_load_or_save(self):
        with tempfile.TemporaryDirectory(dir=Path("cache").resolve()) as root:
            events = []
            store = JsonStore(
                Path(root) / "state.json",
                store_name="test",
                default_factory=dict,
                on_change=events.append,
            )
            self.assertEqual(0, store.revision)
            self.assertEqual({}, store.load())
            self.assertEqual(1, store.revision)
            store.save({"ready": True})
            self.assertEqual(2, store.revision)
            self.assertEqual([1, 2], events)

            with mock.patch(
                "backend.storage.atomic_write_json",
                side_effect=StorageUnavailableError("test", "write failed", operation="write"),
            ):
                with self.assertRaises(StorageUnavailableError):
                    store.save({"ready": False})
            self.assertEqual(2, store.revision)
            self.assertEqual([1, 2], events)

            callback_failure = JsonStore(
                Path(root) / "callback.json",
                store_name="test",
                default_factory=dict,
                on_change=lambda revision: (_ for _ in ()).throw(RuntimeError("observer failed")),
            )
            callback_failure.load()
            callback_failure.save({"saved": True})
            self.assertEqual(2, callback_failure.revision)

    def test_cache_keeps_old_snapshot_stale_and_rejects_racing_publication(self):
        cache = DashboardSummaryCache()
        revisions = {"settings": 1}
        serial = cache.change_serial()
        payload = {"generated_at": "first", "library": {"total": 1}}
        self.assertTrue(cache.publish(payload, revisions, change_serial=serial, next_deadline=0))
        self.assertFalse(cache.read(10)["stale"])

        cache.mark_dirty("library", 2)
        stale = cache.read(10)
        self.assertTrue(stale["stale"])
        self.assertEqual("first", stale["generated_at"])
        self.assertFalse(
            cache.publish(
                {"generated_at": "raced"},
                revisions,
                change_serial=serial,
                next_deadline=0,
            )
        )
        self.assertTrue(cache.should_refresh({"settings": 2}, 11))

    def test_policy_deadlines_cover_backoff_retirement_and_local_year_change(self):
        now_ts = datetime(2026, 10, 4, 12, 0, 0).timestamp()
        release_deadline = datetime(2027, 1, 1).timestamp()
        settings = AppSettings(
            languages=["en"],
            automation_retire_min_age_days=10,
            automation_retire_min_attempts=2,
            automation_download_release_max_age_years=10,
            automation_replace_if_better_score=False,
        )
        first_seen = datetime.fromtimestamp(now_ts - 5 * 86400).isoformat()
        media = {"path": "/media/old.mkv", "year": 2016, "subtitle_languages": []}
        retry_item = {
            "path": media["path"],
            "first_seen_at": first_seen,
            "languages": {"en": {"attempt_count": 2, "last_result": "failed"}},
        }
        retry_items = {main.normalize_fs_path(media["path"]): retry_item}
        retirement_deadline = datetime.fromisoformat(first_seen).timestamp() + 10 * 86400

        def deadline(row, items, timestamp):
            return main._build_dashboard_summary_payload([row], settings, set(), items, timestamp)[1]

        self.assertEqual(retirement_deadline, deadline(media, retry_items, now_ts))
        retry_item["languages"]["en"]["next_eligible_at"] = now_ts + 3600
        self.assertEqual(now_ts + 3600, deadline(media, retry_items, now_ts))
        self.assertLess(retirement_deadline, release_deadline)
        retry_item["languages"].clear()
        self.assertEqual(release_deadline, deadline(media, retry_items, now_ts))
        year_end = datetime(2026, 12, 31, 12).timestamp()
        self.assertEqual(release_deadline, deadline(media, {}, year_end))
        self.assertEqual(datetime(2028, 1, 1).timestamp(), deadline(dict(media, year=2017), retry_items, year_end))

    def test_summary_get_is_cache_only_and_returns_503_without_a_snapshot(self):
        original_cache = main.dashboard_summary_cache
        cache = DashboardSummaryCache()
        main.dashboard_summary_cache = cache
        try:
            with self.assertRaises(HTTPException) as unavailable:
                main.get_dashboard_summary()
            self.assertEqual(503, unavailable.exception.status_code)

            cache.publish(
                {"generated_at": "cached", "library": {"total": 5}},
                {},
                change_serial=cache.change_serial(),
                next_deadline=0,
            )
            with mock.patch.object(main, "_dashboard_summary_source_revisions", side_effect=AssertionError("hot-path source lock")), \
                 mock.patch.object(main, "require_storage_ready", side_effect=AssertionError("hot-path storage scan")):
                result = main.get_dashboard_summary()
            self.assertEqual("cached", result["generated_at"])
            self.assertFalse(result["stale"])
            cache.set_storage_available(False)
            with self.assertRaises(HTTPException) as unavailable:
                main.get_dashboard_summary()
            self.assertEqual(503, unavailable.exception.status_code)
        finally:
            main.dashboard_summary_cache = original_cache

    def test_refresh_job_is_independent_and_coalesced(self):
        original_scheduler = main.scheduler
        registered = []
        main.scheduler = mock.Mock()
        main.scheduler.add_job.side_effect = lambda *args, **kwargs: registered.append((args, kwargs))
        try:
            main.register_dashboard_summary_refresh_job()
        finally:
            main.scheduler = original_scheduler

        self.assertEqual(1, len(registered))
        args, kwargs = registered[0]
        self.assertEqual(main.refresh_dashboard_summary_job, args[0])
        self.assertEqual("interval", args[1])
        self.assertEqual(1, kwargs["seconds"])
        self.assertEqual("dashboard_summary_refresh", kwargs["id"])
        self.assertEqual(1, kwargs["max_instances"])
        self.assertTrue(kwargs["coalesce"])


if __name__ == "__main__":
    unittest.main()
