"""Offline provider and process tests using Subliminal's real scoring and save paths."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.support_runtime import configure_test_runtime

configure_test_runtime()

from subliminal import core
from subliminal.exceptions import DownloadLimitExceeded
from subliminal.subtitle import Subtitle
from subliminal.video import Movie

from backend import main
from execution import download_subtitles as worker
from execution import provider_diagnostics, subtitle_backups


class FixtureSubtitle(Subtitle):
    def get_matches(self, video):
        if self.provider_name == "low":
            return {"title"}
        if self.provider_name == "first":
            return {"title", "year"}
        return {"hash"}


class FixtureProvider:
    def __init__(self, name, searches):
        self.name = name
        self.searches = searches

    def __call__(self, **kwargs):
        return self

    def initialize(self):
        pass

    def terminate(self):
        pass

    def check(self, video):
        return True

    def check_languages(self, languages):
        return languages

    def list_subtitles(self, video, languages):
        self.searches.append((self.name, sorted(map(str, languages))))
        if self.name == "limited":
            raise DownloadLimitExceeded("HTTP 429")
        if self.name == "slow":
            time.sleep(0.1)
            return []
        if Path(video.name).stem == "blocked":
            time.sleep(15)
        candidates = []
        for language in languages:
            if self.name == "first" and str(language) != "en":
                continue
            subtitle = FixtureSubtitle(language, self.name, fps=30 if self.name == "wrongfps" else 24)
            subtitle.provider_name = self.name
            candidates.append(subtitle)
        return candidates

    def download_subtitle(self, subtitle):
        if self.name != "invalid":
            subtitle.content = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n\n"


@contextmanager
def offline_providers():
    searches = []
    providers = {
        name: SimpleNamespace(plugin=FixtureProvider(name, searches))
        for name in ("first", "best", "slow", "limited", "low", "wrongfps", "invalid")
    }

    def scan(path, config):
        video = Movie(path, "Fixture", year=2020)
        video.frame_rate = 24
        return video

    with patch.object(core, "provider_manager", providers), \
            patch.object(provider_diagnostics, "provider_manager", providers), \
            patch.object(worker, "provider_manager", providers), \
            patch.object(worker, "available_provider_names", return_value=list(providers)), \
            patch.object(worker, "scan_video_for_search", side_effect=scan):
        yield searches


def run_worker():
    with offline_providers(), patch.dict(os.environ, CONFIG_DIR=sys.argv[2], CACHE_DIR=sys.argv[2]):
        worker.main()


class DownloadStrategyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir="cache")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, CONFIG_DIR=str(self.folder), CACHE_DIR=str(self.folder))
        env.start()
        self.addCleanup(env.stop)

    def config(self, *names, **options):
        paths = []
        for name in names:
            path = self.folder / (name + ".mkv")
            path.write_bytes(b"fixture")
            paths.append(str(path))
        return {
            "paths": paths, "languages": ["en"], "providers": ["first", "best"],
            "delay_seconds": 0, "log_level": "ERROR", **options,
        }

    def test_language_priority_cannot_enable_providers_and_thresholds_stay_local(self):
        with offline_providers() as searches:
            config = self.config("priority", languages=["sl", "en"], provider_strategy="fast_first",
                                 language_policies={"sl": {"provider_priority": ["disabled", "best"]},
                                                    "en": {"min_score_percent": 99}})
            result = worker.download_batch(config)
            self.assertEqual([("first", ["en"]), ("best", ["en"]), ("best", ["sl"])], searches)
            self.assertEqual({"sl", "en"}, {row["language"] for row in result["results"][0]["details"]})

    def test_search_preview_and_select_single_provider_never_silently_substitute(self):
        with offline_providers() as searches:
            config = self.config("manual")
            probe = worker.download_batch({**config, "action": "search_only", "include_candidates": True})
            self.assertEqual("matches", probe["outcome"])
            self.assertEqual(["best", "first"], [row["provider"] for row in probe["candidates"]])
            row = probe["candidates"][1]
            config.update(providers=["first"], selected_candidate=["first", row["identifier"]])
            preview = worker.download_batch({**config, "preview_only": True})
            self.assertIn("Hello", preview["results"][0]["preview"])
            self.assertFalse(list(self.folder.glob("*.srt")))
            stale = worker.download_batch({**config, "selected_candidate": ["first", "expired"]})
            self.assertEqual("no_result", stale["results"][0]["status"])
            self.assertFalse(list(self.folder.glob("*.srt")))
            saved = worker.download_batch(config)
            self.assertEqual("first", saved["results"][0]["details"][0]["provider"])

    def test_video_replaced_during_save_cannot_receive_old_candidates(self):
        config = self.config("changed")
        original = worker.save_subtitles

        def replace_video(*args, **kwargs):
            result = original(*args, **kwargs)
            Path(config["paths"][0]).write_bytes(b"different video")
            return result

        with offline_providers(), patch.object(worker, "save_subtitles", side_effect=replace_video):
            result = worker.download_batch(config)
        self.assertIn("Video changed", result["results"][0]["error"])
        self.assertFalse(list(self.folder.glob("*.srt")))

    def test_conflict_storage_uses_configured_encoding(self):
        text = "čšž"
        candidate = SimpleNamespace(content=text.encode("cp1250"), text=text)
        staged = worker.stage_conflict_subtitle(stage_dir=self.folder, conflict_id="a" * 16,
                                                subtitle=candidate, encoding="utf-8-sig")
        self.assertEqual(text.encode("utf-8-sig"), Path(staged).read_bytes())

    def test_provider_bom_does_not_override_output_encoding(self):
        body = "1\n00:00:01,000 --> 00:00:02,000\nCafé\n\n"

        def download(provider, subtitle):
            subtitle.encoding = "UTF-8"
            subtitle.content = body.encode("utf-8-sig")

        with offline_providers(), patch.object(FixtureProvider, "download_subtitle", download):
            for encoding in ("utf-8-sig", "utf-8", "latin-1", None):
                with self.subTest(encoding=encoding):
                    name = str(encoding)
                    config = self.config(name, providers=["best"], conflict_stage_dir=str(self.folder))
                    if encoding != "utf-8-sig":
                        config["encoding"] = encoding
                    target = self.folder / (name + ".en.srt")
                    expected = body.encode(encoding or "utf-8-sig")
                    saved = worker.download_batch(config)["results"][0]
                    self.assertTrue(saved["success"], saved)
                    self.assertEqual(expected, target.read_bytes().replace(b"\r\n", b"\n"))

                    target.write_bytes(b"Keep existing")
                    conflict = worker.download_batch(config)["results"][0]["conflicts"][0]
                    self.assertEqual(expected, Path(conflict["staged_file"]).read_bytes())
                    self.assertEqual(b"Keep existing", target.read_bytes())

    def test_identical_target_is_skipped_before_publication_or_conflict(self):
        target = self.folder / "identical.en.srt"
        target.write_bytes(b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n")
        with offline_providers():
            result = worker.download_batch(self.config("identical"))
        self.assertEqual("no_result", result["results"][0]["status"])
        self.assertEqual(1, result["provider_diagnostics"]["best"]["rejection_reasons"]["duplicate"])
        self.assertFalse((self.folder / "pending_subtitles").exists())

    def test_fast_first_skips_remaining_providers_while_balanced_ranks_all(self):
        with offline_providers() as searches:
            balanced = worker.download_batch(self.config("balanced"))
            self.assertEqual("best", balanced["results"][0]["details"][0]["provider"])
            self.assertEqual([("first", ["en"]), ("best", ["en"])], searches)
            searches.clear()
            fast = worker.download_batch(self.config("fast", provider_strategy="fast_first"))
            self.assertEqual([("first", ["en"])], searches)
            detail = fast["results"][0]["details"][0]
            self.assertEqual("first", detail["provider"])
            intent = self.folder / "pending_subtitles" / (detail["_pending_operation"] + ".json")
            self.assertTrue(intent.is_file())
            self.assertEqual(0, fast["provider_summary"]["best"]["attempted"])

    def test_fast_first_continues_when_automatic_upgrade_would_be_weaker(self):
        target = self.folder / "upgrade.en.srt"
        target.write_bytes(b"installed")
        config = self.config("upgrade", mode="auto", provider_strategy="fast_first",
                             existing_provenance_by_target_path={str(target): {"score_raw": 250}})
        with offline_providers() as searches:
            result = worker.download_batch(config)
        self.assertEqual(["first", "best"], [name for name, _ in searches])
        self.assertEqual("best", result["results"][0]["details"][0]["provider"])
        snapshot, = subtitle_backups.listing()
        with subtitle_backups.stage(snapshot["id"]) as (metadata, staged):
            self.assertEqual(b"installed", staged.read_bytes())
            self.assertEqual(250, metadata["provenance"]["score_raw"])

    def test_later_save_failure_retains_first_language(self):
        publish = worker.publish_subtitle
        def fail_second(stage, target, **kwargs):
            if list(self.folder.glob("*.srt")):
                raise OSError("no space")
            publish(stage, target, **kwargs)

        with offline_providers(), patch.object(worker, "publish_subtitle", side_effect=fail_second):
            result = worker.download_batch(self.config("multi", languages=["en", "sl"], providers=["best"]))
        row = result["results"][0]
        self.assertEqual("partial", row["status"])
        self.assertEqual("no space", row["error"])
        self.assertEqual(1, len(row["details"]))
        self.assertEqual(1, result["provider_diagnostics"]["best"]["saved_count"])

    def test_subtis_search_and_download_real_adapter_offline(self):
        from subliminal.providers.subtis import Session

        media = "Big.Buck.Bunny.2008"
        config = self.config(media, providers=["subtis"], languages=["es"], download_min_score_percent=0)
        search = Mock(status_code=200)
        search.json.return_value = {
            "subtitle": {"subtitle_link": "https://example.invalid/subtitle"},
            "title": {"title_name": "Big Buck Bunny (2008)"},
        }
        download = Mock(content=b"1\n00:00:01,000 --> 00:00:02,000\nHola\n\n")
        with patch.object(Session, "get", side_effect=[search, search, download]) as get:
            probe = worker.download_batch(dict(config, action="search_only"))
            self.assertEqual("matches", probe["outcome"], probe)
            self.assertEqual(1, get.call_count)
            self.assertFalse(list(self.folder.glob("*.srt")))
            result = worker.download_batch(config)
            self.assertEqual(3, get.call_count)
        self.assertEqual(1, result["successful"], result)
        self.assertEqual(1, result["provider_diagnostics"]["subtis"]["saved_count"])
        self.assertIn("Hola", (self.folder / (media + ".es.srt")).read_text(encoding="utf-8-sig"))

    def test_failed_publication_preserves_previous_subtitle(self):
        config = self.config("existing", overwrite_existing=True)
        target = self.folder / "existing.en.srt"
        target.write_bytes(b"original")
        with offline_providers(), patch("execution.subtitle_recovery.prepare", side_effect=OSError("disk full")):
            result = worker.download_batch(config)
        self.assertEqual("disk full", result["results"][0]["error"])
        self.assertEqual(b"original", target.read_bytes())

    def test_fast_first_uses_only_remaining_languages_after_slow_miss(self):
        config = self.config("multi", provider_strategy="fast_first",
                             providers=["slow", "first", "best"], languages=["en", "sl"])
        with offline_providers() as searches:
            result = worker.download_batch(config)
        self.assertEqual([("slow", ["en", "sl"]), ("first", ["en", "sl"]), ("best", ["sl"])], searches)
        self.assertGreaterEqual(result["provider_diagnostics"]["slow"]["search_seconds"], 0.08)
        self.assertEqual(["en", "sl"], result["results"][0]["languages"])
        for language in ("en", "sl"):
            self.assertIn("Hello", (self.folder / f"multi.{language}.srt").read_text(encoding="utf-8-sig"))

    def test_fast_first_falls_back_after_rate_limit_rejections_and_invalid_content(self):
        config = self.config("one", "two", provider_strategy="fast_first", provider_cooldown_minutes=2,
                             providers=["limited", "low", "wrongfps", "invalid", "best"])
        with offline_providers():
            result = worker.download_batch(config)
        stats = result["provider_diagnostics"]
        self.assertEqual(1, stats["limited"]["skipped_cooldown"])
        self.assertEqual(2, stats["low"]["rejected_score"])
        self.assertEqual(2, stats["wrongfps"]["rejected_fps"])
        self.assertEqual(2, stats["invalid"]["invalid_content"])
        self.assertEqual(2, stats["best"]["saved_count"])

    def test_batch_log_level_does_not_change_provider_events_or_fallback(self):
        for level in ("INFO", "DEBUG"):
            config = self.config(*(f"{level}-{i}" for i in range(3)), providers=["limited", "best"])
            if level == "INFO":
                del config["log_level"]  # Exercise the default.
            else:
                config["log_level"] = level
            lines = []
            result = self.run_batch(config, stderr=lambda prefix, line: lines.append(line))
            failures = [event for event in result["provider_events"] if event.get("kind") == "rate_limit"]
            self.assertEqual(3, len(failures))
            self.assertEqual(3, result["provider_diagnostics"]["limited"]["search_failures"])
            self.assertEqual(3, result["provider_diagnostics"]["best"]["saved_count"])
            logs = "".join(lines)
            if level == "INFO":
                self.assertEqual(2, len(lines), logs)
                self.assertIn("suppressed=2", logs)
                self.assertNotIn("Traceback", logs)
            else:
                self.assertEqual(3, logs.count("Traceback (most recent call last)"))
                self.assertIn("item_summary event=end", logs)
                self.assertIn("batch_summary event=end", logs)
                self.assertNotIn("suppressed", logs)

    def run_batch(self, config, stop_requested=lambda: False, stderr=None):
        from backend.process_runner import ProcessRunner

        self_folder = self.folder

        class OfflineRunner(ProcessRunner):
            def run_download(self, command, **kwargs):
                return super().run_download(
                    [sys.executable, "-c", "from tests.test_download_strategy import run_worker; run_worker()", "-", str(self_folder)],
                    **kwargs,
                )

        with patch.object(main, "ProcessRunner", OfflineRunner), \
                patch.object(main, "_is_manual_download_stop_requested", stop_requested), \
                patch.object(main, "apply_provider_cooldown_filter", side_effect=lambda names, mins: (names, {})), \
                patch.object(main, "update_provider_runtime_after_download"), \
                patch.object(main, "log_download", Mock()), \
                patch.object(main, "log_subprocess_stderr_line", side_effect=stderr):
            return main.run_download_script(config)

    def test_item_timeout_preserves_success_and_continues_without_retrying_or_losing_cooldown(self):
        config = self.config("one", "blocked", "two", download_item_timeout_seconds=1,
                             providers=["limited", "best"], provider_cooldown_minutes=5)
        started = time.monotonic()
        result = self.run_batch(config)
        self.assertLess(time.monotonic() - started, 12)
        self.assertEqual(["success", "timeout", "success"], [row["status"] for row in result["results"]])
        self.assertEqual(config["paths"], [row["path"] for row in result["results"]])
        self.assertEqual(1, result["timed_out_count"])
        self.assertEqual(2, result["successful"])
        self.assertEqual(1, result["failed"])
        self.assertEqual(1, result["provider_summary"]["limited"]["attempted"])
        self.assertEqual(2, result["provider_summary"]["best"]["downloaded"])
        self.assertEqual(0, result["provider_timing_summary"]["best"]["timed_out"])
        self.assertFalse((self.folder / "blocked.en.srt").exists())

    def test_cancellation_keeps_completed_rows_with_no_item_deadline(self):
        config = self.config("one", "blocked", "two", download_item_timeout_seconds=0)
        result = self.run_batch(config, stop_requested=(self.folder / "one.en.srt").exists)
        self.assertTrue(result["cancelled"])
        self.assertEqual([config["paths"][0]], [row["path"] for row in result["results"]])
        self.assertEqual(0, result["timed_out_count"])
        self.assertFalse((self.folder / "two.en.srt").exists())
