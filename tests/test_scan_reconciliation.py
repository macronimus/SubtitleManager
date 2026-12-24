import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from backend.library import LibraryManager
from backend.settings import AppSettings
from execution import scan_media


class ScanScopeMetadataTests(unittest.TestCase):
    def test_pruned_folders_are_not_counted_as_excluded_videos(self):
        with tempfile.TemporaryDirectory(dir="cache") as temp_dir:
            root = Path(temp_dir).resolve()
            hidden = root / "hidden"
            hidden.mkdir()
            ignored = root / "ignored.mkv"
            excluded = root / "excluded.mkv"
            for path in [hidden / "one.mkv", hidden / "two.mkv", ignored, excluded, root / "readme.txt"]:
                path.touch()
            scopes = []
            scan_media.collect_files_by_path(
                [str(root), str(hidden), str(ignored), str(excluded)], None, None, 100,
                {scan_media.normalize_path(ignored)},
                {scan_media.normalize_path(hidden), scan_media.normalize_path(excluded)},
                scopes,
            )
            self.assertEqual([1, 1, 0, 0], [row["excluded_folder_count"] for row in scopes])
            self.assertEqual([1, 0, 0, 1], [row["excluded_file_count"] for row in scopes])
            self.assertEqual([1, 0, 1, 0], [row["ignored_file_count"] for row in scopes])
            self.assertEqual([0] * 4, [row["below_min_size_count"] for row in scopes])

    def test_missing_and_empty_roots_are_distinguished(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-scope-") as temp_dir:
            empty_root = Path(temp_dir) / "empty"
            empty_root.mkdir()
            missing_root = Path(temp_dir) / "missing"
            scopes = []

            discovered = scan_media.collect_files_by_path(
                [str(missing_root), str(empty_root)],
                progress_path=None,
                job_id=None,
                min_size_bytes=None,
                ignored_normalized=set(),
                excluded_normalized=set(),
                scope_statuses=scopes,
            )

            self.assertEqual([(str(empty_root), [])], discovered)
            self.assertEqual("unavailable", scopes[0]["status"])
            self.assertEqual("completed", scopes[1]["status"])
            self.assertEqual(0, scopes[1]["candidate_count"])

    def test_discovery_errors_are_aggregated_into_scan_diagnostics(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-discovery-error-") as temp_dir:
            root = Path(temp_dir) / "media"
            root.mkdir()

            def walk_with_error(path, onerror=None):
                if onerror:
                    onerror(PermissionError("permission denied"))
                return iter(())

            with mock.patch.object(scan_media.os, "walk", side_effect=walk_with_error):
                result_files, errors, cancelled, stats = scan_media.scan_paths(
                    paths=[str(root)],
                    batch_size=10,
                    progress_path=None,
                    job_id=None,
                    cancel_path=None,
                    min_size_bytes=None,
                    ignored_paths=[],
                    excluded_paths=[],
                    embedded_subtitle_detection_enabled=False,
                    embedded_subtitle_parser_mode="AUTO",
                    detect_subdir_external_subtitles=False,
                    copy_subdir_subtitles_next_to_media=False,
                    desired_languages=[],
                    ffprobe_path=None,
                    scan_metadata_cache_enabled=False,
                    scan_cache_ttl_days=180,
                    force_refresh_metadata=False,
                    capture_all_scan_errors=True,
                )

            self.assertEqual([], result_files)
            self.assertFalse(cancelled)
            self.assertEqual(1, stats["error_total"])
            self.assertEqual(1, len(errors))
            self.assertIn("directory traversal failed", errors[0])
            self.assertEqual([], stats["completed_scan_paths"])
            self.assertEqual([str(root)], stats["incomplete_scan_paths"])

    def test_overlapping_roots_share_file_failures(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-overlap-") as temp_dir:
            parent = Path(temp_dir) / "media"
            child = parent / "child"
            child.mkdir(parents=True)
            (child / "broken.mkv").write_bytes(b"test")

            with mock.patch.object(scan_media, "scan_video", side_effect=RuntimeError("broken file")):
                result_files, errors, cancelled, stats = scan_media.scan_paths(
                    paths=[str(parent), str(child)],
                    batch_size=10,
                    progress_path=None,
                    job_id=None,
                    cancel_path=None,
                    min_size_bytes=None,
                    ignored_paths=[],
                    excluded_paths=[],
                    embedded_subtitle_detection_enabled=False,
                    embedded_subtitle_parser_mode="AUTO",
                    detect_subdir_external_subtitles=False,
                    copy_subdir_subtitles_next_to_media=False,
                    desired_languages=[],
                    ffprobe_path=None,
                    scan_metadata_cache_enabled=False,
                    scan_cache_ttl_days=180,
                    force_refresh_metadata=False,
                    capture_all_scan_errors=True,
                )

            self.assertEqual([], result_files)
            self.assertEqual(1, len(errors))
            self.assertEqual(1, stats["error_total"])
            self.assertEqual([1, 1], [scope["error_count"] for scope in stats["scan_scopes"]])
            self.assertFalse(cancelled)
            self.assertEqual([], stats["completed_scan_paths"])
            self.assertEqual([str(parent), str(child)], stats["incomplete_scan_paths"])
            self.assertEqual(["partial", "partial"], [scope["status"] for scope in stats["scan_scopes"]])

    def test_cancelled_scan_does_not_report_unprocessed_scope_as_complete(self):
        with tempfile.TemporaryDirectory(dir=str(Path("cache").resolve()), prefix="test-scan-cancel-") as temp_dir:
            root = Path(temp_dir) / "media"
            root.mkdir()
            (root / "pending.mkv").write_bytes(b"test")
            cancel_path = Path(temp_dir) / "cancel.flag"
            cancel_path.write_text("cancel", encoding="utf-8")

            result_files, errors, cancelled, stats = scan_media.scan_paths(
                paths=[str(root)],
                batch_size=10,
                progress_path=None,
                job_id=None,
                cancel_path=str(cancel_path),
                min_size_bytes=None,
                ignored_paths=[],
                excluded_paths=[],
                embedded_subtitle_detection_enabled=False,
                embedded_subtitle_parser_mode="AUTO",
                detect_subdir_external_subtitles=False,
                copy_subdir_subtitles_next_to_media=False,
                desired_languages=[],
                ffprobe_path=None,
                scan_metadata_cache_enabled=False,
                scan_cache_ttl_days=180,
                force_refresh_metadata=False,
                capture_all_scan_errors=True,
            )

            self.assertEqual([], result_files)
            self.assertEqual([], errors)
            self.assertTrue(cancelled)
            self.assertEqual([], stats["completed_scan_paths"])


class ScanReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.runtime_dir = tempfile.TemporaryDirectory(
            dir=str(Path("cache").resolve()),
            prefix="test-scan-reconciliation-",
        )
        self.path_mode = "windows" if os.name == "nt" else "container"
        self.path_mode_patch = mock.patch.object(
            main,
            "get_effective_path_mode",
            return_value=self.path_mode,
        )
        self.path_mode_patch.start()
        self.library = LibraryManager(str(Path(self.runtime_dir.name) / "library.json"))
        self.original_library = main.library_manager
        self.original_settings = main.settings_manager
        self.original_ignored = main.ignored_manager
        self.original_scan_status = dict(main.scan_status)

        main.library_manager = self.library
        main.settings_manager = mock.Mock()
        main.settings_manager.get.return_value = AppSettings(
            path_mode=self.path_mode,
            media_root=str(Path(self.runtime_dir.name).resolve()),
            min_video_size_mb=0,
        )
        main.ignored_manager = mock.Mock()
        main.ignored_manager.get_all_paths.return_value = []
        main.ignored_manager.is_ignored.return_value = False

    def tearDown(self):
        main.library_manager = self.original_library
        main.settings_manager = self.original_settings
        main.ignored_manager = self.original_ignored
        main.scan_status.clear()
        main.scan_status.update(self.original_scan_status)
        self.path_mode_patch.stop()
        self.runtime_dir.cleanup()

    @staticmethod
    def media(path):
        return {"path": path, "name": Path(path).name, "type": "video"}

    def path(self, *parts):
        return str(Path(self.runtime_dir.name, *parts))

    def run_full_scope(self, root, result, *, remove_missing=False, paths=None, prune_paths=None):
        with mock.patch.object(main, "run_scan_script", return_value=result):
            scan_result = main.execute_scan_job(
                paths=paths or [root],
                batch_size=10,
                remove_missing=remove_missing,
                prune_paths=None if remove_missing else (prune_paths or [root]),
            )
        self.assertTrue(scan_result.get("success"), scan_result)
        return scan_result

    def test_cancelled_scan_keeps_old_records_and_refreshes_returned_records(self):
        root = self.path("movies")
        old_path = self.path("movies", "old.mkv")
        refreshed_path = self.path("movies", "refreshed.mkv")
        self.library.update_batch([self.media(old_path)])
        result = {
            "success": True,
            "cancelled": True,
            "files": [self.media(refreshed_path)],
            "count": 1,
            "completed_scan_paths": [root],
            "incomplete_scan_paths": [],
        }

        self.run_full_scope(root, result)

        paths = {item["path"] for item in self.library.get_all()}
        self.assertEqual({old_path, refreshed_path}, paths)

    def test_unavailable_root_preserves_records_inside_and_outside_scope(self):
        root = self.path("unavailable")
        inside_path = self.path("unavailable", "existing.mkv")
        outside_path = self.path("other", "existing.mkv")
        self.library.update_batch([self.media(inside_path), self.media(outside_path)])
        result = {
            "success": True,
            "files": [],
            "count": 0,
            "completed_scan_paths": [],
            "incomplete_scan_paths": [root],
            "scan_scopes": [{"path": root, "status": "unavailable"}],
        }

        self.run_full_scope(root, result)

        self.assertEqual({inside_path, outside_path}, {item["path"] for item in self.library.get_all()})

    def test_successful_empty_root_prunes_missing_records(self):
        root = self.path("empty")
        inside_path = self.path("empty", "removed.mkv")
        outside_path = self.path("other", "removed.mkv")
        self.library.update_batch([self.media(inside_path), self.media(outside_path)])
        result = {
            "success": True,
            "files": [],
            "count": 0,
            "completed_scan_paths": [root],
            "incomplete_scan_paths": [],
        }

        self.run_full_scope(root, result)

        self.assertEqual([], self.library.get_all())

    def test_per_file_error_preserves_failed_record_and_partial_refresh(self):
        root = self.path("partial")
        failed_path = self.path("partial", "failed.mkv")
        refreshed_path = self.path("partial", "refreshed.mkv")
        outside_path = self.path("other", "existing.mkv")
        self.library.update_batch([self.media(failed_path), self.media(outside_path)])
        result = {
            "success": True,
            "files": [self.media(refreshed_path)],
            "count": 1,
            "error_count": 1,
            "completed_scan_paths": [],
            "incomplete_scan_paths": [root],
            "scan_scopes": [{"path": root, "status": "partial", "error_count": 1}],
        }

        self.run_full_scope(root, result)

        paths = {item["path"] for item in self.library.get_all()}
        self.assertEqual({failed_path, refreshed_path, outside_path}, paths)

    def test_successful_full_scan_prunes_stale_records(self):
        root = self.path("full")
        stale_path = self.path("full", "stale.mkv")
        outside_path = self.path("other", "stale.mkv")
        returned_path = self.path("full", "present.mkv")
        self.library.update_batch([self.media(stale_path), self.media(outside_path)])
        result = {
            "success": True,
            "files": [self.media(returned_path)],
            "count": 1,
            "completed_scan_paths": [root],
            "incomplete_scan_paths": [],
        }

        self.run_full_scope(root, result)

        self.assertEqual({returned_path}, {item["path"] for item in self.library.get_all()})

    def test_successful_targeted_scan_removes_missing_requested_file(self):
        path = self.path("targeted", "missing.mkv")
        self.library.update_batch([self.media(path)])
        result = {
            "success": True,
            "files": [],
            "count": 0,
            "completed_scan_paths": [path],
            "incomplete_scan_paths": [],
        }

        self.run_full_scope(path, result, remove_missing=True, paths=[path])

        self.assertEqual([], self.library.get_all())

    def test_incomplete_nested_scope_wins_over_completed_ancestor(self):
        root = self.path("overlap")
        child = self.path("overlap", "child")
        failed_path = self.path("overlap", "child", "failed.mkv")
        self.library.update_batch([self.media(failed_path)])
        result = {
            "success": True,
            "files": [],
            "count": 0,
            "completed_scan_paths": [root],
            "incomplete_scan_paths": [child],
        }

        self.run_full_scope(root, result)

        self.assertEqual({failed_path}, {item["path"] for item in self.library.get_all()})

    def test_scanner_metadata_preserves_failed_nested_root_during_reconciliation(self):
        parent = Path(self.runtime_dir.name) / "producer-media"
        child = parent / "child"
        child.mkdir(parents=True)
        failed_path = child / "failed.mkv"
        failed_path.write_bytes(b"test")

        with mock.patch.object(scan_media, "scan_video", side_effect=RuntimeError("broken file")):
            result_files, errors, cancelled, stats = scan_media.scan_paths(
                paths=[str(parent), str(child)],
                batch_size=10,
                progress_path=None,
                job_id=None,
                cancel_path=None,
                min_size_bytes=None,
                ignored_paths=[],
                excluded_paths=[],
                embedded_subtitle_detection_enabled=False,
                embedded_subtitle_parser_mode="AUTO",
                detect_subdir_external_subtitles=False,
                copy_subdir_subtitles_next_to_media=False,
                desired_languages=[],
                ffprobe_path=None,
                scan_metadata_cache_enabled=False,
                scan_cache_ttl_days=180,
                force_refresh_metadata=False,
                capture_all_scan_errors=True,
            )

        failed_path_text = str(failed_path)
        self.library.update_batch([self.media(failed_path_text)])
        result = {
            "success": True,
            "files": result_files,
            "count": len(result_files),
            "error_count": len(errors),
            "cancelled": cancelled,
            "completed_scan_paths": stats["completed_scan_paths"],
            "incomplete_scan_paths": stats["incomplete_scan_paths"],
        }

        self.run_full_scope(
            str(parent),
            result,
            paths=[str(parent), str(child)],
            prune_paths=[str(parent), str(child)],
        )

        self.assertEqual({failed_path_text}, {item["path"] for item in self.library.get_all()})

    def test_media_page_tracks_external_edits_and_unavailable_share_after_scans(self):
        main.settings_manager.revision.return_value = 1
        main.ignored_manager.revision.return_value = 1
        main.settings_manager.get.return_value.languages = ["sl"]
        folder = Path(self.path("share"))
        folder.mkdir()
        video = folder / "Example.2020.mkv"
        video.write_bytes(b"fixture")

        def scan_page():
            files, errors, cancelled, stats = scan_media.scan_paths(
                paths=[str(folder)], batch_size=10, progress_path=None, job_id=None, cancel_path=None,
                min_size_bytes=0, ignored_paths=[], excluded_paths=[], embedded_subtitle_detection_enabled=False,
                embedded_subtitle_parser_mode="AUTO", detect_subdir_external_subtitles=False,
                copy_subdir_subtitles_next_to_media=False, desired_languages=["sl"], ffprobe_path=None,
                scan_metadata_cache_enabled=True, scan_cache_ttl_days=180, force_refresh_metadata=False,
                capture_all_scan_errors=True,
            )
            self.run_full_scope(str(folder), dict(stats, success=True, files=files, count=len(files),
                                                  error_count=len(errors), cancelled=cancelled))
            return main.get_media_page(main.MediaPageRequest(selected_paths=[str(video)]))

        with mock.patch.dict(os.environ, {"CONFIG_DIR": self.runtime_dir.name}), \
                mock.patch.object(main, "_media_index", None), mock.patch.object(main, "_media_index_revisions", None):
            self.assertEqual(1, scan_page()["status_counts"]["missing"])
            subtitle = video.with_suffix(".sl.srt")
            subtitle.touch()
            self.assertEqual(1, scan_page()["status_counts"]["has"])
            subtitle.unlink()
            self.assertEqual(1, scan_page()["status_counts"]["missing"])
            renamed = video.rename(folder / "Renamed.2021.mkv")
            page = scan_page()
            self.assertEqual([str(renamed)], [item["path"] for item in page["items"]])
            self.assertEqual([], page["selected_paths"])
            offline = folder.rename(folder.with_name("disconnected"))
            self.assertEqual(1, scan_page()["total"])
            offline.rename(folder)
            renamed.unlink()
            self.assertEqual(0, scan_page()["total"])

    def test_missing_completion_metadata_fails_closed(self):
        root = self.path("missing-metadata")
        stale_path = self.path("missing-metadata", "stale.mkv")
        self.library.update_batch([self.media(stale_path)])
        result = {"success": True, "files": [], "count": 0}

        self.run_full_scope(root, result)

        self.assertEqual({stale_path}, {item["path"] for item in self.library.get_all()})


if __name__ == "__main__":
    unittest.main()
