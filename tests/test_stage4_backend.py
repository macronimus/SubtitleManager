import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from backend.settings import AppSettings
from execution import download_subtitles
from execution.inventory_repair import merge_retry_items
from execution.search_metadata import apply_search_metadata_to_video, build_search_metadata, project_effective_media


class Stage4BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-stage4-")
        root = Path(self.temp_dir.name)
        self.path = str(root / "Wrong Movie.mkv")
        Path(self.path).write_bytes(b"media")
        self.media = {
            "path": self.path,
            "name": Path(self.path).name,
            "display_name": "Wrong Movie (2021)",
            "type": "movie",
            "title": "Wrong Movie",
            "year": 2021,
            "subtitle_languages": [],
            "embedded_subtitle_languages": [],
            "subtitles": [],
            "size": 5,
            "modified_time": 2.0,
            "_scan_fingerprint_size": 5,
            "_scan_fingerprint_mtime": 2.0,
            "imdb_id": "tt-old",
            "hashes": {"opensubtitles": "old"},
        }
        self.original = {
            "settings_manager": main.settings_manager,
            "library_manager": main.library_manager,
            "ignored_manager": main.ignored_manager,
            "require_storage_ready": main.require_storage_ready,
            "automation_retry_state": copy.deepcopy(main.automation_retry_state),
            "automation_retry_durable_snapshot": copy.deepcopy(main.automation_retry_durable_snapshot),
            "automation_retry_storage_error": main.automation_retry_storage_error,
            "automation_retry_path": main.AUTOMATION_RETRY_STATE_PATH,
            "runtime_admission_state": copy.deepcopy(main.runtime_admission_state),
            "storage_diagnostics_initialized": main.storage_diagnostics_initialized,
        }
        self.settings = AppSettings(languages=["en", "sl"], path_mode="portable")
        main.settings_manager = SimpleNamespace(get=lambda: self.settings, storage_status=lambda: {"available": True})
        main.library_manager = SimpleNamespace(
            get_all=lambda: [copy.deepcopy(self.media)],
            get_by_path=lambda path: copy.deepcopy(self.media) if path == self.path else None,
            storage_status=lambda: {"available": True},
        )
        main.ignored_manager = SimpleNamespace(is_ignored=lambda _path: False, storage_status=lambda: {"available": True})
        main.require_storage_ready = lambda *_required: None
        main.automation_retry_state.clear()
        main.automation_retry_state.update(main.default_automation_retry_state())
        main.automation_retry_state["items"][main.normalize_fs_path(self.path)] = {
            "path": self.path,
            "first_seen_at": "2026-01-01T00:00:00",
            "last_seen_at": "2026-09-01T00:00:00",
            "languages": {
                "en": {"attempt_count": 3, "last_attempt_at": "2026-09-01T00:00:00", "next_eligible_at": 20.0, "last_result": "failed", "retired_at": "2026-09-02T00:00:00", "retire_reason": "old"},
                "sl": {"attempt_count": 1, "last_attempt_at": "2026-09-01T00:00:00", "next_eligible_at": 0.0, "last_result": "missing"},
            },
            "last_download": {"batch_id": "historic"},
            "subtitle_provenance": {"/x.en.srt": {"record_id": "a" * 32, "original_media_path": self.path}},
        }
        main.automation_retry_durable_snapshot = copy.deepcopy(main.automation_retry_state)
        main.automation_retry_storage_error = None
        main.runtime_admission_state.update(owner=None, reason=None)
        main.storage_diagnostics_initialized = True
        main.AUTOMATION_RETRY_STATE_PATH = root / "automation_retry_state.json"
        main.automation_retry_store.path = main.AUTOMATION_RETRY_STATE_PATH
        self.client = TestClient(main.app)

    def tearDown(self):
        for name, value in self.original.items():
            if name == "automation_retry_state":
                main.automation_retry_state.clear()
                main.automation_retry_state.update(value)
            elif name == "automation_retry_durable_snapshot":
                main.automation_retry_durable_snapshot = value
            elif name == "runtime_admission_state":
                main.runtime_admission_state.update(value)
            elif name == "automation_retry_path":
                main.AUTOMATION_RETRY_STATE_PATH = value
            else:
                setattr(main, name, value)
        self.temp_dir.cleanup()

    def test_put_reset_persists_correction_and_preserves_history(self):
        details = self.client.get("/api/media/details", params={"path": self.path})
        self.assertEqual(200, details.status_code)
        token = details.json()["search_metadata"]["revision"]
        response = self.client.put("/api/media/search-metadata", json={
            "path": self.path,
            "expected_revision": token,
            "overrides": {"type": "movie", "title": "Correct Movie", "year": 2020},
        })
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertTrue(payload["changed"])
        self.assertEqual(["en", "sl"], payload["retry_reset"]["languages"])
        self.assertFalse(payload["download_started"])
        state = main.automation_retry_state["items"][main.normalize_fs_path(self.path)]
        self.assertEqual("historic", state["last_download"]["batch_id"])
        self.assertEqual("a" * 32, state["subtitle_provenance"]["/x.en.srt"]["record_id"])
        self.assertEqual("Correct Movie", self.client.get("/api/media").json()[0]["title"])
        self.assertEqual("Wrong Movie", self.media["title"])

        reset_token = payload["search_metadata"]["revision"]
        reset = self.client.request("DELETE", "/api/media/search-metadata", json={"path": self.path, "expected_revision": reset_token})
        self.assertEqual(200, reset.status_code)
        self.assertFalse(reset.json()["search_metadata"]["has_override"])
        envelope = state["search_overrides"]
        self.assertIsNone(envelope["values"])
        self.assertEqual(2, envelope["revision"])

        stale = self.client.put("/api/media/search-metadata", json={
            "path": self.path,
            "expected_revision": token,
            "overrides": {"type": "movie", "title": "Stale", "year": 2020},
        })
        self.assertEqual(409, stale.status_code)
        self.assertEqual("search_metadata_stale", stale.json()["code"])

    def test_metadata_write_failure_restores_retry_and_durable_snapshots(self):
        details = self.client.get("/api/media/details", params={"path": self.path})
        token = details.json()["search_metadata"]["revision"]
        before_state = copy.deepcopy(main.automation_retry_state)
        before_durable = copy.deepcopy(main.automation_retry_durable_snapshot)
        failure = main.StorageUnavailableError(
            "automation_retry", "write failed", main.AUTOMATION_RETRY_STATE_PATH, operation="write"
        )
        with patch.object(main, "save_automation_retry_state_locked", side_effect=failure):
            response = self.client.put("/api/media/search-metadata", json={
                "path": self.path,
                "expected_revision": token,
                "overrides": {"type": "movie", "title": "Will Not Persist", "year": 2020},
            })
        self.assertEqual(503, response.status_code)
        self.assertEqual(before_state, main.automation_retry_state)
        self.assertEqual(before_durable, main.automation_retry_durable_snapshot)

    def test_effective_projection_and_video_invalidation(self):
        envelope = {"version": 1, "revision": 1, "values": {"type": "movie", "title": "Correct", "year": 2020}, "updated_at": None}
        projected = project_effective_media(self.media, envelope)
        self.assertEqual("Correct", projected["title"])
        self.assertEqual("tt-old", self.media["imdb_id"])
        self.assertEqual(["imdb_id", "tmdb_id"], build_search_metadata(self.media, envelope)["search_safety"]["suppressed_external_ids"])

        from subliminal.video import Movie
        original = Movie(self.path, "Wrong Movie", year=2021, external_ids={"imdb_id": "tt-old"}, hashes={"opensubtitles": "old"}, size=5)
        corrected = apply_search_metadata_to_video(original, envelope)
        self.assertIsInstance(corrected, Movie)
        self.assertEqual((self.path, "Correct", 2020), (corrected.name, corrected.title, corrected.year))
        self.assertEqual({}, corrected.hashes)
        self.assertEqual(5, corrected.size)
        self.assertEqual("tt-old", original.external_ids["imdb_id"])
        self.assertEqual({}, corrected.external_ids)

    def test_episode_corrections_cover_identity_matrix_and_real_boundary(self):
        from subliminal.video import Episode, Movie

        base = Episode(
            self.path,
            "Correct Series",
            1,
            [1, 2],
            original_series=True,
            year=2020,
            title="Episode title",
            external_ids={
                "imdb_id": "episode-old", "tmdb_id": "11", "tvdb_id": "22",
                "series_imdb_id": "series-imdb", "series_tmdb_id": "33", "series_tvdb_id": "44",
            },
            alternative_series=["Series Alias"],
            hashes={"opensubtitles": "old"},
            size=5,
        )

        def envelope(values):
            return {"version": 1, "revision": 1, "values": values, "updated_at": None}

        single_base = Episode(
            self.path,
            "Correct Series",
            1,
            [1],
            original_series=True,
            year=2020,
            title="Episode title",
            external_ids={
                "imdb_id": "episode-old", "tmdb_id": "11", "tvdb_id": "22",
                "series_imdb_id": "series-imdb", "series_tmdb_id": "33", "series_tvdb_id": "44",
            },
            alternative_series=["Series Alias"],
            hashes={"opensubtitles": "old"},
            size=5,
        )

        same = apply_search_metadata_to_video(single_base, envelope({
            "type": "episode", "series": "Correct Series", "year": 2020, "season": 1, "episode": 1,
        }))
        self.assertIsInstance(same, Episode)
        self.assertTrue(same.original_series)
        self.assertEqual(single_base.external_ids, same.external_ids)
        self.assertEqual({"opensubtitles": "old"}, same.hashes)

        season_changed = apply_search_metadata_to_video(single_base, envelope({
            "type": "episode", "series": "Correct Series", "year": 2020, "season": 2, "episode": 3,
        }))
        self.assertIsInstance(season_changed, Episode)
        self.assertTrue(season_changed.original_series)
        self.assertEqual({
            "series_imdb_id": "series-imdb", "series_tmdb_id": "33", "series_tvdb_id": "44",
        }, season_changed.external_ids)
        self.assertIsNone(season_changed.title)
        self.assertEqual({}, season_changed.hashes)

        series_changed = apply_search_metadata_to_video(base, envelope({
            "type": "episode", "series": "Other Series", "year": 2021, "season": 1, "episode": 1,
        }))
        self.assertIsInstance(series_changed, Episode)
        self.assertFalse(series_changed.original_series)
        self.assertEqual({}, series_changed.external_ids)
        self.assertEqual([], list(series_changed.alternative_series or []))
        self.assertIsNone(series_changed.country)

        multi_to_single = apply_search_metadata_to_video(base, envelope({
            "type": "episode", "series": "Correct Series", "year": 2020, "season": 1, "episode": 1,
        }))
        self.assertEqual(season_changed.external_ids, multi_to_single.external_ids)
        self.assertEqual({}, multi_to_single.hashes)

        movie_to_episode = apply_search_metadata_to_video(
            Movie(self.path, "Wrong Movie", year=2020, external_ids={"imdb_id": "movie-old"}, hashes={"h": "x"}, size=5),
            envelope({"type": "episode", "series": "Correct Series", "year": 2020, "season": 1, "episode": 2}),
        )
        self.assertIsInstance(movie_to_episode, Episode)
        self.assertEqual(2, movie_to_episode.episode)
        self.assertEqual({}, movie_to_episode.external_ids)
        self.assertEqual({}, movie_to_episode.hashes)

    def test_manual_auto_and_search_only_callers_receive_corrected_episode(self):
        from subliminal.video import Episode

        original = Episode(self.path, "Wrong Series", 1, [1], original_series=True, year=2020, title="Old", size=5)
        entry = {
            "effective": {"type": "episode", "title": None, "series": "Correct Series", "year": 2020, "season": 1, "episode": 2},
            "has_override": True,
            "revision": "a" * 64,
            "correction_revision": 1,
        }
        seen = []

        def fake_download_best(videos, *_args, **_kwargs):
            video = next(iter(videos))
            seen.append(video)
            return {video: []}

        common = {
            "paths": [self.path],
            "languages": ["en"],
            "providers": ["fake"],
            "provider_credentials": {},
            "search_metadata_by_path": {self.path: entry},
            "delay_seconds": 0,
            "overwrite_existing": False,
            "overwrite_paths": [],
        }
        with patch.object(download_subtitles, "resolve_providers", return_value=([], ["fake"])), \
             patch.object(download_subtitles, "build_provider_configs", return_value={}), \
             patch.object(download_subtitles, "configure_provider_cache"), \
             patch.object(download_subtitles, "install_redaction_filter"), \
             patch.object(download_subtitles, "scan_video", return_value=original), \
             patch.object(download_subtitles, "get_scores", return_value={"hash": 100}), \
             patch.object(download_subtitles, "download_best_subtitles", side_effect=fake_download_best):
            for mode in ("manual", "auto"):
                result = download_subtitles.download_batch(dict(common, mode=mode, batch_id=mode))
                self.assertEqual(1, result["processed"])
                self.assertEqual("Correct Series", seen[-1].series)
                self.assertEqual(2, seen[-1].episode)

        class FakePool:
            def __init__(self, **_kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def list_subtitles(self, video, _languages):
                seen.append(video)
                return []

        provider_manager = {"fake": SimpleNamespace(plugin=SimpleNamespace(check_languages=lambda _languages: {"en"}))}
        search_config = dict(common, action="search_only", search_only=True)
        with patch.object(download_subtitles, "resolve_providers", return_value=([], ["fake"])), \
             patch.object(download_subtitles, "build_provider_configs", return_value={}), \
             patch.object(download_subtitles, "configure_provider_cache"), \
             patch.object(download_subtitles, "install_redaction_filter"), \
             patch.object(download_subtitles, "provider_manager", provider_manager), \
             patch.object(download_subtitles, "DiagnosticProviderPool", FakePool), \
             patch.object(download_subtitles, "scan_video", return_value=original), \
             patch.object(download_subtitles, "get_scores", return_value={"hash": 100}):
            result = download_subtitles.search_only_batch(search_config)
        self.assertTrue(result["success"])
        self.assertEqual("Correct Series", seen[-1].series)
        self.assertEqual(2, seen[-1].episode)

    def test_execution_boundary_handles_parse_failure_only_with_active_correction(self):
        from subliminal.exceptions import GuessingError

        parse_failure = GuessingError(f"Insufficient data to process the guess for {self.path!r}")
        entry = {
            "effective": {"type": "movie", "title": "Correct", "year": 2020},
            "has_override": True,
            "revision": "a" * 64,
        }
        with patch.object(download_subtitles, "scan_video", side_effect=parse_failure):
            video = download_subtitles.scan_video_for_search(self.path, {"search_metadata_by_path": {self.path: entry}})
        self.assertEqual("Correct", video.title)
        self.assertEqual(Path(self.path).stat().st_size, video.size)

        episode_entry = {
            "effective": {
                "type": "episode", "title": None, "series": "Correct Series",
                "year": 2020, "season": 1, "episode": 2,
            },
            "has_override": True,
            "revision": "b" * 64,
        }
        with patch.object(download_subtitles, "scan_video", side_effect=parse_failure):
            episode_video = download_subtitles.scan_video_for_search(
                self.path, {"search_metadata_by_path": {self.path: episode_entry}}
            )
        self.assertEqual("Correct Series", episode_video.series)
        self.assertEqual(2, episode_video.episode)
        self.assertEqual(Path(self.path).stat().st_size, episode_video.size)

        with patch.object(download_subtitles, "scan_video", side_effect=ValueError("permission denied")):
            with self.assertRaises(ValueError):
                download_subtitles.scan_video_for_search(self.path, {"search_metadata_by_path": {self.path: entry}})

        for failure in (
            PermissionError("guessit permission denied"),
            RuntimeError("guessit unrelated failure"),
            ValueError("guessit unrelated failure"),
        ):
            with patch.object(download_subtitles, "scan_video", side_effect=failure):
                with self.assertRaises(type(failure)):
                    download_subtitles.scan_video_for_search(self.path, {"search_metadata_by_path": {self.path: entry}})

        from guessit.api import GuessitException
        with patch.object(download_subtitles, "scan_video", side_effect=GuessitException(self.path, {})):
            with self.assertRaises(GuessitException):
                download_subtitles.scan_video_for_search(self.path, {"search_metadata_by_path": {self.path: entry}})

        with patch.object(download_subtitles, "scan_video", side_effect=parse_failure), \
             patch("execution.search_metadata.open", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                download_subtitles.scan_video_for_search(self.path, {"search_metadata_by_path": {self.path: entry}})

    def test_details_uses_one_correction_snapshot_for_both_projections(self):
        envelope = {"version": 1, "revision": 1, "values": {"type": "movie", "title": "Stable", "year": 2020}, "updated_at": None}
        main.automation_retry_state["items"][main.normalize_fs_path(self.path)]["search_overrides"] = envelope
        with patch.object(main, "get_search_override_for_path_readonly", return_value=copy.deepcopy(envelope)) as getter:
            response = self.client.get("/api/media/details", params={"path": self.path})
        self.assertEqual(200, response.status_code)
        payload = response.json()
        self.assertEqual(1, getter.call_count)
        self.assertEqual(payload["search_metadata"]["revision"], payload["media"]["search_metadata"]["revision"])
        self.assertEqual(payload["search_metadata"]["effective"], {
            "type": "movie", "title": payload["media"]["title"], "series": None,
            "year": payload["media"]["year"], "season": None, "episode": None,
        })

    def test_relocation_correction_ambiguity_stays_unresolved_and_visible(self):
        def envelope(title, revision):
            return {
                "version": 1,
                "revision": revision,
                "values": {"type": "movie", "title": title, "year": 2020},
                "updated_at": None,
            }

        first = {"search_overrides": envelope("First", 1), "path": self.path}
        second = {"search_overrides": envelope("Second", 1), "path": self.path}
        third = {"search_overrides": envelope("Third", 1), "path": self.path}
        ambiguous = merge_retry_items(first, second)
        self.assertNotIn("search_overrides", ambiguous)
        self.assertTrue(ambiguous["search_override_needs_review"])
        self.assertEqual(2, len(ambiguous["search_override_conflicts"]))

        three_way = merge_retry_items(ambiguous, third)
        self.assertNotIn("search_overrides", three_way)
        self.assertTrue(three_way["search_override_needs_review"])
        self.assertEqual(3, len(three_way["search_override_conflicts"]))

        tombstone = {"search_overrides": {"version": 1, "revision": 4, "values": None, "updated_at": "now"}}
        self.assertEqual(
            tombstone["search_overrides"],
            merge_retry_items(tombstone, first, destination_correction_authoritative=True)["search_overrides"],
        )
        self.assertEqual(
            first["search_overrides"],
            merge_retry_items(first, tombstone, destination_correction_authoritative=True)["search_overrides"],
        )
        source_tombstone_ambiguity = merge_retry_items(tombstone, first)
        self.assertNotIn("search_overrides", source_tombstone_ambiguity)
        self.assertTrue(source_tombstone_ambiguity["search_override_needs_review"])
        self.assertEqual(2, len(source_tombstone_ambiguity["search_override_conflicts"]))

        item = main.automation_retry_state["items"][main.normalize_fs_path(self.path)]
        item["search_override_needs_review"] = True
        item["search_override_conflicts"] = copy.deepcopy(three_way["search_override_conflicts"])
        rows = main.collect_downloaded_subtitle_inventory_rows()
        row = next(row for row in rows if row["media_path"] == self.path)
        self.assertEqual("needs_review", row["status"])
        self.assertEqual("destination_conflict", row["status_reason"])


if __name__ == "__main__":
    unittest.main()
