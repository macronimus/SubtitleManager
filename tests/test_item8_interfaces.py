"""Pure interface checks for item 8's shared subtitle and settings seams."""

import unittest
import subprocess
import sys
from pathlib import Path

from fastapi import HTTPException

from backend.settings import (
    AppSettings,
    SettingsUpdate,
    normalize_settings_update,
    normalize_media_root,
    validate_path_for_mode,
)
from backend.ignored import IgnoredManager
from backend.subtitle_files import SubtitleFileOperations
from execution.subtitle_language import normalize_path as normalize_language_path
from execution.subtitle_paths import (
    build_subdir_copy_target_path,
    normalize_download_path,
    normalize_fs_path,
)


class SubtitleInterfaceTests(unittest.TestCase):
    def test_shared_normalizer_preserves_platform_normpath_contract(self):
        self.assertEqual(normalize_fs_path("media/../movie.mkv"), normalize_fs_path("movie.mkv"))
        self.assertIs(normalize_language_path, normalize_fs_path)
        self.assertIs(IgnoredManager.normalize_path, normalize_fs_path)
        self.assertEqual("", normalize_download_path("  "))
        self.assertEqual(
            normalize_fs_path("/media/movie.mkv"),
            normalize_download_path(" /media/movie.mkv "),
        )

    def test_subdirectory_naming_is_shared_by_backend_operation(self):
        expected = build_subdir_copy_target_path(
            "media/movie.mkv", "media/subtitles/movie.en.srt", "en"
        )
        self.assertEqual("media/movie.en.movie.en.srt", expected)
        self.assertEqual(expected, SubtitleFileOperations.build_subdir_copy_target_path(
            "media/movie.mkv", "media/subtitles/movie.en.srt", "en"
        ))
        self.assertEqual(
            "media/movie.en.movie.en",
            build_subdir_copy_target_path("media/movie.mkv", "media/subtitles/movie.en", "en"),
        )
        self.assertIsNone(build_subdir_copy_target_path("media/movie.mkv", "", "en"))

    def test_scan_worker_help_runs_as_standalone_script(self):
        repository_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "execution/scan_media.py", "--help"],
            cwd=repository_root,
            capture_output=True,
            text=True,
            check=False,
        )
        output = f"{result.stdout}\n{result.stderr}".lower()
        self.assertEqual(0, result.returncode, msg=output)
        self.assertIn("usage: scan_media.py", output)
        self.assertIn("json payload", output)


class SettingsInterfaceTests(unittest.TestCase):
    def test_normalize_settings_update_owns_paths_schedules_and_cross_field_rules(self):
        current = AppSettings(
            media_root="/media",
            detect_subdir_external_subtitles=True,
            automation_scan_enabled=False,
        )
        update = SettingsUpdate(
            path_mode="windows",
            scan_paths=[
                {"path": "/media/movies/../movies", "enabled": True},
                {"path": "/media/movies", "enabled": True},
                {"path": "/media/movies", "enabled": False},
            ],
            automation_scan_enabled=True,
            automation_scan_schedule=" every:2h; 08:30 ",
            detect_subdir_external_subtitles=False,
            copy_subdir_subtitles_next_to_media=True,
        )

        normalized = normalize_settings_update(update, current, effective_mode="container")

        self.assertEqual("container", normalized["path_mode"])
        self.assertEqual(
            [
                {"path": "/media/movies", "enabled": True},
                {"path": "/media/movies", "enabled": False},
            ],
            normalized["scan_paths"],
        )
        self.assertEqual("every:2h, 08:30", normalized["automation_scan_schedule"])
        self.assertFalse(normalized["copy_subdir_subtitles_next_to_media"])

    def test_normalize_settings_update_rejects_enabled_empty_schedule(self):
        current = AppSettings()
        update = SettingsUpdate(automation_scan_enabled=True, automation_scan_schedule=" ; ")

        with self.assertRaisesRegex(HTTPException, "at least one schedule token") as raised:
            normalize_settings_update(update, current, effective_mode="container")
        self.assertEqual(422, raised.exception.status_code)

    def test_path_validation_keeps_container_and_windows_contracts(self):
        self.assertEqual("/media/movies", normalize_media_root(" media/./movies "))
        self.assertEqual(
            "/media/movies",
            validate_path_for_mode("/media/movies/../movies", "container", "/media", "Scan"),
        )
        self.assertEqual(
            "C:\\Media\\Movies",
            validate_path_for_mode("C:\\Media\\Movies", "windows", "/media", "Scan"),
        )

    def test_backend_reexports_settings_path_helpers(self):
        from backend import main
        from backend.settings import (
            normalize_input_path,
            normalize_scan_path_entries,
            sanitize_copy_path_mappings,
            sanitize_scan_path_entries,
            validate_path_for_mode,
        )

        for name, helper in (
            ("normalize_input_path", normalize_input_path),
            ("normalize_scan_path_entries", normalize_scan_path_entries),
            ("sanitize_copy_path_mappings", sanitize_copy_path_mappings),
            ("sanitize_scan_path_entries", sanitize_scan_path_entries),
            ("validate_path_for_mode", validate_path_for_mode),
        ):
            self.assertIs(getattr(main, name), helper)


if __name__ == "__main__":
    unittest.main()
