import asyncio
import copy
import json
import unittest
import os
import tempfile
import time
from pathlib import Path
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from execution.inventory_repair import (
    build_media_index,
    build_subtitle_index,
    candidate_matches,
    candidate_is_high_confidence,
    classify_status,
    is_within,
    merge_provenance,
    scan_evidence_is_complete,
    merge_retry_items,
)
from backend import main
from backend.library import LibraryManager
from backend.settings import AppSettings


class InventoryRepairTests(unittest.TestCase):
    def test_commonpath_containment_does_not_accept_prefix_siblings(self):
        self.assertTrue(is_within("/library/movies/a.mkv", "/library"))
        self.assertFalse(is_within("/library2/movies/a.mkv", "/library"))

    def test_media_and_subtitle_indexes_preserve_duplicates(self):
        media = [
            {"path": "/library/a/Release.mkv", "size": 10},
            {"path": "/library/b/Release.mkv", "size": 10},
        ]
        subtitles = [
            {"media_path": "/library/a/Release.mkv", "path": "/library/a/Release.en.srt", "language": "en"},
            {"media_path": "/library/a/Release.mkv", "path": "/library/a/Release.en.ass", "language": "en"},
        ]
        media_index = build_media_index(media)
        expected_media = {os.path.normcase(os.path.normpath(path)) for path in ("/library/a/Release.mkv", "/library/b/Release.mkv")}
        self.assertEqual(expected_media, next(value for key, value in media_index.items() if key[1] == 10))
        subtitle_index = build_subtitle_index(subtitles)
        normalized_media = os.path.normcase(os.path.normpath("/library/a/Release.mkv"))
        self.assertTrue(any(key[0] == normalized_media and key[2] == "en" and key[1].endswith(".srt") for key in subtitle_index))
        self.assertTrue(any(key[0] == normalized_media and key[2] == "en" and key[1].endswith(".ass") for key in subtitle_index))

    def test_matching_uses_full_basename_size_and_language(self):
        media = [{"path": "/library/new/Release.mkv", "size": 10}]
        subtitles = [{"media_path": "/library/new/Release.mkv", "path": "/library/new/Release.en.srt", "language": "en"}]
        record = {
            "media_path": "/library/old/Release.mkv",
            "subtitle_path": "/library/old/Release.en.srt",
            "language": "en",
            "media_identity": {"filename": "Release.mkv", "size": 10},
        }
        self.assertEqual(1, len(candidate_matches(record, media, subtitles)))
        record["media_identity"]["filename"] = "Other.Release.mkv"
        self.assertEqual([], candidate_matches(record, media, subtitles))

    def test_status_precedence_keeps_unknown_access_unavailable(self):
        self.assertEqual(("needs_review", "destination_conflict"), classify_status(media_exists=True, subtitle_exists=True, conflict=True))
        self.assertEqual(("source_unavailable", "root_unavailable"), classify_status(media_exists=False, subtitle_exists=False, source_accessible=False))
        self.assertEqual(("missing", "both_missing"), classify_status(media_exists=False, subtitle_exists=False))

    def test_incomplete_or_cancelled_scan_cannot_prove_a_move(self):
        self.assertFalse(scan_evidence_is_complete(configured_roots=["/library"], completed_scan_paths=["/library"], incomplete_scan_paths=["/library/partial"]))
        self.assertFalse(scan_evidence_is_complete(configured_roots=["/library"], completed_scan_paths=["/library"], incomplete_scan_paths=[], cancelled=True))
        self.assertTrue(scan_evidence_is_complete(configured_roots=["/library"], completed_scan_paths=["/library"], incomplete_scan_paths=[]))
        self.assertFalse(scan_evidence_is_complete(configured_roots=["/library"], completed_scan_paths=["/library/only-subdir"], incomplete_scan_paths=[]))
        self.assertFalse(scan_evidence_is_complete(configured_roots=["/library"], completed_scan_paths=["/library"], incomplete_scan_paths=[], settings_signature="old", current_signature="new"))

    def test_high_confidence_requires_positive_size_and_known_language(self):
        candidate = {"media_path": "/library/new/Release.mkv", "subtitle_path": "/library/new/Release.en.srt", "media_size": 10, "language": "en"}
        self.assertTrue(candidate_is_high_confidence({"media_identity": {"filename": "Release.mkv", "size": 10}, "language": "en"}, candidate))
        self.assertFalse(candidate_is_high_confidence({"media_identity": {"filename": "Release.mkv", "size": None}, "language": "en"}, candidate))
        self.assertFalse(candidate_is_high_confidence({"media_identity": {"filename": "Release.mkv", "size": 10}, "language": "und"}, candidate))

    def test_retry_merge_preserves_counters_timestamps_and_opaque_history(self):
        merged = merge_retry_items(
            {"first_seen_at": "2026-02-01T00:00:00+00:00", "last_seen_at": "2026-02-02T00:00:00+00:00", "attempt_count": 2, "languages": {"en": {"attempts": 4}}, "opaque": {"destination": True}},
            {"first_seen_at": "2026-01-01T00:00:00+00:00", "last_seen_at": "2026-03-01T00:00:00+00:00", "attempt_count": 7, "languages": {"sl": {"attempts": 1}}, "opaque_source": "kept", "last_download": {"downloaded_at": "2026-01-01T00:00:00+00:00", "history": ["old"]}},
        )
        self.assertEqual("2026-01-01T00:00:00+00:00", merged["first_seen_at"])
        self.assertEqual("2026-03-01T00:00:00+00:00", merged["last_seen_at"])
        self.assertEqual(2, merged["attempt_count"])
        self.assertIn("sl", merged["languages"])
        self.assertEqual("kept", merged["opaque_source"])
        self.assertIn("old", merged["last_download"]["history"])

        overlapping = merge_retry_items(
            {"attempt_count": 2, "languages": {"en": {"attempt_count": 1, "retired_at": None}}},
            {"attempt_count": 7, "languages": {"en": {"attempt_count": 9, "retired_at": "2026-01-01T00:00:00+00:00", "opaque": "source"}}},
        )
        self.assertEqual(2, overlapping["attempt_count"])
        self.assertEqual(1, overlapping["languages"]["en"]["attempt_count"])
        self.assertIsNone(overlapping["languages"]["en"]["retired_at"])

    def test_retry_merge_existing_destination_correction_wins_over_relocated_source(self):
        destination = {
            "search_overrides": {
                "version": 1,
                "revision": 4,
                "values": {"type": "movie", "title": "Destination", "year": 2020},
                "updated_at": "2026-09-22T12:00:00+00:00",
            }
        }
        source = {
            "search_overrides": {
                "version": 1,
                "revision": 2,
                "values": {"type": "movie", "title": "Relocated source", "year": 2020},
                "updated_at": "2026-09-22T11:00:00+00:00",
            }
        }
        merged = merge_retry_items(destination, source, destination_correction_authoritative=True)
        self.assertEqual(destination["search_overrides"], merged["search_overrides"])
        self.assertNotIn("search_override_needs_review", merged)

        tombstone = {
            "search_overrides": {
                "version": 1,
                "revision": 5,
                "values": None,
                "updated_at": "2026-09-22T12:00:00+00:00",
            }
        }
        merged_tombstone = merge_retry_items(tombstone, source, destination_correction_authoritative=True)
        self.assertEqual(tombstone["search_overrides"], merged_tombstone["search_overrides"])
        self.assertNotIn("search_override_needs_review", merged_tombstone)

    def test_pending_projection_replays_and_preserves_scanned_destination(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-projection-") as temp_dir:
            source = str(Path(temp_dir) / "old.mkv")
            destination = str(Path(temp_dir) / "new.mkv")
            library = LibraryManager(str(Path(temp_dir) / "library.json"))
            library.update_batch([
                {"path": source, "subtitles": [{"path": str(Path(temp_dir) / "old.en.srt"), "bad_sync": True}]},
                {"path": destination, "search_overrides": {"query": "new"}, "subtitles": [{"path": str(Path(temp_dir) / "new.en.srt"), "source": "external"}]},
            ])
            state_before = copy_state = dict(main.automation_retry_state)
            original_library = main.library_manager
            original_state = main.automation_retry_state.copy()
            try:
                main.library_manager = library
                main.automation_retry_state.clear()
                main.automation_retry_state.update({"version": 3, "items": {}, "retained_inventory": {}, "pending_library_repairs": {"record": {"source_media_path": source, "expected_media_path": destination, "expected_subtitle_path": str(Path(temp_dir) / "new.en.srt"), "bad_sync": True, "search_overrides": {"query": "old"}}}})
                with mock.patch.object(main, "save_automation_retry_state_locked"):
                    result = main._replay_pending_library_repairs(main.automation_retry_state["pending_library_repairs"])
                self.assertEqual(["record"], result["applied"])
                self.assertEqual({}, main.automation_retry_state["pending_library_repairs"])
                projected = next(item for item in library.get_all() if main.normalize_fs_path(item["path"]) == main.normalize_fs_path(destination))
                self.assertEqual({"query": "new"}, projected["search_overrides"])
                self.assertTrue(projected["subtitles"][0]["bad_sync"])
            finally:
                main.library_manager = original_library
                main.automation_retry_state.clear()
                main.automation_retry_state.update(original_state)

    def test_repair_fingerprint_changes_when_authoritative_library_changes(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-fingerprint-") as temp_dir:
            old_library = main.library_manager
            old_state = main.automation_retry_state.copy()
            try:
                path = str(Path(temp_dir) / "item.mkv")
                Path(path).write_bytes(b"item")
                main.library_manager = LibraryManager(str(Path(temp_dir) / "library.json"))
                main.library_manager.update_file({"path": path, "display_name": "before"})
                evidence = {"roots": [], "media_files": [], "subtitle_files": [], "settings_signature": "sig"}
                rows = [{"record_id": "r", "media_path": path, "subtitle_path": path, "status": "missing", "status_reason": "both_missing"}]
                first = main._inventory_preview_fingerprint(rows, evidence)
                main.library_manager.update_file({"path": path, "display_name": "after"})
                self.assertNotEqual(first, main._inventory_preview_fingerprint(rows, evidence))
            finally:
                main.library_manager = old_library
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_retained_collision_has_own_visible_current_and_original_locations(self):
        old_state = main.automation_retry_state.copy()
        old_settings = main.settings_manager
        old_ignored = main.ignored_manager
        destination = r"C:\library\new\Release.mkv"
        destination_subtitle = r"C:\library\new\Release.en.srt"
        original = r"C:\library\old\Release.mkv"
        original_subtitle = r"C:\library\old\Release.en.srt"
        try:
            main.automation_retry_state.clear()
            main.automation_retry_state.update({
                "version": 3,
                "items": {main.normalize_fs_path(destination): {"path": destination, "subtitle_provenance": {main.normalize_fs_path(destination_subtitle): {"record_id": "b" * 32, "language": "en", "downloaded_at": "2026-01-01T00:00:00+00:00"}}}},
                "retained_inventory": {"a" * 32: {"media_path": destination, "subtitle_path": destination_subtitle, "destination_record_id": "b" * 32, "status_reason": "destination_conflict", "provenance": {"record_id": "a" * 32, "language": "en", "original_media_path": original, "original_subtitle_path": original_subtitle}}},
                "pending_library_repairs": {},
            })
            main.settings_manager = mock.Mock()
            main.settings_manager.get.return_value = AppSettings(scan_paths=[])
            main.ignored_manager = mock.Mock()
            main.ignored_manager.is_ignored.return_value = False
            rows = main.collect_downloaded_subtitle_inventory_rows()
            retained = next(row for row in rows if row["record_id"] == "a" * 32)
            self.assertEqual("needs_review", retained["status"])
            self.assertEqual("destination_conflict", retained["status_reason"])
            self.assertEqual(destination, retained["media_path"])
            self.assertEqual(original, retained["original_media_path"])
            self.assertEqual(destination_subtitle, retained["subtitle_path"])
        finally:
            main.settings_manager = old_settings
            main.ignored_manager = old_ignored
            main.automation_retry_state.clear()
            main.automation_retry_state.update(old_state)

    def test_conflicting_event_provenance_is_not_spliced(self):
        destination = {"record_id": "a", "provider": "one", "subtitle_id": "1", "score_raw": 50}
        source = {"record_id": "b", "provider": "two", "subtitle_id": "2", "score_raw": 90}
        merged, compatible = merge_provenance(destination, source)
        self.assertFalse(compatible)
        self.assertEqual(50, merged["score_raw"])

    def test_repair_discovery_reuses_scanner_subdirectory_rules(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-repair-discovery-") as temp_dir:
            root = Path(temp_dir)
            film = root / "Film.mkv"
            film.write_bytes(b"film")
            (root / "Film.en.srt").write_text("same folder", encoding="utf-8")
            subs = root / "Subs"
            subs.mkdir()
            (subs / "en.srt").write_text("language named", encoding="utf-8")
            episode = root / "Show.S01E01.mkv"
            episode.write_bytes(b"episode")
            (root / "Show.S01E01").mkdir()
            (root / "Show.S01E01" / "sl.srt").write_text("episode direct", encoding="utf-8")
            episode_in_subs = root / "Show.S01E02.mkv"
            episode_in_subs.write_bytes(b"episode2")
            (subs / "Show.S01E02").mkdir()
            (subs / "Show.S01E02" / "fr.srt").write_text("episode nested", encoding="utf-8")
            nested_root = root / "Nested"
            nested_root.mkdir()
            nested_media = nested_root / "Nested.Release.mkv"
            nested_media.write_bytes(b"nested")
            (nested_root / "Nested.Release.en.srt").write_text("nested same folder", encoding="utf-8")
            escaped = root / "escaped.srt"
            escaped.write_text("outside", encoding="utf-8")
            escaped_link = subs / "escape.srt"
            try:
                escaped_link.symlink_to(escaped)
            except (OSError, NotImplementedError):
                escaped_link = None

            settings = AppSettings(
                scan_paths=[{"path": str(root)}],
                min_video_size_mb=0,
                detect_subdir_external_subtitles=True,
            )
            old_ignored = main.ignored_manager
            try:
                main.ignored_manager = mock.Mock()
                main.ignored_manager.is_ignored.return_value = False
                main.ignored_manager.get_all_paths.return_value = []
                evidence = main._inventory_repair_discover(settings)
            finally:
                main.ignored_manager = old_ignored

            normalize = main.normalize_fs_path
            discovered = {
                (normalize(item["media_path"]), normalize(item["path"]), item["language"])
                for item in evidence["subtitle_files"]
            }
            self.assertIn((normalize(film), normalize(subs / "en.srt"), "en"), discovered)
            self.assertIn((normalize(film), normalize(root / "Film.en.srt"), "en"), discovered)
            self.assertIn((normalize(episode), normalize(root / "Show.S01E01" / "sl.srt"), "sl"), discovered)
            self.assertIn((normalize(episode_in_subs), normalize(subs / "Show.S01E02" / "fr.srt"), "fr"), discovered)
            if escaped_link is not None:
                self.assertNotIn(normalize(escaped_link), {item[1] for item in discovered})

            overlap_settings = settings.model_copy(update={"scan_paths": [{"path": str(root)}, {"path": str(nested_root)}]})
            old_ignored = main.ignored_manager
            try:
                main.ignored_manager = mock.Mock()
                main.ignored_manager.is_ignored.return_value = False
                main.ignored_manager.get_all_paths.return_value = []
                overlap = main._inventory_repair_discover(overlap_settings)
            finally:
                main.ignored_manager = old_ignored
            self.assertEqual(len(overlap["media_files"]), len({item["path"] for item in overlap["media_files"]}))
            self.assertEqual(1, sum(normalize(item["path"]) == normalize(nested_media) for item in overlap["media_files"]))
            disabled_settings = settings.model_copy(update={"detect_subdir_external_subtitles": False})
            old_ignored = main.ignored_manager
            try:
                main.ignored_manager = mock.Mock()
                main.ignored_manager.is_ignored.return_value = False
                main.ignored_manager.get_all_paths.return_value = []
                disabled = main._inventory_repair_discover(disabled_settings)
            finally:
                main.ignored_manager = old_ignored
            self.assertNotIn(normalize(subs / "en.srt"), {normalize(item["path"]) for item in disabled["subtitle_files"]})

    def test_scan_merge_archives_overlapping_source_retry_item(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-merge-") as temp_dir:
            root = Path(temp_dir)
            destination = root / "new" / "Release.mkv"
            destination_subtitle = root / "new" / "Release.en.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_subtitle.write_text("subtitle", encoding="utf-8")
            source = root / "old" / "Release.mkv"
            source_subtitle = root / "old" / "Release.en.srt"
            source_id = "a" * 32
            source_item = {
                "path": str(source),
                "first_seen_at": "2026-01-01T00:00:00+00:00",
                "last_seen_at": "2026-02-01T00:00:00+00:00",
                "attempt_count": 7,
                "search_overrides": {
                    "version": 1,
                    "revision": 1,
                    "values": {"type": "movie", "title": "Relinked Release", "year": 2020},
                    "updated_at": None,
                },
                "languages": {"en": {"attempt_count": 9, "retired_at": "2026-02-01T00:00:00+00:00", "opaque": "source"}},
                "opaque_source": {"history": ["source"]},
                "subtitle_provenance": {
                    str(source_subtitle): {
                        "record_id": source_id,
                        "language": "en",
                        "media_identity": {"filename": "Release.mkv", "size": 5},
                    }
                },
            }
            destination_item = {
                "path": str(destination),
                "attempt_count": 1,
                "languages": {"en": {"attempt_count": 1, "retired_at": None}},
                "subtitle_provenance": {},
            }
            state = {
                "version": 3,
                "items": {
                    main.normalize_fs_path(str(source)): source_item,
                    main.normalize_fs_path(str(destination)): destination_item,
                },
                "retained_inventory": {},
                "pending_library_repairs": {},
            }
            settings = AppSettings(scan_paths=[{"path": str(root)}], min_video_size_mb=0)
            old_state = copy.deepcopy(main.automation_retry_state)
            old_settings = main.settings_manager
            old_ignored = main.ignored_manager
            try:
                main.automation_retry_state.clear()
                main.automation_retry_state.update(copy.deepcopy(state))
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.ignored_manager = mock.Mock()
                main.ignored_manager.get_all_paths.return_value = []
                with mock.patch.object(main, "save_automation_retry_state_locked"):
                    moved = main.reconcile_retry_history_after_scan(
                        previous_library=[],
                        previous_retry=state,
                        scan_result={"completed_scan_paths": [str(root)], "incomplete_scan_paths": [], "error_count": 0},
                        scanned_files=[{"path": str(destination), "size": 5, "subtitles": [{"path": str(destination_subtitle), "language": "en"}]}],
                        settings=settings,
                        scan_settings_signature=main._inventory_settings_signature(settings),
                    )
                self.assertEqual(1, moved)
                moved_item = main.automation_retry_state["items"][main.normalize_fs_path(str(destination))]
                self.assertEqual(1, moved_item["attempt_count"])
                self.assertEqual(1, moved_item["languages"]["en"]["attempt_count"])
                archived = moved_item["subtitle_provenance"][main.normalize_fs_path(str(destination_subtitle))]["source_retry_snapshot"]
                self.assertEqual(7, archived["attempt_count"])
                self.assertEqual(9, archived["languages"]["en"]["attempt_count"])
                self.assertEqual("source", archived["languages"]["en"]["opaque"])
                self.assertEqual(source_item, moved_item["source_retry_snapshot"][source_id])
                self.assertEqual(source_item["search_overrides"], moved_item["search_overrides"])
                normalized = main.normalize_retry_item_entry(moved_item, str(destination))
                self.assertEqual(archived, normalized["subtitle_provenance"][main.normalize_fs_path(str(destination_subtitle))]["source_retry_snapshot"])
            finally:
                main.settings_manager = old_settings
                main.ignored_manager = old_ignored
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_scan_reconcile_multi_source_corrections_across_subtitle_paths_stays_unresolved(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-multi-source-") as temp_dir:
            root = Path(temp_dir)
            destination = root / "new" / "Release.mkv"
            destination_en = root / "new" / "Release.en.srt"
            destination_sl = root / "new" / "Release.sl.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_en.write_text("english", encoding="utf-8")
            destination_sl.write_text("slovenian", encoding="utf-8")

            sources = []
            for language, title, record_id in (
                ("en", "Source en", "a" * 32),
                ("sl", "Source sl", "b" * 32),
            ):
                source = root / f"old-{language}" / "Release.mkv"
                source_subtitle = source.with_name(f"Release.{language}.srt")
                sources.append({
                    "path": str(source),
                    "search_overrides": {
                        "version": 1,
                        "revision": 1,
                        "values": {"type": "movie", "title": title, "year": 2020},
                        "updated_at": None,
                    },
                    "languages": {language: {"attempt_count": 1}},
                    "subtitle_provenance": {
                        main.normalize_fs_path(str(source_subtitle)): {
                            "record_id": record_id,
                            "language": language,
                            "media_identity": {"filename": "Release.mkv", "size": 5},
                        }
                    },
                })
            state = {
                "version": 4,
                "items": {main.normalize_fs_path(item["path"]): item for item in sources},
                "retained_inventory": {},
                "pending_library_repairs": {},
            }
            settings = AppSettings(scan_paths=[{"path": str(root)}], min_video_size_mb=0)
            old_state = copy.deepcopy(main.automation_retry_state)
            old_settings = main.settings_manager
            old_library = main.library_manager
            old_ignored = main.ignored_manager
            try:
                main.automation_retry_state.clear()
                main.automation_retry_state.update(copy.deepcopy(state))
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.library_manager = mock.Mock()
                main.library_manager.get_all.return_value = [{"path": str(destination), "size": 5, "type": "movie"}]
                main.ignored_manager = mock.Mock()
                main.ignored_manager.is_ignored.return_value = False
                main.ignored_manager.get_all_paths.return_value = []
                with mock.patch.object(main, "save_automation_retry_state_locked"):
                    moved = main.reconcile_retry_history_after_scan(
                        previous_library=[],
                        previous_retry=state,
                        scan_result={"completed_scan_paths": [str(root)], "incomplete_scan_paths": [], "error_count": 0},
                        scanned_files=[{
                            "path": str(destination),
                            "size": 5,
                            "subtitles": [
                                {"path": str(destination_en), "language": "en"},
                                {"path": str(destination_sl), "language": "sl"},
                            ],
                        }],
                        settings=settings,
                        scan_settings_signature=main._inventory_settings_signature(settings),
                    )
                self.assertEqual(2, moved)
                moved_item = main.automation_retry_state["items"][main.normalize_fs_path(str(destination))]
                self.assertNotIn("search_overrides", moved_item)
                self.assertTrue(moved_item["search_override_needs_review"])
                self.assertEqual(2, len(moved_item["search_override_conflicts"]))
                self.assertEqual(
                    {"Source en", "Source sl"},
                    {item["values"]["title"] for item in moved_item["search_override_conflicts"]},
                )
                rows = main.collect_downloaded_subtitle_inventory_rows()
                destination_rows = [
                    row for row in rows
                    if main.normalize_fs_path(row["media_path"]) == main.normalize_fs_path(str(destination))
                ]
                self.assertEqual(2, len(destination_rows))
                self.assertTrue(all(row["status"] == "needs_review" for row in destination_rows))
                self.assertTrue(all(row["status_reason"] == "destination_conflict" for row in destination_rows))
            finally:
                main.settings_manager = old_settings
                main.library_manager = old_library
                main.ignored_manager = old_ignored
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_scan_reconcile_existing_destination_active_or_reset_wins(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-destination-authority-") as temp_dir:
            root = Path(temp_dir)
            destination = root / "new" / "Release.mkv"
            destination_subtitle = root / "new" / "Release.en.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_subtitle.write_text("subtitle", encoding="utf-8")
            source = root / "old" / "Release.mkv"
            source_subtitle = root / "old" / "Release.en.srt"
            source_id = "a" * 32
            settings = AppSettings(scan_paths=[{"path": str(root)}], min_video_size_mb=0)
            old_state = copy.deepcopy(main.automation_retry_state)
            old_settings = main.settings_manager
            old_ignored = main.ignored_manager
            try:
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.ignored_manager = mock.Mock()
                main.ignored_manager.get_all_paths.return_value = []
                for destination_override in (
                    {
                        "version": 1,
                        "revision": 4,
                        "values": {"type": "movie", "title": "Destination", "year": 2020},
                        "updated_at": None,
                    },
                    {
                        "version": 1,
                        "revision": 5,
                        "values": None,
                        "updated_at": "2026-09-22T12:00:00+00:00",
                    },
                ):
                    source_item = {
                        "path": str(source),
                        "search_overrides": {
                            "version": 1,
                            "revision": 1,
                            "values": {"type": "movie", "title": "Source", "year": 2020},
                            "updated_at": None,
                        },
                        "languages": {"en": {"attempt_count": 1}},
                        "subtitle_provenance": {
                            main.normalize_fs_path(str(source_subtitle)): {
                                "record_id": source_id,
                                "language": "en",
                                "media_identity": {"filename": "Release.mkv", "size": 5},
                            }
                        },
                    }
                    destination_item = {
                        "path": str(destination),
                        "search_overrides": copy.deepcopy(destination_override),
                        "subtitle_provenance": {},
                    }
                    state = {
                        "version": 4,
                        "items": {
                            main.normalize_fs_path(str(source)): source_item,
                            main.normalize_fs_path(str(destination)): destination_item,
                        },
                        "retained_inventory": {},
                        "pending_library_repairs": {},
                    }
                    main.automation_retry_state.clear()
                    main.automation_retry_state.update(copy.deepcopy(state))
                    with mock.patch.object(main, "save_automation_retry_state_locked"):
                        moved = main.reconcile_retry_history_after_scan(
                            previous_library=[],
                            previous_retry=state,
                            scan_result={"completed_scan_paths": [str(root)], "incomplete_scan_paths": [], "error_count": 0},
                            scanned_files=[{
                                "path": str(destination),
                                "size": 5,
                                "subtitles": [{"path": str(destination_subtitle), "language": "en"}],
                            }],
                            settings=settings,
                            scan_settings_signature=main._inventory_settings_signature(settings),
                        )
                    self.assertEqual(1, moved)
                    moved_item = main.automation_retry_state["items"][main.normalize_fs_path(str(destination))]
                    self.assertEqual(destination_override, moved_item["search_overrides"])
            finally:
                main.settings_manager = old_settings
                main.ignored_manager = old_ignored
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_preview_destination_collision_is_manual(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-preview-collision-") as temp_dir:
            root = Path(temp_dir)
            destination = root / "new" / "Release.mkv"
            destination_subtitle = root / "new" / "Release.en.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_subtitle.write_text("subtitle", encoding="utf-8")
            source_id = "a" * 32
            destination_id = "b" * 32
            source = root / "old" / "Release.mkv"
            source_subtitle = root / "old" / "Release.en.srt"
            rows = [
                {"record_id": source_id, "media_path": str(source), "subtitle_path": str(source_subtitle), "original_media_path": str(source), "original_subtitle_path": str(source_subtitle), "media_display_name": "Release", "language": "en", "status": "missing", "status_reason": "both_missing", "media_exists": False, "subtitle_exists": False, "bad_sync": False, "_media_identity": {"filename": "Release.mkv", "size": 5}},
                {"record_id": destination_id, "media_path": str(destination), "subtitle_path": str(destination_subtitle), "original_media_path": str(destination), "original_subtitle_path": str(destination_subtitle), "media_display_name": "Release", "language": "en", "status": "available", "status_reason": "present", "media_exists": True, "subtitle_exists": True, "bad_sync": False, "_media_identity": {"filename": "Release.mkv", "size": 5}},
            ]
            settings = AppSettings(scan_paths=[{"path": str(root)}], min_video_size_mb=0)
            evidence = {"roots": [{"path": main.normalize_fs_path(str(root)), "state": "complete", "reason": None}], "scope_complete": True, "media_files": [{"path": str(destination), "size": 5}], "subtitle_files": [{"media_path": str(destination), "path": str(destination_subtitle), "language": "en"}], "settings_signature": "sig"}
            old_settings = main.settings_manager
            old_library = main.library_manager
            old_state = copy.deepcopy(main.automation_retry_state)
            try:
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.library_manager = LibraryManager(str(root / "library.json"))
                main.automation_retry_state.clear()
                main.automation_retry_state.update({"version": 3, "items": {}, "retained_inventory": {}, "pending_library_repairs": {}})
                with mock.patch.object(main, "collect_downloaded_subtitle_inventory_rows", return_value=rows), mock.patch.object(main, "_inventory_repair_discover", return_value=evidence), mock.patch.object(main, "_inventory_preview_fingerprint", return_value="fingerprint"):
                    preview = main._inventory_build_preview([source_id])
                item = preview["items"][0]
                self.assertEqual("manual", item["resolution"])
                self.assertIsNone(item["recommended_candidate_id"])
                self.assertEqual("destination_conflict", item["candidates"][0]["reason"])
                self.assertEqual("manual", item["candidates"][0]["confidence"])
            finally:
                main.settings_manager = old_settings
                main.library_manager = old_library
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_apply_merge_and_projection_retry_is_idempotent(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-apply-retry-") as temp_dir:
            root = Path(temp_dir)
            destination = root / "new" / "Release.mkv"
            destination_subtitle = root / "new" / "Release.en.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_subtitle.write_text("subtitle", encoding="utf-8")
            source = root / "old" / "Release.mkv"
            source_subtitle = root / "old" / "Release.en.srt"
            source_id = "a" * 32
            source_item = {
                "path": str(source),
                "attempt_count": 7,
                "languages": {"en": {"attempt_count": 9, "retired_at": "2026-02-01T00:00:00+00:00"}},
                "subtitle_provenance": {main.normalize_fs_path(str(source_subtitle)): {"record_id": source_id, "language": "en", "media_identity": {"filename": "Release.mkv", "size": 5}}},
            }
            destination_item = {"path": str(destination), "attempt_count": 1, "languages": {"en": {"attempt_count": 1}}, "subtitle_provenance": {}}
            rows = [{"record_id": source_id, "media_path": str(source), "subtitle_path": str(source_subtitle), "status": "missing", "status_reason": "both_missing"}]
            evidence = {"roots": [], "scope_complete": True, "media_files": [], "subtitle_files": [], "settings_signature": "sig"}
            candidate_id = "candidate"
            preview_id = "preview"
            preview = {
                "preview_id": preview_id,
                "expires_ts": time.time() + 600,
                "fingerprint": "fingerprint",
                "items": [{"record_id": source_id, "media_path": str(source), "subtitle_path": str(source_subtitle), "candidates": [{"candidate_id": candidate_id, "media_path": str(destination), "subtitle_path": str(destination_subtitle), "selectable": True}]}],
            }
            state = {"version": 3, "items": {main.normalize_fs_path(str(source)): source_item, main.normalize_fs_path(str(destination)): destination_item}, "retained_inventory": {}, "pending_library_repairs": {}}
            settings = AppSettings(scan_paths=[{"path": str(root)}], min_video_size_mb=0)
            library = LibraryManager(str(root / "library.json"))
            library.update_file({"path": str(destination), "subtitles": [{"path": str(destination_subtitle)}]})
            old_state = copy.deepcopy(main.automation_retry_state)
            old_settings = main.settings_manager
            old_library = main.library_manager
            old_previews = copy.deepcopy(main.inventory_previews)
            request = main.InventoryRepairApplyRequest(preview_id=preview_id, selections=[{"record_id": source_id, "candidate_id": candidate_id}])
            try:
                main.automation_retry_state.clear()
                main.automation_retry_state.update(copy.deepcopy(state))
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.library_manager = library
                main.inventory_previews.clear()
                main.inventory_previews[preview_id] = preview
                with mock.patch.object(main, "save_automation_retry_state_locked"), mock.patch.object(main, "collect_downloaded_subtitle_inventory_rows", return_value=rows), mock.patch.object(main, "_inventory_repair_discover", return_value=evidence), mock.patch.object(main, "_inventory_preview_fingerprint", return_value="fingerprint"), mock.patch.object(library, "move_file", side_effect=RuntimeError("projection unavailable")):
                    failed = asyncio.run(main.apply_downloaded_subtitle_repairs(request))
                self.assertEqual(503, failed.status_code)
                self.assertEqual("projection_pending", json.loads(failed.body)["code"])
                self.assertTrue(main.automation_retry_state["pending_library_repairs"])
                self.assertIn("projection_pending_response", main.inventory_previews[preview_id])

                with mock.patch.object(main, "save_automation_retry_state_locked"), mock.patch.object(main, "collect_downloaded_subtitle_inventory_rows", return_value=rows), mock.patch.object(main, "_inventory_repair_discover", return_value=evidence), mock.patch.object(main, "_inventory_preview_fingerprint", return_value="fingerprint"):
                    recovered = asyncio.run(main.apply_downloaded_subtitle_repairs(request))
                self.assertEqual(200, recovered.status_code)
                self.assertTrue(json.loads(recovered.body)["success"])
                self.assertEqual({}, main.automation_retry_state["pending_library_repairs"])
                moved_item = main.automation_retry_state["items"][main.normalize_fs_path(str(destination))]
                self.assertEqual(1, moved_item["languages"]["en"]["attempt_count"])
                self.assertEqual(9, moved_item["source_retry_snapshot"][source_id]["languages"]["en"]["attempt_count"])
            finally:
                main.settings_manager = old_settings
                main.library_manager = old_library
                main.inventory_previews.clear()
                main.inventory_previews.update(old_previews)
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)

    def test_apply_discovery_timeout_keeps_event_loop_and_lock_available(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-apply-timeout-") as temp_dir:
            root = Path(temp_dir)
            source = root / "old" / "Release.mkv"
            source_subtitle = root / "old" / "Release.en.srt"
            destination = root / "new" / "Release.mkv"
            destination_subtitle = root / "new" / "Release.en.srt"
            destination.parent.mkdir()
            destination.write_bytes(b"video")
            destination_subtitle.write_text("subtitle", encoding="utf-8")
            record_id = "a" * 32
            preview_id = "timeout-preview"
            preview = {
                "preview_id": preview_id,
                "expires_ts": time.time() + 600,
                "fingerprint": "fingerprint",
                "items": [{
                    "record_id": record_id,
                    "media_path": str(source),
                    "subtitle_path": str(source_subtitle),
                    "candidates": [{"candidate_id": "candidate", "media_path": str(destination), "subtitle_path": str(destination_subtitle), "selectable": True}],
                }],
            }
            request = main.InventoryRepairApplyRequest(preview_id=preview_id, selections=[{"record_id": record_id, "candidate_id": "candidate"}])
            rows = [{"record_id": record_id, "media_path": str(source), "subtitle_path": str(source_subtitle), "status": "missing", "status_reason": "both_missing"}]
            settings = mock.Mock()
            settings.scan_timeout_normal_seconds = 1
            settings.scan_paths = []
            settings.excluded_scan_paths = []
            old_settings = main.settings_manager
            old_previews = copy.deepcopy(main.inventory_previews)
            old_state = copy.deepcopy(main.automation_retry_state)
            try:
                main.settings_manager = mock.Mock()
                main.settings_manager.get.return_value = settings
                main.inventory_previews.clear()
                main.inventory_previews[preview_id] = preview
                before_state = copy.deepcopy(main.automation_retry_state)
                save_mock = mock.Mock()

                def stalled_discovery(_settings):
                    time.sleep(1.25)
                    return {"roots": [], "scope_complete": False, "media_files": [], "subtitle_files": [], "settings_signature": "sig"}

                async def invoke_apply_with_heartbeat():
                    ticks = []

                    async def heartbeat():
                        for _ in range(5):
                            await asyncio.sleep(0.05)
                            ticks.append(True)

                    response, _ = await asyncio.gather(
                        main.apply_downloaded_subtitle_repairs(request),
                        heartbeat(),
                    )
                    return response, len(ticks)

                with mock.patch.object(main, "save_automation_retry_state_locked", save_mock), mock.patch.object(main, "collect_downloaded_subtitle_inventory_rows", return_value=rows), mock.patch.object(main, "_inventory_repair_discover", side_effect=stalled_discovery):
                    response, heartbeat_ticks = asyncio.run(invoke_apply_with_heartbeat())
                self.assertEqual(409, response.status_code)
                self.assertEqual("stale_preview", json.loads(response.body)["code"])
                self.assertGreaterEqual(heartbeat_ticks, 5)
                self.assertEqual(before_state, main.automation_retry_state)
                save_mock.assert_not_called()
                acquired = main.inventory_mutation_lock.acquire(timeout=0.2)
                self.assertTrue(acquired)
                if acquired:
                    main.inventory_mutation_lock.release()
            finally:
                main.settings_manager = old_settings
                main.inventory_previews.clear()
                main.inventory_previews.update(old_previews)
                main.automation_retry_state.clear()
                main.automation_retry_state.update(old_state)


if __name__ == "__main__":
    unittest.main()
