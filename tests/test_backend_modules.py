import asyncio
import io
import json
import logging
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile
import unittest
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend.automation import (
    AutomationRuntime,
    AutomationScheduler,
    evaluate_retry_eligibility,
    select_download_batch,
)
from backend.logger import SubtitleManagerLogger
from backend.process_runner import ProcessRunner
from backend.runtime import RuntimeProxy
from backend.settings import AppSettings
from backend.subtitle_files import SubtitleFileOperations, merge_bad_sync_flags_into_media_entry


class FakeProcess:
    def __init__(self, stdout="", stderr="", running=False):
        self.stdout = io.StringIO(stdout)
        self.stderr = io.StringIO(stderr)
        self.returncode = None if running else 0
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


class FakeLibrary:
    def __init__(self, media):
        self.media = media

    def get_by_path(self, path):
        return self.media if self.media["path"] == path else None

    def update_transform(self, path, transform):
        updated = transform(self.media)
        if updated is None:
            return False
        self.media = updated
        return True


class FakeScheduler:
    def __init__(self):
        self.jobs = []

    def get_jobs(self):
        return list(self.jobs)

    def get_job(self, job_id):
        return next((job for job in self.jobs if job.id == job_id), None)

    def add_job(self, worker, trigger, **kwargs):
        job = SimpleNamespace(id=kwargs["id"], name=kwargs["name"], worker=worker, trigger=trigger)
        self.jobs = [item for item in self.jobs if item.id != job.id]
        self.jobs.append(job)

    def remove_job(self, job_id):
        self.jobs = [item for item in self.jobs if item.id != job_id]


