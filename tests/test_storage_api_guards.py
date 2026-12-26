import asyncio
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from fastapi import HTTPException
from fastapi.testclient import TestClient

import backend.main as main
from backend.ignored import IgnoredManager
from backend.library import LibraryManager
from backend.settings import SettingsManager
from backend.storage import StorageUnavailableError


class StorageApiGuardTests(unittest.TestCase):
    def setUp(self):
        self.workspace_root = Path(__file__).resolve().parents[1]
        self.temp_dir = TemporaryDirectory(dir=self.workspace_root / "cache")
        self.root = Path(self.temp_dir.name)
        self.original = {
            "settings_manager": main.settings_manager,
            "library_manager": main.library_manager,
            "ignored_manager": main.ignored_manager,
            "storage_diagnostics_initialized": main.storage_diagnostics_initialized,
            "automation_state_storage_error": main.automation_state_storage_error,
            "automation_state_durable_snapshot": main.automation_state_durable_snapshot,
            "automation_retry_storage_error": main.automation_retry_storage_error,
            "automation_retry_durable_snapshot": copy.deepcopy(main.automation_retry_durable_snapshot),
            "automation_retry_state": copy.deepcopy(main.automation_retry_state),
            "provider_runtime_storage_error": main.provider_runtime_storage_error,
            "PROVIDER_RUNTIME_STATE_PATH": main.PROVIDER_RUNTIME_STATE_PATH,
            "AUTOMATION_STATE_PATH": main.AUTOMATION_STATE_PATH,
            "AUTOMATION_RETRY_STATE_PATH": main.AUTOMATION_RETRY_STATE_PATH,
        }
        main.settings_manager = SettingsManager(self.root / "settings.json")
        main.library_manager = LibraryManager(self.root / "library.json")
        main.ignored_manager = IgnoredManager(self.root / "ignored.json")
        main.storage_diagnostics_initialized = False
        main.automation_state_storage_error = None
        main.automation_state_durable_snapshot = main.default_automation_state()
        main.automation_retry_storage_error = None
        main.provider_runtime_storage_error = None

    def tearDown(self):
        for name, value in self.original.items():
            if name == "automation_retry_state":
                main.automation_retry_state.clear()
                main.automation_retry_state.update(value)
            else:
                setattr(main, name, value)
        self.temp_dir.cleanup()

    @patch.object(main, "get_effective_path_mode", return_value="container")
    def test_setup_only_opens_automatically_on_a_new_installation(self, _mode):
        client = TestClient(main.app)
        first = client.get("/", follow_redirects=False)
        self.assertEqual(first.headers["location"], "/setup")
        self.assertIn("modules/setup.js", client.get("/setup").text)
        self.assertTrue(client.get("/api/settings").json()["setup_required"])
        self.assertEqual(client.get("/?setup=skip", follow_redirects=False).status_code, 200)
        self.assertFalse(main.settings_manager.settings_file.exists())
        self.assertFalse(main.settings_manager.get().automation_download_enabled)
        main.settings_manager.update(languages=["en", "sl"])
        self.assertFalse(client.get("/api/settings").json()["setup_required"])
        self.assertEqual(client.get("/", follow_redirects=False).status_code, 200)
        self.assertEqual(client.get("/setup").status_code, 200)

    def test_details_range_and_subtitles_use_single_visible_row(self):
        media = self.root / "video.mkv"
        media.write_bytes(b"0123456789")
        subtitle = self.root / "video.en.srt"
        subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        main.library_manager.update_file({"path": str(media), "subtitles": [
            {"path": str(subtitle), "language": "en", "source": "local"}
        ]})
        client = TestClient(main.app)
        alias = str(self.root / "alias" / ".." / media.name)
        with patch.object(main.library_manager, "get_all", side_effect=AssertionError("full read")):
            details = client.get("/api/media/details", params={"path": alias})
            self.assertEqual(200, details.status_code)
            stream = client.get("/api/media/stream", params={"path": str(media)}, headers={"Range": "bytes=3-5"})
            self.assertEqual(206, stream.status_code)
            self.assertEqual(b"345", stream.content)
            vtt = client.get("/api/media/subtitles/vtt", params={"video_path": alias, "subtitle_path": str(subtitle)})
            self.assertIn("WEBVTT", vtt.text)
            main.ignored_manager.add(str(media))
            for route in ("details", "stream"):
                self.assertEqual(404, client.get("/api/media/" + route, params={"path": alias}).status_code)

    def test_inventory_pages_share_checked_time_but_repair_reads_live_files(self):
        media = self.root / "movie.mkv"
        media.touch()
        main.settings_manager.update(scan_paths=[{"path": str(self.root), "enabled": True}])
        main.library_manager.update_file({"path": str(media), "type": "movie"})
        subs = [self.root / ("movie." + lang + ".srt") for lang in ("en", "sl")]
        for sub in subs:
            sub.touch()
        main.automation_retry_state["items"] = {
            str(media): {"path": str(media), "subtitle_provenance": {
                str(sub): {"language": lang} for sub, lang in zip(subs, ("en", "sl"))
            }}
        }
        with patch.object(main, "_inventory_cache", None, create=True), \
                patch.object(main, "_inventory_file_state", wraps=main._inventory_file_state) as check, \
                patch.object(main.settings_manager, "get", wraps=main.settings_manager.get) as settings, \
                patch.object(main.time, "monotonic", return_value=100) as clock:
            first = main.get_downloaded_subtitles_inventory(limit=1)
            second = main.get_downloaded_subtitles_inventory(limit=1, offset=1)
            self.assertEqual(3, check.call_count)
            self.assertEqual(1, settings.call_count)
            self.assertEqual(first["checked_at"], second["checked_at"])
            self.assertNotEqual(first["items"][0]["record_id"], second["items"][0]["record_id"])
            self.assertEqual(2, first["status_counts"]["available"])
            subs[0].unlink()
            self.assertEqual(1, sum(row["status"] == "missing" for row in main.collect_downloaded_subtitle_inventory_rows()))
            clock.return_value += 11
            self.assertEqual(1, main.get_downloaded_subtitles_inventory(status="missing")["total"])
            main.ignored_manager.add(str(media))
            self.assertFalse(main.get_downloaded_subtitles_inventory()["items"][0]["media_in_library"])
            main.settings_manager.update(scan_paths=[])
            self.assertEqual(2, main.get_downloaded_subtitles_inventory(status="source_unavailable")["total"])

    def corrupt(self, manager_name, filename):
        path = self.root / filename
        path.write_text("{broken", encoding="utf-8")
        setattr(main, manager_name, {
            "settings_manager": SettingsManager,
            "library_manager": LibraryManager,
            "ignored_manager": IgnoredManager,
        }[manager_name](path))

    def test_status_and_static_ui_remain_available_while_store_routes_return_503(self):
        self.corrupt("library_manager", "library.json")
        self.corrupt("settings_manager", "settings.json")
        self.corrupt("ignored_manager", "ignored.json")

        status = asyncio.run(main.api_status())
        stores = {entry["store"] for entry in status["storage_errors"]}
        self.assertEqual({"settings", "library", "ignored"}, stores)
        self.assertEqual("the persisted JSON is corrupt", status["storage_errors"][0]["error"])

        with self.assertRaises(HTTPException) as media_error:
            main.get_media()
        self.assertEqual(503, media_error.exception.status_code)
        with self.assertRaises(HTTPException) as settings_error:
            asyncio.run(main.get_settings())
        self.assertEqual(503, settings_error.exception.status_code)
        self.assertEqual(200, TestClient(main.app).get("/").status_code)

    def test_delete_guard_prevents_subtitle_side_effect_when_library_is_corrupt(self):
        subtitle_path = self.root / "movie.en.srt"
        subtitle_path.write_text("1\n00:00:00,000 --> 00:00:01,000\ntext\n", encoding="utf-8")
        self.corrupt("library_manager", "library.json")

        request = main.DeleteSubtitleRequest(
            video_path=str(self.root / "movie.mkv"),
            subtitle_path=str(subtitle_path),
            language="en",
        )
        with self.assertRaises(HTTPException) as error:
            asyncio.run(main.delete_subtitle(request))
        self.assertEqual(503, error.exception.status_code)
        self.assertTrue(subtitle_path.exists())

    def test_download_guard_prevents_worker_start_when_provider_state_is_corrupt(self):
        provider_path = self.root / "provider_runtime_stats.json"
        provider_path.write_text("{broken", encoding="utf-8")
        main.PROVIDER_RUNTIME_STATE_PATH = provider_path
        main.provider_runtime_storage_error = None
        main.storage_diagnostics_initialized = False

        # The regular route guard executes before candidate selection or any
        # subprocess/download side effect.
        request = main.DownloadRequest(paths=[str(self.root / "movie.mkv")])
        with self.assertRaises(HTTPException) as error:
            main.download_subtitles(request)
        self.assertEqual(503, error.exception.status_code)
        self.assertFalse(main.automation_runtime_state.get("download_running"))

    def test_only_active_matching_jobs_use_scan_progress(self):
        client = TestClient(main.app)
        progress = {"job_id": "current", "stage": "discovering"}
        with patch.dict(main.scan_status, job_id="current", running=False, stage="done"), \
                patch.object(main, "read_scan_progress", return_value=progress) as read:
            def stage():
                return client.get("/api/scan/status").json()["stage"]

            self.assertEqual("done", stage())
            read.assert_not_called()
            main.scan_status.update(running=True, stage="queued")
            self.assertEqual("discovering", stage())
            main.scan_status.update(job_id="next")
            self.assertEqual("queued", stage())
            main.scan_status.update(job_id="current", stage="cancelling")
            self.assertEqual("cancelling", stage())

    def test_folder_access_checks_one_root_without_writing(self):
        client = TestClient(main.app)
        media = self.root / "media"
        media.mkdir()
        main.settings_manager.update(media_root=str(self.root))

        def check(path):
            return client.get("/api/fs/access", params={"path": str(path)}).json()

        self.assertEqual({"readable": True, "writable": True}, check(media))
        with patch.object(main.os, "access", side_effect=lambda path, flag: flag != main.os.W_OK):
            self.assertEqual({"readable": True, "writable": False}, check(media))
        self.assertEqual([], list(media.iterdir()))
        unavailable = check(media / "offline")
        self.assertFalse(unavailable["readable"])
        self.assertIsNone(unavailable["writable"])
        self.assertTrue(unavailable["error"])
        with patch.object(main, "get_effective_path_mode", return_value="container"):
            result = client.get("/api/fs/access", params={"path": "/media/../other"})
            self.assertEqual(400, result.status_code)

    def test_settings_credentials_are_write_only_and_partial(self):
        client = TestClient(main.app)
        values = {"first": {"username": "sample-user", "password": "old-pass"}, "second": {"token": "other-token"}}

        def check_response(response):
            self.assertEqual(200, response.status_code)
            self.assertNotIn("provider_credentials", response.json())
            for secret in ("sample-user", "old-pass", "new-pass", "other-token"):
                self.assertNotIn(secret, response.text)
            return response.json()["provider_credentials_configured"]

        with patch.object(main, "reset_automation_retry_backoff"), patch.object(main, "logger"):
            flags = check_response(client.put("/api/settings", json={"provider_credentials": values}))
            self.assertEqual({"first": {"username": True, "password": True}, "second": {"token": True}}, flags)
            self.assertEqual(flags, check_response(client.get("/api/settings")))
            check_response(client.put("/api/settings", json={"delay_between_downloads": 2}))
            check_response(client.put("/api/settings", json={"provider_credentials": {}}))
            self.assertEqual(values, main.settings_manager.get().provider_credentials)
            check_response(client.put("/api/settings", json={
                "provider_credentials": {"First": {"password": "new-pass"}},
            }))
            self.assertEqual({"username": "sample-user", "password": "new-pass"},
                             main.settings_manager.get().provider_credentials["first"])
            flags = check_response(client.put("/api/settings", json={
                "clear_provider_credentials": ["FIRST", "second"],
                "provider_credentials": {"first": {"username": "sample-user"}},
            }))
            self.assertEqual({"first": {"username": True}}, flags)
            self.assertEqual({"first": {"username": "sample-user"}},
                             SettingsManager(self.root / "settings.json").get().provider_credentials)

    def test_invalid_settings_never_echo_credentials(self):
        for prefix in ("", "/subtitles"):
            with self.subTest(prefix=prefix):
                client = TestClient(main.app, root_path=prefix)
                rejected = client.put(f"{prefix}/api/settings", json={
                    "provider_credentials": {"first": {"password": ["bad-pass"]}},
                })
                self.assertEqual(422, rejected.status_code)
                self.assertNotIn("bad-pass", rejected.text)

    def test_settings_write_failure_returns_503_and_status_stays_healthy(self):
        client = TestClient(main.app)
        with patch("backend.storage.os.replace", side_effect=OSError("replace failed")):
            response = client.put("/api/settings", json={"delay_between_downloads": 2.0})
        self.assertEqual(503, response.status_code)
        self.assertIn("last durable state was preserved", response.json()["detail"])
        status = client.get("/api/status")
        self.assertEqual(200, status.status_code)
        self.assertEqual([], status.json()["storage_errors"])
        self.assertEqual("settings", status.json()["storage_write_errors"][0]["store"])

        response = client.put("/api/settings", json={"delay_between_downloads": 2.0})
        self.assertEqual(200, response.status_code)
        self.assertEqual([], client.get("/api/status").json()["storage_write_errors"])
        self.assertEqual(2.0, main.settings_manager.get().delay_between_downloads)

    def test_corrupt_automation_state_blocks_trigger_and_scan_before_work(self):
        automation_path = self.root / "automation_state.json"
        automation_path.write_text("{broken", encoding="utf-8")
        main.AUTOMATION_STATE_PATH = automation_path
        main.automation_state_storage_error = None
        main.storage_diagnostics_initialized = False

        with self.assertRaises(HTTPException) as error:
            asyncio.run(main.trigger_automation_scan(main.BackgroundTasks()))
        self.assertEqual(503, error.exception.status_code)
        response = TestClient(main.app).post("/api/automation/scan/trigger")
        self.assertEqual(503, response.status_code)

        with self.assertRaises(StorageUnavailableError) as worker_error:
            main.execute_scan_job([], batch_size=1, remove_missing=False)
        self.assertIn("automation: the persisted JSON is corrupt", worker_error.exception.reason)
        self.assertFalse(main.automation_runtime_state.get("scan_running"))

    def test_failed_automation_save_keeps_durable_state_for_retry(self):
        automation_path = self.root / "automation_state.json"
        durable = {"version": 1, "download_cursor": 12, "priority_paths": ["old"], "updated_at": None}
        automation_path.write_text(json.dumps(durable), encoding="utf-8")
        main.AUTOMATION_STATE_PATH = automation_path
        main.automation_state_storage_error = None
        main.automation_state_durable_snapshot = main.default_automation_state()
        loaded = main.load_automation_state()
        self.assertEqual(12, loaded["download_cursor"])

        with patch("backend.storage.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(StorageUnavailableError):
                main.save_automation_state({"download_cursor": 12, "priority_paths": ["old", "new"]})

        self.assertEqual(durable, json.loads(automation_path.read_text(encoding="utf-8")))
        self.assertEqual(12, main.load_automation_state()["download_cursor"])
        main.enqueue_priority_paths(["new"])
        retried = main.load_automation_state()
        self.assertEqual(12, retried["download_cursor"])
        self.assertEqual(["new", "old"], retried["priority_paths"])

    def test_scan_storage_failure_clears_running_status_before_propagating(self):
        main.scan_status.update({"running": False, "stage": None, "error": None, "job_id": "sync-test"})
        scan_path = str(self.root)
        media_path = str(self.root / "new.mkv")
        main.settings_manager.update(media_root=scan_path)
        scan_result = {
            "success": True,
            "files": [{"path": media_path, "title": "new"}],
            "completed_scan_paths": [scan_path],
            "incomplete_scan_paths": [],
            "count": 1,
            "candidate_count": 1,
            "error_count": 0,
        }
        with patch("backend.main.run_scan_script", return_value=scan_result) as scan_mock:
            with patch(
                "backend.main.update_library_batch_preserving_bad_sync",
                side_effect=StorageUnavailableError("library", "the persisted JSON could not be saved"),
            ):
                with self.assertRaises(StorageUnavailableError):
                    main.execute_scan_job([scan_path], batch_size=1, remove_missing=False)

        self.assertTrue(scan_mock.called)
        self.assertFalse(main.scan_status["running"])
        self.assertEqual("error", main.scan_status["stage"])
        self.assertEqual("the persisted JSON could not be saved", main.scan_status["error"])

    def test_background_automation_scan_cleans_status_after_storage_failure(self):
        scan_path = str(self.root)
        media_path = str(self.root / "new.mkv")
        main.settings_manager.update(media_root=scan_path, scan_paths=[{"path": scan_path, "enabled": True}])
        main.scan_status.update({"running": False, "stage": None, "error": None, "job_id": None})
        scan_result = {
            "success": True,
            "files": [{"path": media_path, "title": "new"}],
            "completed_scan_paths": [scan_path],
            "incomplete_scan_paths": [],
            "count": 1,
            "candidate_count": 1,
            "error_count": 0,
        }
        with patch("backend.main.run_scan_script", return_value=scan_result) as scan_mock:
            with patch(
                "backend.main.update_library_batch_preserving_bad_sync",
                side_effect=StorageUnavailableError("library", "the persisted JSON could not be saved"),
            ):
                with self.assertRaises(StorageUnavailableError):
                    main.run_automation_scan()

        self.assertTrue(scan_mock.called)
        self.assertFalse(main.scan_status["running"])
        self.assertEqual("error", main.scan_status["stage"])
        self.assertFalse(main.automation_scan_status["running"])

    def test_automation_and_provider_schema_errors_are_latched_without_reset(self):
        automation_path = self.root / "automation_state.json"
        retry_path = self.root / "automation_retry_state.json"
        provider_path = self.root / "provider_runtime_stats.json"
        automation_path.write_text("[]", encoding="utf-8")
        retry_path.write_text(json.dumps({"items": []}), encoding="utf-8")
        provider_path.write_text(json.dumps({"providers": []}), encoding="utf-8")
        main.AUTOMATION_STATE_PATH = automation_path
        main.AUTOMATION_RETRY_STATE_PATH = retry_path
        main.PROVIDER_RUNTIME_STATE_PATH = provider_path
        main.automation_state_storage_error = None
        main.automation_retry_storage_error = None
        main.provider_runtime_storage_error = None

        main.load_automation_state()
        main.load_automation_retry_state()
        main.load_provider_runtime_state_from_disk()

        self.assertEqual("[]", automation_path.read_text(encoding="utf-8"))
        self.assertEqual({"items": []}, json.loads(retry_path.read_text(encoding="utf-8")))
        self.assertEqual({"providers": []}, json.loads(provider_path.read_text(encoding="utf-8")))
        stores = {entry["store"] for entry in main.collect_storage_diagnostics()}
        self.assertTrue({"automation", "automation_retry", "provider_runtime"}.issubset(stores))

    def test_nested_retry_schema_is_rejected_before_normalization(self):
        retry_path = self.root / "automation_retry_state.json"
        payload = {"items": {"x": {"path": "x", "languages": "bad"}}}
        raw = json.dumps(payload)
        retry_path.write_text(raw, encoding="utf-8")
        main.AUTOMATION_RETRY_STATE_PATH = retry_path
        main.automation_retry_storage_error = None

        loaded = main.load_automation_retry_state()
        self.assertEqual({}, loaded["items"])
        self.assertIsNotNone(main.automation_retry_storage_error)
        self.assertEqual(raw, retry_path.read_text(encoding="utf-8"))
        self.assertEqual("the persisted JSON has an invalid schema", main.automation_retry_storage_error.reason)

    def test_download_results_checkpoint_history_and_backoff_with_atomic_rollback(self):
        main.AUTOMATION_RETRY_STATE_PATH = self.root / "retry.json"
        main.automation_retry_state.clear()
        main.automation_retry_state.update(main.default_automation_retry_state())
        main.automation_retry_durable_snapshot = copy.deepcopy(main.automation_retry_state)
        self.original["automation_retry_revision"] = main.automation_retry_revision
        self.addCleanup(setattr, main.automation_retry_store, "path", main.automation_retry_store.path)
        paths = [str(self.root / f"{index}.mkv") for index in range(3)]
        results = [dict(path=p, status="no_result", requested_languages=["en"]) for p in paths]
        results[1].update(status="success", languages=["en"], details=[
            {"path": paths[1] + ".en.srt", "language": "en", "provider": "fixture"}])

        def checkpoint():
            main.update_retry_state_from_group_results(
                mode="auto", batch_id="batch", requested_languages=["en"],
                group_results=[{"results": results}], apply_backoff=True)

        store = main.automation_retry_store
        with patch.object(store, "atomic_write", wraps=store.atomic_write) as write:
            checkpoint()
            self.assertEqual(1, write.call_count)
        before = copy.deepcopy(main.automation_retry_state)
        before_bytes = main.AUTOMATION_RETRY_STATE_PATH.read_bytes()
        for index, path in enumerate(paths):
            item = before["items"][main.normalize_fs_path(path)]
            self.assertEqual("batch", item["last_download"]["batch_id"])
            self.assertEqual(0 if index == 1 else 1, item["languages"]["en"]["attempt_count"])
            self.assertEqual(index == 1, bool(item["subtitle_provenance"]))
        with patch.object(store, "atomic_write", side_effect=StorageUnavailableError(
                "automation_retry", "interrupted", operation="write")):
            with self.assertRaises(StorageUnavailableError):
                checkpoint()
        self.assertEqual(before, main.automation_retry_state)
        self.assertEqual(before_bytes, main.AUTOMATION_RETRY_STATE_PATH.read_bytes())
        results[-1]["total_seconds"] = "invalid"
        with self.assertRaises(ValueError):
            checkpoint()
        self.assertEqual(before, main.automation_retry_state)

    def test_retry_write_failure_is_latched_and_reported_by_status(self):
        retry_path = self.root / "automation_retry_state.json"
        main.AUTOMATION_RETRY_STATE_PATH = retry_path
        main.automation_retry_storage_error = None
        main.automation_retry_state.clear()
        main.automation_retry_state.update(main.default_automation_retry_state())
        main.automation_retry_durable_snapshot = main.default_automation_retry_state()
        failure = StorageUnavailableError("automation_retry", "the persisted JSON could not be saved", retry_path)

        with patch.object(main.automation_retry_store, "atomic_write", side_effect=failure):
            with self.assertRaises(StorageUnavailableError):
                main.save_automation_retry_state_locked()

        self.assertIs(failure, main.automation_retry_storage_error)
        main.storage_diagnostics_initialized = False
        diagnostics = main.collect_storage_diagnostics()
        self.assertIn(
            {"store": "automation_retry", "error": "the persisted JSON could not be saved"},
            diagnostics,
        )


if __name__ == "__main__":
    unittest.main()
