import copy
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from backend.settings import AppSettings
from execution.subtitle_worklist import query_worklist_rows, worklist_target_id


class Stage3BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "cache")
        root = Path(self.temp_dir.name)
        self.settings = AppSettings(path_mode="portable", media_root=str(root), languages=["en", "sl"])
        self.media = [
            {
                "path": str(root / "A.mkv"),
                "display_name": "A",
                "type": "movie",
                "year": 2026,
                "subtitle_languages": [],
                "embedded_subtitle_languages": [],
                "subtitles": [],
            },
            {
                "path": str(root / "B.mkv"),
                "display_name": "B",
                "type": "movie",
                "year": 2026,
                "subtitle_languages": ["en"],
                "embedded_subtitle_languages": [],
                "subtitles": [{"path": str(root / "B.en.srt"), "language": "en", "source": "local"}],
            },
        ]
        self.original = {
            "settings_manager": main.settings_manager,
            "library_manager": main.library_manager,
            "ignored_manager": main.ignored_manager,
            "automation_retry_state": copy.deepcopy(main.automation_retry_state),
            "automation_retry_durable_snapshot": copy.deepcopy(main.automation_retry_durable_snapshot),
            "runtime_admission_state": copy.deepcopy(main.runtime_admission_state),
            "storage_diagnostics_initialized": main.storage_diagnostics_initialized,
            "automation_retry_storage_error": main.automation_retry_storage_error,
            "provider_runtime_storage_error": main.provider_runtime_storage_error,
            "scan_status": copy.deepcopy(main.scan_status),
        }
        main.settings_manager = type("Settings", (), {"get": lambda _self: self.settings, "storage_status": lambda _self: {"available": True}})()
        main.library_manager = type("Library", (), {
            "get_all": lambda _self: self.media,
            "get_by_path": lambda _self, path: next((row for row in self.media if row["path"] == path), None),
            "remove_missing": lambda _self, *_args, **_kwargs: None,
            "storage_status": lambda _self: {"available": True},
        })()
        main.ignored_manager = type("Ignored", (), {
            "is_ignored": lambda _self, _path: False,
            "get_all_paths": lambda _self: [],
            "storage_status": lambda _self: {"available": True},
        })()
        self.revisions = {"library": 1, "ignored": 1, "settings": 1}
        for name in self.revisions:
            getattr(main, name + "_manager").revision = lambda name=name: self.revisions[name]
        self.original["automation_retry_revision"] = main.automation_retry_revision
        self.original["_worklist_cache"] = main._worklist_cache
        main._worklist_cache = None
        main.automation_retry_state.clear()
        main.automation_retry_state.update({"version": 3, "items": {}, "retained_inventory": {}, "pending_library_repairs": {}, "updated_at": None})
        main.automation_retry_durable_snapshot = copy.deepcopy(main.automation_retry_state)
        main.runtime_admission_state.update(owner=None, reason=None)
        main.storage_diagnostics_initialized = True
        main.automation_retry_storage_error = None
        main.provider_runtime_storage_error = None
        self.client = TestClient(main.app)

    def tearDown(self):
        for name, value in self.original.items():
            if name == "automation_retry_state":
                main.automation_retry_state.clear()
                main.automation_retry_state.update(value)
            elif name == "runtime_admission_state":
                main.runtime_admission_state.update(value)
            elif name == "scan_status":
                main.scan_status.clear()
                main.scan_status.update(value)
            else:
                setattr(main, name, value)
        self.temp_dir.cleanup()

    def test_query_facets_count_targets_and_keep_null_dates_last(self):
        rows = [
            {"target_id": "a", "media_display_name": "Beta", "media_path": "/b", "language": "en", "kind": "missing", "status": "eligible", "media_type": "movie", "_last_attempt_ts": None},
            {"target_id": "b", "media_display_name": "Alpha", "media_path": "/a", "language": "sl", "kind": "missing", "status": "retired", "media_type": "movie", "_last_attempt_ts": 3},
        ]
        result = query_worklist_rows(rows, desired_languages=["en", "sl"], sort="last_attempt")
        self.assertEqual(2, result["total"])
        self.assertEqual(["b", "a"], [item["target_id"] for item in result["items"]])
        self.assertEqual({"en": 1, "sl": 1}, result["facets"]["language"])
        self.assertEqual(2, result["facets"]["kind"]["missing"])

    def test_get_worklist_is_per_language_and_adds_upgrade_only_when_enabled(self):
        response = self.client.get("/api/subtitles/worklist")
        self.assertEqual(200, response.status_code)
        self.assertEqual(3, response.json()["total"])
        path = str(Path(self.temp_dir.name) / "B.mkv")
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path,
            "languages": {},
            "last_download": None,
            "subtitle_provenance": {
                main.normalize_fs_path(str(Path(self.temp_dir.name) / "B.en.srt")): {
                    "language": "en", "score_raw": 10, "score_percent": None,
                }
            },
        }
        before = copy.deepcopy(main.automation_retry_state)
        main.automation_retry_revision += 1
        upgraded = self.client.get("/api/subtitles/worklist?include_upgrades=true")
        self.assertEqual(4, upgraded.json()["total"])
        upgrade = next(item for item in upgraded.json()["items"] if item["kind"] == "upgrade")
        self.assertEqual("upgrade_score_percent_unknown", upgrade["reason"])
        self.assertEqual(before, main.automation_retry_state)

    def test_language_upgrade_limit_overrides_global_only_when_set(self):
        media = self.media[1]
        path = media["subtitles"][0]["path"]
        main.automation_retry_state["items"][main.normalize_fs_path(media["path"])] = {
            "path": media["path"], "subtitle_provenance": {
                main.normalize_fs_path(path): {"language": "en", "score_raw": 110, "score_percent": 70}
            },
        }
        for policy, expected in (({}, 4), ({"en": {"upgrade_until_score_percent": 70}}, 3),
                                 ({"sl": {"upgrade_until_score_percent": 65}}, 4)):
            self.settings = AppSettings(languages=["en", "sl"], language_policies=policy)
            self.revisions["settings"] += 1
            self.assertEqual(expected, main.get_subtitle_worklist(include_upgrades=True)["total"])

    def test_worklist_pages_share_projection_until_a_source_changes(self):
        with patch.object(main.library_manager, "get_all", return_value=self.media) as read:
            first = main.get_subtitle_worklist(limit=1)
            second = main.get_subtitle_worklist(offset=1, limit=1)
            filtered = main.get_subtitle_worklist(q="B.mkv", include_upgrades=True, sort="last_attempt")
            self.assertNotEqual(first["items"][0]["target_id"], second["items"][0]["target_id"])
            self.assertEqual(1, filtered["total"])
            self.assertEqual(1, read.call_count)
            self.media[0]["subtitle_languages"] = ["en"]
            self.revisions["library"] += 1
            self.assertEqual(2, main.get_subtitle_worklist()["total"])
            main.ignored_manager.is_ignored = lambda path: path == self.media[1]["path"]
            self.revisions["ignored"] += 1
            self.assertEqual(1, main.get_subtitle_worklist()["total"])
            self.settings.languages = ["en"]
            self.revisions["settings"] += 1
            self.assertEqual(0, main.get_subtitle_worklist()["total"])
            self.assertEqual(4, read.call_count)

    def test_worklist_never_publishes_a_projection_changed_during_build(self):
        def concurrent_update():
            self.revisions["library"] += 1
            return self.media

        with patch.object(main.library_manager, "get_all", side_effect=concurrent_update):
            main.get_subtitle_worklist()
        self.assertIsNone(main._worklist_cache)
        self.media.clear()
        self.assertEqual(0, main.get_subtitle_worklist()["total"])

    def test_worklist_does_not_mix_updated_settings_with_old_targets(self):
        main.get_subtitle_worklist()

        def settings_changed_during_read():
            self.settings.languages = ["en"]
            self.revisions["settings"] += 1
            return self.settings

        with patch.object(main.settings_manager, "get", side_effect=settings_changed_during_read):
            page = main.get_subtitle_worklist()
        self.assertEqual(["en"], page["desired_languages"])
        self.assertEqual(["en"], [row["language"] for row in page["items"]])

    def test_retry_revision_refreshes_effective_identity_without_changing_library(self):
        self.assertEqual(0, main.get_subtitle_worklist(q="Corrected")["total"])
        key = main.normalize_fs_path(self.media[0]["path"])
        main.automation_retry_state["items"][key] = {
            "search_overrides": {
                "version": 1, "revision": 1, "updated_at": None,
                "values": {"type": "movie", "title": "Corrected", "year": 2020},
            },
        }
        main.automation_retry_revision += 1
        page = main.get_subtitle_worklist(q="Corrected")
        self.assertEqual(2, page["total"])
        self.assertTrue(page["items"][0]["has_search_override"])
        self.assertEqual(2020, page["items"][0]["age_policy"]["release_year"])
        self.assertEqual("A", self.media[0]["display_name"])

    def test_worklist_live_fields_and_backoff_retirement_and_year_transitions(self):
        now = datetime(2026, 12, 31, 12).timestamp()
        self.settings.automation_download_release_max_age_years = 1
        self.media[0].update(year=2025, modified_time=now - 86400)
        path = self.media[0]["path"]
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path, "first_seen_at": datetime.fromtimestamp(now - 30 * 86400 + 600).isoformat(),
            "languages": {"en": {"next_eligible_at": now + 300, "attempt_count": 8, "last_result": "failed"}},
        }

        def rows(at):
            with patch.object(main.time, "time", return_value=at):
                result = main.get_subtitle_worklist(q="A.mkv", sort="next_eligible")
            return {row["language"]: row for row in result["items"]}

        with patch.object(main.library_manager, "get_all", return_value=self.media) as read:
            self.assertEqual("blocked_backoff", rows(now)["en"]["status"])
            with patch.object(main, "_runtime_operation_reason_locked", return_value="scan"):
                item = rows(now + 100)["sl"]
                self.assertFalse(item["can_download"])
                self.assertEqual(main.to_iso_from_unix_ts(now + 100), item["next_eligible_at"])
                self.assertEqual(1.001, item["age_policy"]["file_age_days"])
            self.assertTrue(rows(now + 200)["sl"]["can_download"])
            self.assertEqual(1, read.call_count)
            self.assertEqual("eligible", rows(now + 300)["en"]["status"])
            self.assertEqual("retired", rows(now + 600)["en"]["status"])
            self.assertEqual("blocked_age", rows(now + 43200)["sl"]["status"])
            self.assertEqual("blocked_backoff", rows(now)["en"]["status"])
            self.assertEqual(5, read.call_count)

    def test_worklist_refreshes_file_evidence_and_cooldowns_on_cache_hit(self):
        path = self.media[1]["path"]
        subtitle = Path(self.media[1]["subtitles"][0]["path"])
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path, "subtitle_provenance": {
                main.normalize_fs_path(str(subtitle)): {"language": "en", "score_raw": 10, "score_percent": 20}
            }
        }
        with patch.object(main.library_manager, "get_all", return_value=self.media) as read:
            response = main.get_subtitle_worklist(include_upgrades=True, q="B.mkv", language="en")
            self.assertFalse(response["items"][0]["current_subtitles"][0]["subtitle_exists"])
            subtitle.touch()
            cooldown = [{"provider": "example", "remaining_seconds": 10}]
            with patch.object(main, "_worklist_cooldowns", return_value=cooldown):
                response = main.get_subtitle_worklist(include_upgrades=True, q="B.mkv", language="en")
            self.assertEqual(cooldown, response["provider_cooldowns"])
            self.assertTrue(response["items"][0]["current_subtitles"][0]["subtitle_exists"])
            self.assertEqual(1, read.call_count)

    def test_selected_download_sends_exact_media_language_pairs(self):
        items = self.client.get("/api/subtitles/worklist").json()["items"]
        selected = [
            next(item for item in items if item["media_display_name"] == "A" and item["language"] == "en"),
            next(item for item in items if item["media_display_name"] == "B" and item["language"] == "sl"),
        ]
        configs = []

        def worker(config):
            configs.append(config)
            return {"success": True, "processed": len(config["paths"]), "successful": len(config["paths"]), "partial": 0, "failed": 0, "results": [], "provider_summary": {}, "provider_timing_summary": {}, "elapsed_seconds": 0.0}

        with patch.object(main, "run_download_script", side_effect=worker), patch.object(main, "run_scan_script", return_value={"success": True, "files": []}):
            response = self.client.post("/api/subtitles/worklist/download", json={"target_ids": [item["target_id"] for item in selected]})
        self.assertEqual(200, response.status_code)
        self.assertEqual({("en", str(Path(self.temp_dir.name) / "A.mkv")), ("sl", str(Path(self.temp_dir.name) / "B.mkv"))}, {
            (tuple(config["languages"])[0], config["paths"][0]) for config in configs
        })
        self.assertEqual([item["target_id"] for item in selected], response.json()["worklist"]["submitted_target_ids"])

    def test_reset_retry_preserves_history_and_unrelated_language(self):
        path = str(Path(self.temp_dir.name) / "A.mkv")
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path,
            "languages": {
                "en": {"attempt_count": 3, "next_eligible_at": 9.0, "last_result": "failed", "last_attempt_at": "2026-09-22T09:00:00", "retired_at": "2026-09-22T09:00:00", "retire_reason": "min_age_and_attempts"},
                "sl": {"attempt_count": 2, "next_eligible_at": 8.0, "last_result": "missing"},
            },
            "last_download": {"timestamp": "2026-09-22T10:00:00", "requested_languages": ["en"]},
            "subtitle_provenance": {},
        }
        item = next(item for item in self.client.get("/api/subtitles/worklist").json()["items"] if item["media_display_name"] == "A" and item["language"] == "en")
        with patch.object(main, "save_automation_retry_state_locked"):
            response = self.client.post("/api/subtitles/worklist/reset-retry", json={"target_ids": [item["target_id"]]})
        self.assertEqual(200, response.status_code)
        state = main.automation_retry_state["items"][main.normalize_fs_path(path)]["languages"]
        self.assertEqual(0, state["en"]["attempt_count"])
        self.assertEqual("2026-09-22T09:00:00", state["en"]["last_attempt_at"])
        self.assertEqual(2, state["sl"]["attempt_count"])

    def test_download_rejects_target_changed_after_admission_before_worker(self):
        item = next(item for item in self.client.get("/api/subtitles/worklist").json()["items"] if item["media_display_name"] == "A" and item["language"] == "en")
        original_admit = main._try_start_manual_download

        def admit_then_ignore(batch_id):
            admitted = original_admit(batch_id)
            main.ignored_manager.is_ignored = lambda _path: True
            return admitted

        with patch.object(main, "_try_start_manual_download", side_effect=admit_then_ignore), patch.object(main, "run_download_script") as worker:
            response = self.client.post("/api/subtitles/worklist/download", json={"target_ids": [item["target_id"]]})
        self.assertEqual(409, response.status_code)
        self.assertEqual("selection_stale", response.json()["code"])
        self.assertEqual("target_changed", response.json()["targets"][0]["reason"])
        worker.assert_not_called()
        self.assertIsNone(main.runtime_admission_state["owner"])

    def test_cancelled_worklist_group_has_no_submitted_targets(self):
        items = self.client.get("/api/subtitles/worklist").json()["items"]
        selected = [
            next(item for item in items if item["media_display_name"] == "A" and item["language"] == "en"),
            next(item for item in items if item["media_display_name"] == "B" and item["language"] == "sl"),
        ]
        with patch.object(main, "_is_manual_download_stop_requested", return_value=True), patch.object(main, "run_download_script") as worker:
            response = self.client.post("/api/subtitles/worklist/download", json={"target_ids": [item["target_id"] for item in selected]})
        self.assertEqual(200, response.status_code)
        self.assertEqual([], response.json()["worklist"]["submitted_target_ids"])
        self.assertEqual({"cancelled"}, {item["reason"] for item in response.json()["worklist"]["skipped_targets"]})
        worker.assert_not_called()

    def test_nested_automation_rescan_keeps_outer_download_admission(self):
        main.runtime_admission_state.update(owner="download", reason="automation_download_running")
        scan_result = {
            "success": True,
            "files": [],
            "count": 0,
            "candidate_count": 0,
            "error_count": 0,
            "completed_scan_paths": [],
            "incomplete_scan_paths": [],
            "cancelled": False,
        }
        with patch.object(main, "run_scan_script", return_value=scan_result) as scanner, patch.object(main, "update_library_batch_preserving_bad_sync"):
            result = main.execute_scan_job(
                [self.settings.media_root],
                batch_size=1,
                remove_missing=False,
                force_refresh_metadata=True,
                activity_mode="auto",
                admission_reserved=True,
                admission_owner="download",
            )
        self.assertTrue(result["success"])
        scanner.assert_called_once()
        self.assertEqual("download", main.runtime_admission_state["owner"])

    def test_reset_save_failure_restores_durable_snapshot(self):
        path = str(Path(self.temp_dir.name) / "A.mkv")
        durable = {
            "version": 3,
            "items": {
                main.normalize_fs_path(path): {
                    "path": path,
                    "languages": {"en": {"attempt_count": 1, "next_eligible_at": 4.0, "last_result": "failed"}},
                }
            },
            "retained_inventory": {},
            "pending_library_repairs": {},
            "updated_at": "durable",
        }
        main.automation_retry_durable_snapshot = copy.deepcopy(durable)
        main.automation_retry_state.clear()
        main.automation_retry_state.update(copy.deepcopy(durable))
        main.automation_retry_state["items"][main.normalize_fs_path(path)]["languages"]["en"]["attempt_count"] = 3
        item = next(item for item in self.client.get("/api/subtitles/worklist").json()["items"] if item["media_display_name"] == "A" and item["language"] == "en")
        failure = main.StorageUnavailableError("automation_retry", "write failed", operation="write")
        with patch.object(main, "save_automation_retry_state_locked", side_effect=failure):
            response = self.client.post("/api/subtitles/worklist/reset-retry", json={"target_ids": [item["target_id"]]})
        self.assertEqual(503, response.status_code)
        self.assertEqual(durable, main.automation_retry_state)

    def test_upgrade_reason_uses_qualifying_unknown_score_evidence(self):
        root = Path(self.temp_dir.name)
        media = self.media[1]
        media["subtitles"].append({"path": str(root / "B.en.alt.srt"), "language": "en", "source": "external"})
        path = str(root / "B.mkv")
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path,
            "languages": {},
            "last_download": None,
            "subtitle_provenance": {
                main.normalize_fs_path(str(root / "B.en.srt")): {"language": "en", "score_raw": 90, "score_percent": 90},
                main.normalize_fs_path(str(root / "B.en.alt.srt")): {"language": "en", "score_raw": 80, "score_percent": None},
            },
        }
        response = self.client.get("/api/subtitles/worklist?include_upgrades=true")
        self.assertEqual(200, response.status_code)
        upgrade = next(item for item in response.json()["items"] if item["media_display_name"] == "B" and item["kind"] == "upgrade")
        self.assertEqual("upgrade_score_percent_unknown", upgrade["reason"])

    def test_upgrade_threshold_equality_is_not_an_upgrade_candidate(self):
        root = Path(self.temp_dir.name)
        path = str(root / "B.mkv")
        main.automation_retry_state["items"][main.normalize_fs_path(path)] = {
            "path": path,
            "languages": {},
            "last_download": None,
            "subtitle_provenance": {
                main.normalize_fs_path(str(root / "B.en.srt")): {
                    "language": "en", "score_raw": 80, "score_percent": 80,
                }
            },
        }
        response = self.client.get("/api/subtitles/worklist?include_upgrades=true")
        self.assertEqual(200, response.status_code)
        self.assertFalse(any(item["media_display_name"] == "B" and item["kind"] == "upgrade" for item in response.json()["items"]))

    def test_conflict_busy_returns_worklist_busy_and_keeps_reservation(self):
        main.runtime_admission_state.update(owner="manual", reason="manual_download_running")
        response = self.client.post(
            "/api/download/conflicts/resolve",
            json={"session_id": "retained-session", "accepted_conflict_ids": []},
        )
        self.assertEqual(409, response.status_code)
        self.assertEqual("worklist_busy", response.json()["code"])
        self.assertEqual("manual", main.runtime_admission_state["owner"])

    def test_ignored_mutation_rejects_active_download_admission(self):
        main.runtime_admission_state.update(owner="manual", reason="manual_download_running")
        response = self.client.post("/api/ignored", json={"path": str(Path(self.temp_dir.name) / "A.mkv")})
        self.assertEqual(409, response.status_code)
        self.assertEqual("manual", main.runtime_admission_state["owner"])

    def test_candidate_choice_is_opaque_scoped_expires_and_rechecks_media(self):
        path = self.media[0]["path"]
        Path(path).write_bytes(b"fixture")
        route = "/api/subtitles/candidates"
        provider = self.settings.providers[0]
        record = {"language": "sl", "identifier": "private-provider-id", "provider": provider}
        with patch.object(main, "_candidate_choices", {}), patch.object(main, "run_download_script") as run:
            run.return_value = {"success": True, "outcome": "matches", "candidates": [record]}
            response = self.client.post(route, json={"path": path})
            self.assertEqual(200, response.status_code, response.text)
            self.assertNotIn("private-provider-id", response.text)
            self.assertEqual("search_only", run.call_args.args[0]["action"])
            token = response.json()["candidates"][0]["token"]
            choice = {"path": path, "token": token, "action": "preview"}
            run.return_value = {"results": [{"preview": "Sample"}]}
            preview = self.client.post(route + "/choose", json=choice)
            self.assertEqual("Sample", preview.json()["candidate"])
            config = run.call_args.args[0]
            self.assertEqual([provider], config["providers"])
            self.assertEqual(["sl"], config["languages"])
            self.assertTrue(config["preview_only"])
            self.assertEqual([provider, "private-provider-id"], config["selected_candidate"])
            choice["action"] = "download"
            with patch.object(main, "_execute_manual_download_groups", return_value={"success": True}) as submit:
                self.assertEqual(200, self.client.post(route + "/choose", json=choice).status_code)
                self.assertEqual([provider, "private-provider-id"], submit.call_args.kwargs["selected_candidate"])
                self.assertEqual({("sl",): [path]}, submit.call_args.kwargs["grouped"])
                self.assertEqual(409, self.client.post(route + "/choose", json={**choice, "path": self.media[1]["path"]}).status_code)
                self.revisions["settings"] += 1
                self.assertEqual(409, self.client.post(route + "/choose", json=choice).status_code)
                self.revisions["settings"] -= 1
                Path(path).write_bytes(b"replaced over network")
                self.assertEqual(409, self.client.post(route + "/choose", json=choice).status_code)
                main._candidate_choices[token]["expires"] = 0
                self.assertEqual(409, self.client.post(route + "/choose", json=choice).status_code)
                submit.assert_called_once()

    def test_bad_sync_history_is_bounded_scoped_and_explicitly_cleared(self):
        path = self.media[1]["path"]
        subtitle = self.media[1]["subtitles"][0]["path"]
        payload = {"video_path": path, "subtitle_path": subtitle, "bad_sync": True}
        with patch.object(main, "AUTOMATION_RETRY_STATE_PATH", Path(self.temp_dir.name) / "retry.json"), \
                patch.object(main.SubtitleFileOperations, "set_bad_sync", return_value=True):
            for number in range(22):
                Path(subtitle).write_text(f"Subtitle {number}", encoding="utf-8")
                result = self.client.post("/api/subtitles/bad-sync", json=payload)
                self.assertTrue(result.json()["remembered"])
            self.client.post("/api/subtitles/bad-sync", json={**payload, "bad_sync": False})
            item = main.load_automation_retry_state()["items"][main.normalize_fs_path(path)]
            history = item["rejected_subtitles"]["en"]
            self.assertEqual(20, len(history))
            self.assertEqual(main.subtitle_file_fingerprint(subtitle, "en"), history[0])
            config = main.build_download_config([path], ["en"], self.settings)
            self.assertEqual({path: {"en": history}}, config["blocked_fingerprints_by_path"])
            for language, count in (("sl", 0), ("en", 20), ("en", 0)):
                result = self.client.post("/api/subtitles/rejections/clear", json={"video_path": path, "language": language})
                self.assertEqual(count, result.json()["cleared"])
            self.assertFalse(main.build_download_config([path], ["en"], self.settings)["blocked_fingerprints_by_path"])

    def test_bad_sync_metadata_rejects_active_download_admission(self):
        main.runtime_admission_state.update(owner="download", reason="automation_download_running")
        response = self.client.post(
            "/api/subtitles/bad-sync",
            json={
                "video_path": str(Path(self.temp_dir.name) / "B.mkv"),
                "subtitle_path": str(Path(self.temp_dir.name) / "B.en.srt"),
                "bad_sync": True,
            },
        )
        self.assertEqual(409, response.status_code)
        self.assertEqual("download", main.runtime_admission_state["owner"])

    def test_unreserved_scan_startup_error_cannot_release_existing_scan_owner(self):
        main.runtime_admission_state.update(owner="scan", reason="scan_running")
        with patch.object(main, "ensure_storage_ready", side_effect=RuntimeError("startup failed")):
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                main.execute_scan_job([self.settings.media_root], batch_size=1, remove_missing=False)
        self.assertEqual({"owner": "scan", "reason": "scan_running"}, main.runtime_admission_state)

    def test_sync_scan_contention_has_no_queued_state_or_progress_side_effect(self):
        before_status = copy.deepcopy(main.scan_status)
        main.runtime_admission_state.update(owner="manual", reason="manual_download_running")
        with patch.object(main, "write_scan_progress") as progress:
            response = self.client.post("/api/scan", json={"paths": [self.settings.media_root]})
        self.assertEqual(409, response.status_code)
        self.assertEqual("worklist_busy", response.json()["code"])
        self.assertEqual(before_status, main.scan_status)
        progress.assert_not_called()
        self.assertEqual("manual", main.runtime_admission_state["owner"])

    def test_sync_scan_acquires_before_queue_and_releases_after_completion(self):
        scan_result = {
            "success": True,
            "files": [],
            "count": 0,
            "candidate_count": 0,
            "error_count": 0,
            "completed_scan_paths": [],
            "incomplete_scan_paths": [],
            "cancelled": False,
        }
        with patch.object(main, "run_scan_script", return_value=scan_result) as scanner, \
                patch.object(main, "write_scan_progress") as progress, \
                patch.object(main, "update_library_batch_preserving_bad_sync"):
            response = self.client.post("/api/scan", json={"paths": [self.settings.media_root]})
        self.assertEqual(200, response.status_code)
        scanner.assert_called_once()
        progress.assert_called_once()
        self.assertIsNone(main.runtime_admission_state["owner"])
        self.assertFalse(main.scan_status["running"])


if __name__ == "__main__":
    unittest.main()