class BackendModuleTests(unittest.TestCase):
    def test_policy_and_runtime_are_import_safe_and_stateful(self):
        runtime = AutomationRuntime()
        self.assertTrue(runtime.try_start("scan"))
        self.assertFalse(runtime.try_start("download"))
        runtime.finish("scan")
        self.assertTrue(runtime.try_start("download"))
        runtime.request_stop()
        self.assertTrue(runtime.is_stop_requested())
        self.assertEqual(["priority", "a"], select_download_batch(
            ["priority", "a", "b"], {"priority_paths": ["priority", "a"], "download_cursor": 0}, 2
        )[0])
        self.assertEqual("eligible", evaluate_retry_eligibility({"en": {}})["eligibility_bucket"])

    def test_scheduler_configuration_is_owned_by_scheduler_module(self):
        scheduler = FakeScheduler()
        owner = AutomationScheduler(scheduler)
        worker = lambda: None
        self.assertEqual(2, owner.configure_key(
            key="scan",
            enabled=True,
            schedule_text="08:10, every:2h",
            worker_fn=worker,
            field_name="automation_scan_schedule",
        ))
        self.assertEqual({"automation_scan_01", "automation_scan_02"}, {job.id for job in scheduler.jobs})
        self.assertEqual(2, owner.configure_key(
            key="scan",
            enabled=True,
            schedule_text="08:10, every:2h",
            worker_fn=worker,
            field_name="automation_scan_schedule",
        ))
        self.assertEqual(2, len(scheduler.jobs))

    def test_log_tail_cache_filters_rotation_and_buffer(self):
        with tempfile.TemporaryDirectory(dir="cache") as directory, \
             mock.patch.object(SubtitleManagerLogger, "configure"), mock.patch("backend.logger.atexit.register"):
            logs = SubtitleManagerLogger(directory)
            path = logs.log_path
            prefix = "2026-01-03 10:00:00,000"
            line = f"{prefix} [INFO] [subtitlemanager.app]"
            activity = f"{prefix} [ACTIVITY] [subtitlemanager.scan] started"
            path.write_text(activity + "\n" + "".join(f"{line} item {i}\n" for i in range(5000)), encoding="utf-8")
            with mock.patch.object(logs, "_parse_log_line", wraps=logs._parse_log_line) as parse:
                recent = logs.get_logs(limit=5)
                self.assertEqual(prefix, recent[-1]["timestamp"])
                logged_at = datetime.fromisoformat(recent[-1]["timestamp_iso"])
                self.assertIsNotNone(logged_at.utcoffset())
                self.assertEqual(datetime.fromisoformat(prefix).timestamp(), logged_at.timestamp())
                self.assertEqual("item 4999", recent[-1]["message"])
                self.assertLess(parse.call_count, 10)
                parse.reset_mock()
                logs._memory_entries.extend([dict(recent[0], message="item 4994"), *recent])
                self.assertEqual(recent, logs.get_logs(limit=5), "same-millisecond entries before the tail stay out")
                logs._memory_entries.append(dict(recent[-1], message="buffered"))
                self.assertEqual(["item 4999", "buffered"], [e["message"] for e in logs.get_logs(limit=5)[-2:]])
                parse.assert_not_called()
            self.assertEqual(["started"], [e["message"] for e in logs.get_logs(level="ACTIVITY", domain="scan")])
            self.assertEqual([], logs.get_logs(level="ERROR"))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{line} buffered\n{line} appended\n")
            self.assertEqual("appended", logs.get_logs(limit=5)[-1]["message"])
            path.rename(path.with_suffix(".log.1"))
            path.write_text("2026-01-04 10:00:00,000 [INFO] rotated\n", encoding="utf-8")
            self.assertEqual(["rotated"], [e["message"] for e in logs.get_logs(limit=5)])
            previous = logs.get_log_history_page(limit=1, loaded_files=["app.log.1"])
            self.assertEqual("appended", previous["entries"][0]["message"])
            self.assertTrue(previous["has_more"])
            path.write_text("2026-01-04 10:00:01,000 [INFO] new", encoding="utf-8")
            self.assertEqual(["new"], [e["message"] for e in logs.get_logs(limit=5)])

    def read_log_zip(self, response):
        self.assertEqual(200, response.status_code)
        self.assertEqual("application/zip", response.headers["content-type"])
        self.assertEqual("no-store", response.headers["cache-control"])
        disposition = response.headers["content-disposition"]
        self.assertRegex(disposition, r'^attachment; filename="subtitlemanager-all-logs-[\w-]+\.zip"$')
        filename = disposition.split('"')[1].removesuffix(".zip") + ".txt"
        with ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual([filename], archive.namelist())
            self.assertEqual(ZIP_DEFLATED, archive.getinfo(filename).compress_type)
            return archive.read(filename)

    def test_download_all_logs_includes_rotations_and_unflushed_records_once(self):
        from contextlib import closing
        from logging.handlers import MemoryHandler

        from fastapi.testclient import TestClient
        from backend import main

        with tempfile.TemporaryDirectory(dir="cache") as directory, \
             mock.patch.object(SubtitleManagerLogger, "configure"), mock.patch("backend.logger.atexit.register"):
            logs = SubtitleManagerLogger(directory)
            oldest = b"oldest\n" * 10000
            (logs.log_dir / "app.log.2").write_bytes(oldest)
            (logs.log_dir / "app.log.1").write_bytes(b"trace\n  details")
            (logs.log_dir / "other.log").write_bytes(b"unrelated\n")
            logs.log_path.write_bytes(b"current\n")
            with closing(logging.FileHandler(logs.log_path, encoding="utf-8")) as target, \
                 closing(MemoryHandler(100, target=target)) as buffer, \
                 mock.patch.object(main, "logger", logs):
                logs._file_handler = target
                logs._buffer_handler = buffer
                buffer.handle(logging.LogRecord("scan", logging.INFO, "", 0, "Čas", (), None))
                expected = oldest + b"trace\n  details\ncurrent\n" + "Čas\n".encode()
                response = TestClient(main.app).get("/api/logs/download?limit=1&level=ERROR")
                self.assertEqual(expected, self.read_log_zip(response))
                self.assertLess(len(response.content), len(expected))
                self.assertEqual(b"current\n", logs.log_path.read_bytes())

                stream = logs.iter_log_download()
                first = next(stream)
                self.assertLess(len(first), len(oldest))
                buffer.flush()
                target.handle(logging.LogRecord("scan", logging.INFO, "", 0, "later", (), None))
                self.assertEqual(expected, first + b"".join(stream))

    def test_redaction_preserves_media_paths_and_masks_sensitive_values_across_chunks(self):
        from execution.log_redaction import LogRedactor

        redactor = LogRedactor({"example": {"password": "stored key", "username": "en"}})
        text = (
            "2026-03-04 10:11:12,999 [ERROR] [scan] /media/Friends/Čas.en.srt version=1.2.3.4\n"
            r"C:\Shows\Friends\Video.mkv \\nas\Shows\Friends\Video.mkv" "\n"
            "https://alice:pwd@nas:8080/path?q=title&token=danger host=nas\n"
            "https://api.opensubtitles.org/search?api_key=badkey 429 stored%20key stored key\n"
            "192.0.2.1:8080 192.0.2.1. [2001:db8::1] box.local alice@example.org\n"
            "Authorization: Bearer abc.xyz\nCookie: sid=private; other=hidden\n"
            """{"password":"old value", "username":"alice", "api_key":"badkey"}""" "\n"
            r"error 'C:\\Shows\\Friends\\Video.mkv' auth=Bearer sensitive X-Auth-Token: hidden" "\n"
            "user=alice session_id=unique access_token=another Basic dGVzdA=="
        )
        data = text.encode()
        result = b"".join(redactor.stream(data[i:i+3] for i in range(0, len(data), 3))).decode()
        self.assertIn(text.splitlines()[0], result)
        self.assertIn(r"C:\Shows\Friends\Video.mkv \\[HOST_1]\Shows\Friends\Video.mkv", result)
        self.assertIn(r"C:\\Shows\\Friends\\Video.mkv", result)
        self.assertNotIn("sensitive", result)
        self.assertIn("https://[HOST_1]:8080/path", result)
        self.assertIn("api.opensubtitles.org/search", result)
        self.assertIn("[IP_1]:8080 [IP_1]. [[IP_2]] [HOST_2] [EMAIL_1]", result)
        self.assertEqual(2, result.count("[USER_1]"))
        for secret in ("alice", "pwd", "q=title", "danger", "badkey", "stored", "abc.xyz",
                       "private", "hidden", "old value", "unique", "another", "dGVzdA=="):
            self.assertNotIn(secret, result)

    def test_download_redaction_both_views_and_explicit_raw_export(self):
        from fastapi.testclient import TestClient
        from backend import main

        with tempfile.TemporaryDirectory(dir="cache") as directory, \
             mock.patch.object(SubtitleManagerLogger, "configure"), mock.patch("backend.logger.atexit.register"):
            logs = SubtitleManagerLogger(directory)
            prefix = "2026-01-03 10:00:00,000 [INFO] [subtitlemanager.app]"
            (logs.log_dir / "app.log.1").write_text(f"{prefix} previous 192.0.2.2\n", encoding="utf-8")
            logs.log_path.write_text(f"{prefix} 192.0.2.2 saved-secret /shows/Film.mkv\n", encoding="utf-8")
            settings = AppSettings(provider_credentials={"example": {"password": "saved-secret"}})
            with mock.patch.object(main, "logger", logs), mock.patch.object(main.settings_manager, "get", return_value=settings):
                client = TestClient(main.app)
                full = client.get("/api/logs/download")
                self.assertIn("redacted-", full.headers["content-disposition"])
                masked = self.read_log_zip(full).decode()
                self.assertEqual(2, masked.count("[IP_1]"))
                self.assertNotIn("saved-secret", masked)
                raw = client.get("/api/logs/download?redact=false")
                self.assertNotIn("redacted-", raw.headers["content-disposition"])
                self.assertIn(b"saved-secret", self.read_log_zip(raw))
                for entries in (client.get("/api/logs").json(), client.get("/api/logs/history").json()["entries"]):
                    self.assertIn("saved-secret", entries[0]["message"])
                    shown = client.post("/api/logs/download/shown", json=entries)
                    self.assertEqual(200, shown.status_code)
                    self.assertIn("text/plain", shown.headers["content-type"])
                    self.assertNotIn("saved-secret", shown.text)
                    self.assertIn("/shows/Film.mkv", shown.text)
                    self.assertNotIn("previous", shown.text)
                    entries[0]["message"] = "modified"
                    self.assertEqual(400, client.post("/api/logs/download/shown", json=entries).status_code)

    def test_log_rotation_with_identical_timestamps(self):
        with tempfile.TemporaryDirectory(dir="cache") as directory, \
             mock.patch.object(SubtitleManagerLogger, "configure"), mock.patch("backend.logger.atexit.register"):
            logs = SubtitleManagerLogger(directory)
            prefix = "2026-01-03 10:00:00,000 [INFO] [subtitlemanager.app]"
            logs.log_path.with_suffix(".log.1").write_text(f"{prefix} old\n", encoding="utf-8")
            logs.log_path.write_text(f"{prefix} new\n", encoding="utf-8")
            logs._memory_entries.extend(logs._parse_log_line(f"{prefix} {message}")
                                        for message in ("old", "new", "buffered"))
            self.assertEqual(["old", "new", "buffered"],
                             [e["message"] for e in logs.get_logs(limit=5, include_rotated=True)])
            self.assertEqual(["new", "buffered"], [e["message"] for e in logs.get_logs(limit=5)])

    def test_process_runner_can_feed_large_stdin_and_cancel_a_blocked_write(self):
        runner = ProcessRunner(monitor_interval_seconds=0.01)
        payload = "x" * 250000
        result = runner.run_download(
            [sys.executable, "-c", "import json,sys; print(json.dumps(dict(size=len(sys.stdin.read()))))"],
            stdin_text=payload, timeout_seconds=5,
        )
        self.assertEqual(len(payload), result["size"])
        result = runner.run_download(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            stdin_text=payload, stop_requested=lambda: True, timeout_seconds=5,
        )
        self.assertTrue(result["cancelled"])

    def test_process_runner_decodes_last_json_line(self):
        process = FakeProcess("diagnostic\n" + json.dumps({"success": True, "count": 2}) + "\n")
        runner = ProcessRunner(popen_factory=lambda *args, **kwargs: process, sleep=lambda _: None)
        result = runner.run_download(["worker"], timeout_seconds=1)
        self.assertEqual({"success": True, "count": 2, "elapsed_seconds": result["elapsed_seconds"]}, result)

    def test_process_runner_cancellation_terminates_worker(self):
        process = FakeProcess(running=True)
        calls = {"count": 0}

        def stop_requested():
            calls["count"] += 1
            return calls["count"] > 1

        runner = ProcessRunner(popen_factory=lambda *args, **kwargs: process, sleep=lambda _: None)
        result = runner.run_download(["worker"], timeout_seconds=60, stop_requested=stop_requested)
        self.assertTrue(result["cancelled"])
        self.assertTrue(process.terminated)

    def test_process_runner_timeout_returns_contract_error(self):
        process = FakeProcess(running=True)
        clock = iter([0.0, 2.0, 2.0, 2.0])
        runner = ProcessRunner(
            popen_factory=lambda *args, **kwargs: process,
            monotonic=lambda: next(clock),
            sleep=lambda _: None,
        )
        result = runner.run_download(["worker"], timeout_seconds=1)
        self.assertIn("Download timed out", result["error"])
        self.assertTrue(process.terminated)

    def test_process_runner_spawn_failure_returns_legacy_error_dict(self):
        def fail_spawn(*args, **kwargs):
            raise OSError("worker executable unavailable")

        result = ProcessRunner(popen_factory=fail_spawn).run_scan(["worker"])
        self.assertFalse(result.get("success", False))
        self.assertEqual("worker executable unavailable", result["error"])

    def test_process_runner_monitor_failure_terminates_and_drains_worker(self):
        process = FakeProcess(running=True)

        def stop_requested():
            raise RuntimeError("stop callback failed")

        runner = ProcessRunner(
            popen_factory=lambda *args, **kwargs: process,
            sleep=lambda _: None,
        )
        result = runner.run_download(["worker"], timeout_seconds=60, stop_requested=stop_requested)
        self.assertEqual("stop callback failed", result["error"])
        self.assertTrue(process.terminated)
        self.assertIsNotNone(process.returncode)

    def test_scan_job_clears_lifecycle_when_compatibility_runner_raises(self):
        from backend import main

        workspace_cache = Path(__file__).resolve().parents[1] / "cache" / "test-backend-modules"
        workspace_cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(workspace_cache)) as directory:
            root = Path(directory)
            settings = AppSettings(path_mode="portable", media_root=str(root))
            fake_manager = SimpleNamespace(get=lambda: settings)
            fake_ignored = SimpleNamespace(get_all_paths=lambda: [], is_ignored=lambda path: False)
            original_status = dict(main.scan_status)
            try:
                main.scan_status.update({"job_id": "spawn-failure", "running": False})
                with mock.patch.object(main, "settings_manager", fake_manager), \
                    mock.patch.object(main, "ignored_manager", fake_ignored), \
                    mock.patch.object(main, "get_effective_path_mode", return_value="portable"), \
                    mock.patch.object(main, "ensure_storage_ready"), \
                    mock.patch.object(main, "run_scan_script", side_effect=OSError("spawn failed")) as runner:
                    result = main.execute_scan_job([str(root)], 1, False)
                runner.assert_called_once()
                self.assertFalse(result["success"])
                self.assertEqual("error", main.scan_status["stage"])
                self.assertFalse(main.scan_status["running"])
                self.assertIn("spawn failed", main.scan_status["error"])
            finally:
                main.scan_status.clear()
                main.scan_status.update(original_status)

    def test_compatibility_extensions_include_configured_formats(self):
        operations = SubtitleFileOperations(subtitle_extensions=(".srt", ".mpl", ".txt", ".smi"))
        for suffix in (".mpl", ".txt", ".smi"):
            operations.validate_subtitle_extension(f"movie{suffix}")

    def test_runtime_proxy_resolves_only_on_first_use(self):
        calls = []

        def factory():
            calls.append("resolved")
            return SimpleNamespace(value=42)

        proxy = RuntimeProxy(factory)
        self.assertEqual([], calls)
        self.assertEqual(42, proxy.value)
        self.assertEqual(42, proxy.value)
        self.assertEqual(["resolved"], calls)

    def test_main_import_leaves_runtime_dependencies_unresolved(self):
        workspace_root = Path(__file__).resolve().parents[1]
        probe = (
            "import backend.main as m; "
            "assert m.settings_manager._value is None; "
            "assert m.library_manager._value is None; "
            "assert m.scheduler._value is None; "
            "assert m.logger._value is None"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(workspace_root),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)

    def test_download_timeout_keeps_unattributed_timeout_out_of_provider_stats(self):
        from backend import main

        fake_result = {
            "error": "OpenSubtitles timed out while searching",
            "provider_summary": {},
            "provider_timing_summary": {},
            "elapsed_seconds": 1.25,
            "results": [],
        }
        fake_runner = SimpleNamespace(run_download=lambda *args, **kwargs: dict(fake_result))
        with mock.patch.object(main, "ProcessRunner", return_value=fake_runner), \
            mock.patch.object(main, "apply_provider_cooldown_filter", return_value=(["opensubtitles"], {})), \
            mock.patch.object(main, "update_provider_runtime_after_download"):
            result = main._run_download_script_via_process_runner({
                "providers": ["opensubtitles"],
                "paths": ["/media/movie.mkv"],
                "mode": "manual",
            })
        self.assertEqual(1, result["timed_out_count"])
        self.assertEqual({}, result["provider_timing_summary"])
        self.assertEqual({}, result["provider_summary"])

    def test_scan_wrapper_logs_worker_error_samples(self):
        from backend import main

        fake_runner = SimpleNamespace(run_scan=lambda *args, **kwargs: {
            "success": False,
            "errors": ["DISTINCTIVE_SCAN_ERROR"],
            "files": [],
        })
        with mock.patch.object(main, "ProcessRunner", return_value=fake_runner), \
            mock.patch.object(main.log_scan, "error") as error_log:
            result = main._run_scan_script_via_process_runner(
                paths=["/media"],
                capture_all_scan_errors=True,
            )
        self.assertFalse(result["success"])
        self.assertTrue(any("DISTINCTIVE_SCAN_ERROR" in call.args[0] for call in error_log.call_args_list))

    def test_download_wrapper_logs_per_item_activity_outcomes(self):
        from backend import main

        fake_runner = SimpleNamespace(run_download=lambda *args, **kwargs: {
            "success": True,
            "processed": 2,
            "results": [
                {
                    "path": "/media/movie.mkv",
                    "status": "success",
                    "downloaded_languages": ["en"],
                    "providers": ["opensubtitles"],
                },
                {
                    "path": "/media/other.mkv",
                    "status": "no_result",
                    "requested_languages": ["en"],
                },
            ],
        })
        with mock.patch.object(main, "ProcessRunner", return_value=fake_runner), \
            mock.patch.object(main, "update_provider_runtime_after_download"), \
            mock.patch.object(main.log_download, "activity") as activity:
            result = main._run_download_script_via_process_runner({
                "providers": ["opensubtitles"],
                "paths": ["/media/movie.mkv", "/media/other.mkv"],
                "mode": "manual",
            })
        self.assertTrue(result["success"])
        messages = [call.args[0] for call in activity.call_args_list]
        self.assertTrue(any("Downloaded subtitles" in message for message in messages))
        self.assertTrue(any("No subtitles found" in message for message in messages))

    def test_copy_subdir_wrapper_maps_unexpected_operation_failure(self):
        from backend import main

        workspace_cache = Path(__file__).resolve().parents[1] / "cache" / "test-backend-modules"
        workspace_cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(workspace_cache)) as directory:
            root = Path(directory)
            video = root / "movie.mkv"
            subtitle = root / "subdir" / "movie.en.srt"
            subtitle.parent.mkdir()
            video.write_bytes(b"video")
            subtitle.write_text("subtitle", encoding="utf-8")
            settings = AppSettings(
                path_mode="portable",
                media_root=str(root),
                detect_subdir_external_subtitles=True,
            )
            with mock.patch.object(main, "require_storage_ready"), \
                mock.patch.object(main, "settings_manager", SimpleNamespace(get=lambda: settings)), \
                mock.patch.object(main, "find_subdir_subtitle_entry", return_value={"language": "en"}), \
                mock.patch.object(
                    main,
                    "_subtitle_operations_for_current_library",
                    side_effect=RuntimeError("copy operation failed"),
                ):
                with self.assertRaises(main.HTTPException) as raised:
                    asyncio.run(main.copy_subdir_subtitle(main.CopySubdirSubtitleRequest(
                        video_path=str(video),
                        subtitle_path=str(subtitle),
                        language="en",
                    )))
        self.assertEqual(500, raised.exception.status_code)
        self.assertIn("copy operation failed", str(raised.exception.detail))

    def test_production_queue_uses_automation_eligibility_policy(self):
        from backend import main

        settings = AppSettings(languages=["en"], automation_download_backoff_enabled=True)
        media = {
            "path": "C:\\media\\movie.mkv",
            "subtitles": [],
            "embedded_subtitle_languages": [],
        }
        original_ignored = main.ignored_manager
        try:
            main.ignored_manager = SimpleNamespace(is_ignored=lambda path: False)
            with mock.patch.object(
                main.automation_retry_coordinator,
                "evaluate",
                wraps=main.automation_retry_coordinator.evaluate,
            ) as evaluate:
                record = main._build_download_queue_record(
                    media=media,
                    settings=settings,
                    requested=["en"],
                    now_ts=0.0,
                    backoff_enabled=True,
                    replace_if_better_score=False,
                    upgrade_until_score_percent=80,
                )
            self.assertEqual("eligible", record["eligibility_bucket"])
            evaluate.assert_called_once()
        finally:
            main.ignored_manager = original_ignored

    def test_subtitle_operations_mutate_files_and_metadata(self):
        workspace_cache = Path(__file__).resolve().parents[1] / "cache" / "test-backend-modules"
        workspace_cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=str(workspace_cache)) as directory:
            root = Path(directory)
            video = root / "movie.mkv"
            source = root / "subdir" / "movie.eng.srt"
            source.parent.mkdir()
            video.write_bytes(b"video")
            source.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
            media = {
                "path": str(video),
                "subtitles": [{"path": str(source), "language": "en", "source": "subdir"}],
                "embedded_subtitle_languages": [],
            }
            library = FakeLibrary(media)
            callbacks = {"removed": [], "renamed": [], "rescanned": []}
            operations = SubtitleFileOperations(
                library=library,
                build_renamed_path=lambda **kwargs: (str(root / "movie.en.srt"), False),
                remove_provenance=lambda video_path, subtitle_path: callbacks["removed"].append(subtitle_path),
                rename_provenance=lambda **kwargs: callbacks["renamed"].append(kwargs),
                rescan_media=lambda video_path: callbacks["rescanned"].append(video_path),
            )
            self.assertEqual(media["subtitles"][0], operations.find_subdir_entry(str(video), str(source)))
            preview = operations.preview(str(source), 10)
            self.assertEqual("utf-8-sig", preview["encoding"])

            copied_result = operations.copy_subdir_subtitle(
                str(video), str(source), media["subtitles"][0], "en"
            )
            copied = Path(copied_result["target_path"])
            self.assertTrue(copied_result["library_updated"])
            renamed_result = operations.rename_subtitle(
                str(video), str(copied), normalized_lang="en"
            )
            renamed = Path(renamed_result["new_path"])
            self.assertTrue(renamed_result["library_updated"])
            self.assertTrue(callbacks["renamed"])
            self.assertTrue(operations.set_bad_sync(str(video), str(renamed), True))
            renamed_entry = next(item for item in library.media["subtitles"] if item["path"] == str(renamed))
            self.assertTrue(renamed_entry["bad_sync"])
            deleted_result = operations.delete_subtitle(str(video), str(renamed))
            self.assertTrue(deleted_result["success"])
            self.assertEqual([str(renamed)], callbacks["removed"])

    def test_bad_sync_merge_preserves_existing_flag(self):
        scanned = {"subtitles": [{"path": "movie.en.srt", "language": "en"}]}
        existing = {"subtitles": [{"path": "movie.en.srt", "language": "en", "bad_sync": True}]}
        merged = merge_bad_sync_flags_into_media_entry(scanned, existing)
        self.assertTrue(merged["subtitles"][0]["bad_sync"])


if __name__ == "__main__":
    unittest.main()
