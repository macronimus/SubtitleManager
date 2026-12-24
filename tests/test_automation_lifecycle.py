import unittest
from datetime import datetime, timedelta, timezone

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend.main import (
    automation_retry_lock,
    automation_retry_state,
    build_media_lifecycle_identity,
    ensure_retry_item_for_media_locked,
    maybe_retire_retry_language,
    should_retire_retry_language,
)
from backend.settings import AppSettings
from execution.subtitle_paths import normalize_fs_path


class AutomationLifecycleTests(unittest.TestCase):
    now = datetime(2026, 1, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.settings = AppSettings(
            automation_retire_min_age_days=30,
            automation_retire_min_attempts=8,
        )

    def make_item(self, days_old):
        return {
            "first_seen_at": (self.now - timedelta(days=days_old)).isoformat(),
        }

    def test_retirement_requires_age_and_attempts(self):
        self.assertFalse(
            should_retire_retry_language(
                item=self.make_item(10),
                language_state={"attempt_count": 8},
                settings=self.settings,
                now_ts=self.now.timestamp(),
            )
        )
        self.assertFalse(
            should_retire_retry_language(
                item=self.make_item(30),
                language_state={"attempt_count": 7},
                settings=self.settings,
                now_ts=self.now.timestamp(),
            )
        )
        self.assertTrue(
            should_retire_retry_language(
                item=self.make_item(30),
                language_state={"attempt_count": 8},
                settings=self.settings,
                now_ts=self.now.timestamp(),
            )
        )

    def test_due_retry_can_retire_without_an_extra_attempt(self):
        state = {
            "attempt_count": 8,
            "last_result": "no_result",
            "next_eligible_at": 0.0,
        }

        changed = maybe_retire_retry_language(
            item=self.make_item(30),
            language_state=state,
            settings=self.settings,
            now_ts=self.now.timestamp(),
        )

        self.assertTrue(changed)
        self.assertIsNotNone(state["retired_at"])
        self.assertEqual("min_age_and_attempts", state["retire_reason"])

    def test_release_identity_ignores_path_and_mtime(self):
        first = {
            "path": "/media/downloads/Show.Name.S01E01-GRP.mkv",
            "type": "episode",
            "series": "Show Name",
            "season": 1,
            "episode": 1,
            "size": 123456,
            "modified_time": 100,
        }
        moved = dict(first)
        moved["path"] = "/media/tv/Show Name/Show.Name.S01E01-GRP.mkv"
        moved["modified_time"] = 999
        different_release = dict(first)
        different_release["path"] = "/media/tv/Show Name/Show.Name.S01E01-OTHER.mkv"

        self.assertEqual(
            build_media_lifecycle_identity(first),
            build_media_lifecycle_identity(moved),
        )
        self.assertNotEqual(
            build_media_lifecycle_identity(first),
            build_media_lifecycle_identity(different_release),
        )

    def test_identity_change_does_not_implicitly_migrate_retry_history(self):
        original_state = dict(automation_retry_state)
        try:
            automation_retry_state.clear()
            automation_retry_state.update({"version": 2, "items": {}, "updated_at": None})
            media = {
                "path": "/media/downloads/Show.Name.S01E01-GRP.mkv",
                "type": "episode",
                "series": "Show Name",
                "season": 1,
                "episode": 1,
                "size": 123456,
            }
            moved = dict(media)
            moved["path"] = "/media/tv/Show Name/Show.Name.S01E01-GRP.mkv"

            with automation_retry_lock:
                first = ensure_retry_item_for_media_locked(media, persist=False)
                first_seen = first["first_seen_at"]
                migrated = ensure_retry_item_for_media_locked(moved, persist=False)

            self.assertEqual(first_seen, first["first_seen_at"])
            self.assertEqual(moved["path"], migrated["path"])
            self.assertIn(normalize_fs_path(media["path"]), automation_retry_state["items"])
            self.assertIn(normalize_fs_path(moved["path"]), automation_retry_state["items"])
        finally:
            automation_retry_state.clear()
            automation_retry_state.update(original_state)


if __name__ == "__main__":
    unittest.main()
