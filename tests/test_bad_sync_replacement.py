"""Exercise the actual worker and provider ranking against offline releases."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.test_download_strategy import offline_providers
from backend import main
from backend.library import LibraryManager
from backend.settings import AppSettings
from execution import download_subtitles as worker, subtitle_backups, subtitle_quality
from execution.subtitle_coverage import bad_sync_targets
from backend.subtitle_files import merge_bad_sync_flags_into_media_entry


class BadSyncTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path("cache").resolve())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, CONFIG_DIR=temp.name, CACHE_DIR=temp.name))
        self.video = self.root / "Fixture.mkv"
        self.video.write_bytes(b"fixture")
        self.target = self.video.with_suffix(".en.custom.srt")
        self.target.write_bytes(b"original")
        self.settings = AppSettings(languages=["en"], providers=["first", "best"],
                                    download_min_score_percent=95,
                                    language_policies={"en": {"min_score_percent": 70}})
        self.library = LibraryManager(str(self.root / "library.json"))
        self.library.update_file(dict(path=str(self.video), subtitle_languages=["en"], subtitles=[
            dict(language="en", source="local", path=str(self.target), bad_sync=True,
                 bad_sync_fingerprint=main.subtitle_file_fingerprint(self.target, "en"))]))
        self.enterContext(patch.multiple(main, library_manager=self.library, automation_retry_state={"items": {}}))

    def config(self, **overrides):
        config = main.build_download_config([str(self.video)], ["en"], self.settings, mode="auto",
            existing_provenance_by_target_path={str(self.target): {"score_raw": 100}})
        return dict(config, **overrides)

    def download(self, score, config):
        with offline_providers() as searches, \
                patch.object(subtitle_quality, "default_compute_score", return_value=score), \
                patch.object(subtitle_quality, "get_scores", return_value={"hash": 100}), \
                patch.object(worker, "get_scores", return_value={"hash": 100}), \
                patch.object(worker, "compute_score", return_value=score):
            result = worker.download_batch(config)
            self.searches = searches
            return result["results"][0]

    def test_exact_target_score_floor_and_backup_for_both_strategies(self):
        for strategy in ("balanced", "fast_first"):
            for score in (69, 70, 92):
                with self.subTest(strategy=strategy, score=score):
                    self.target.write_bytes(b"original")
                    row = self.download(score, self.config(provider_strategy=strategy))
                    self.assertFalse(self.video.with_suffix(".en.srt").exists())
                    if score < 70:
                        self.assertEqual("no_result", row["status"])
                        self.assertEqual(b"original", self.target.read_bytes())
                    else:
                        self.assertTrue(row["success"], row)
                        self.assertIn(b"Hello", self.target.read_bytes())
                        self.assertTrue(row["details"][0]["replaced_bad_sync"])
                        self.assertEqual(1 if strategy == "fast_first" else 2, len(self.searches))
        self.assertEqual(4, len(subtitle_backups.listing()))

    def test_rejected_fingerprint_across_providers_and_unknown_previous_score(self):
        rejected = subtitle_quality.subtitle_fingerprint("1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        config = self.config(existing_provenance_by_target_path={}, provider_strategy="fast_first")
        denied = dict(config, blocked_fingerprints_by_path={str(self.video): {"en": [rejected]}})
        self.assertEqual("no_result", self.download(92, denied)["status"])
        self.assertEqual(2, len(self.searches))
        self.assertEqual(b"original", self.target.read_bytes())
        self.assertTrue(self.download(92, config)["success"])

    def test_disabled_overwrite_and_unmarked_file_stay_protected(self):
        for options in (dict(automation_replace_if_better_score=False), dict(mode="manual")):
            row = self.download(92, self.config(**options))
            self.assertEqual("conflict_skip", row["status"])
            self.assertEqual(str(self.target), row["conflicts"][0]["target_path"])
        self.assertEqual(b"original", self.target.read_bytes())
        healthy = self.video.with_suffix(".en.srt")
        healthy.write_bytes(b"healthy")
        config = self.config(recovery_targets={}, existing_provenance_by_target_path={
            str(healthy): {"score_raw": 100}})
        self.assertEqual("conflict_skip", self.download(92, config)["status"])
        self.assertEqual(b"healthy", healthy.read_bytes())

    def test_stale_mark_and_failed_backup_never_publish(self):
        config = self.config()
        self.target.write_bytes(b"edited")
        self.assertFalse(self.download(92, config)["success"])
        self.assertEqual([], self.searches)
        self.target.write_bytes(b"original")
        with patch.object(subtitle_backups, "save", side_effect=OSError("disk full")):
            self.assertFalse(self.download(92, config)["success"])
        self.assertEqual(b"original", self.target.read_bytes())
        save = worker.save_subtitles

        def edit(*args, **kwargs):
            result = save(*args, **kwargs)
            self.target.write_bytes(b"newer file")
            return result

        with patch.object(worker, "save_subtitles", side_effect=edit):
            self.assertFalse(self.download(92, config)["success"])
        self.assertEqual(b"newer file", self.target.read_bytes())

    def test_queue_and_replay_clear_only_active_mark_and_keep_rejection(self):
        media = self.library.get_by_path(str(self.video))
        original = main.subtitle_file_fingerprint(self.target, "en")
        key = main.normalize_fs_path(str(self.video))
        self.enterContext(patch.object(main.automation_retry_store, "path", self.root / "retry.json"))
        self.enterContext(patch.multiple(main, automation_retry_durable_snapshot=main.default_automation_retry_state(),
                                        AUTOMATION_RETRY_STATE_PATH=self.root / "retry.json",
                                        automation_retry_revision=0, subtitle_recovery_failed=False))
        self.enterContext(patch.object(main.ignored_manager, "is_ignored", return_value=False))
        item = main.ensure_retry_item_locked(str(self.video))
        item["rejected_subtitles"] = {"en": [original]}
        rows, _, _ = main._worklist_projection_rows(self.settings, [media])
        self.assertEqual(str(self.target), rows[0]["recovery_path"])
        self.assertEqual("bad_sync", rows[0]["reason"])
        disabled = self.settings.model_copy(update={"automation_replace_if_better_score": False})
        self.assertFalse(main._worklist_projection_rows(disabled, [media])[0])
        self.assertTrue(self.download(92, self.config())["success"])
        main._recover_subtitles()
        self.assertFalse(main.subtitle_recovery_failed)
        self.assertFalse(self.library.get_by_path(str(self.video))["subtitles"][0]["bad_sync"])
        self.assertEqual([original], main.automation_retry_state["items"][key]["rejected_subtitles"]["en"])
        main._recover_subtitles()
        self.assertFalse(list((self.root / "pending_subtitles").glob("*.json")))

    def test_mark_survives_rescan_but_healthy_alternative_wins(self):
        media = self.library.get_by_path(str(self.video))
        scanned = dict(media, subtitles=[dict(language="en", path=str(self.target))])
        merged = merge_bad_sync_flags_into_media_entry(scanned, media)
        rules = self.settings.subtitle_coverage
        targets = bad_sync_targets(merged, ["en"], rules)
        self.assertTrue(targets["en"]["fingerprint"])
        merged["subtitles"].append(dict(language="en", path="healthy.en.srt"))
        self.assertEqual({}, bad_sync_targets(merged, ["en"], rules))
