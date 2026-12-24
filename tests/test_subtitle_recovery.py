import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.support_runtime import configure_test_runtime

configure_test_runtime()

from fastapi.testclient import TestClient
from backend import main
from backend.library import LibraryManager
from backend.settings import SettingsManager
from execution import subtitle_recovery as recovery
from execution import subtitle_backups as backups


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=Path("cache").resolve())
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        self.video = str(root / "Movie.mkv")
        Path(self.video).write_bytes(b"fixture")
        self.target = root / "Movie.en.srt"
        self.stage = root / "new.srt"
        self.stage.write_bytes(b"new")
        self.enterContext(patch.dict(os.environ, CONFIG_DIR=str(root)))
        self.enterContext(patch.object(main.automation_retry_store, "path", root / "retry.json"))
        self.enterContext(patch.multiple(
            main, subtitle_recovery_failed=False, automation_retry_storage_error=None,
            MANUAL_CONFLICT_CACHE_PATH=root / "conflicts",
            runtime_admission_state={"owner": None, "reason": None},
            AUTOMATION_RETRY_STATE_PATH=root / "retry.json",
            automation_retry_state=main.default_automation_retry_state(),
            automation_retry_durable_snapshot=main.default_automation_retry_state(),
            settings_manager=SettingsManager(root / "settings.json"),
            library_manager=LibraryManager(root / "library.json"),
            storage_diagnostics_initialized=True,
        ))
        main.library_manager.update_file({"path": self.video, "subtitles": []})

        self.client = TestClient(main.app)

    def conflict(self):
        session_id = "a" * 16
        conflict_id = "b" * 16
        self.target.write_text("Old subtitle\n" * 40, encoding="utf-8-sig")
        stage = main.MANUAL_CONFLICT_CACHE_PATH / session_id / (conflict_id + ".sub")
        stage.parent.mkdir(parents=True)
        stage.write_text("<b>new</b>\n" + "x" * 9000, encoding="utf-8")
        main.create_manual_conflict_session([{
            "conflict_id": conflict_id, "video_path": self.video, "target_path": str(self.target),
            "language": "en", "provider": "example", "staged_file": str(stage),
        }], batch_id="test", session_id=session_id)
        return {"session_id": session_id, "conflict_id": conflict_id}

    def test_conflict_preview_is_bounded_and_only_for_live_session_files(self):
        ids = self.conflict()
        url = "/api/download/conflicts/preview"
        result = self.client.post(url, json=ids)
        self.assertEqual(200, result.status_code, result.text)
        data = result.json()
        self.assertEqual(["Old subtitle"] * 16, data["current"]["lines"])
        self.assertTrue(data["current"]["truncated"])
        self.assertEqual("<b>new</b>", data["candidate"]["lines"][0])
        self.assertTrue(data["candidate"]["truncated"])
        self.assertLessEqual(len("".join(data["candidate"]["lines"])), 8192)
        self.assertEqual(404, self.client.post(url, json=dict(ids, conflict_id="0" * 16)).status_code)
        self.assertEqual(422, self.client.post(url, json=dict(ids, session_id="../other")).status_code)
        self.assertEqual(422, self.client.post(url, json=dict(ids, path="other")).status_code)
        main.delete_manual_conflict_session(ids["session_id"])
        self.assertEqual(404, self.client.post(url, json=ids).status_code)

    def test_clipped_utf8_character_does_not_change_preview_encoding(self):
        heading = "Za\u010dnite"
        data = (heading + "\n").encode().ljust(8191, b"a") + "\u010d".encode()
        self.target.write_bytes(data)
        result = main._subtitle_operations_for_current_library().snippet(str(self.target))
        self.assertTrue(result["truncated"])
        self.assertEqual(heading, result["lines"][0])

    def test_duplicate_approvals_for_same_path_are_rejected_before_publication(self):
        ids = self.conflict()
        folder = main.MANUAL_CONFLICT_CACHE_PATH / ids["session_id"]
        other = "c" * 16
        staged = folder / (other + ".sub")
        staged.write_bytes(b"other")
        manifest = main.load_manual_conflict_session(ids["session_id"])
        first = manifest["conflicts"][0]
        duplicate = dict(first, conflict_id=other, staged_file=str(staged))
        main.create_manual_conflict_session([first, duplicate], batch_id="batch", session_id=ids["session_id"])
        response = self.client.post("/api/download/conflicts/resolve", json={
            "session_id": ids["session_id"], "accepted_conflict_ids": [ids["conflict_id"], other],
        })
        self.assertEqual(409, response.status_code)
        self.assertFalse(backups.listing())
        self.assertTrue(staged.exists())

    def test_edits_during_backup_cannot_be_overwritten_by_stale_approval(self):
        ids = self.conflict()
        save = backups.save
        def edit(*args, **kwargs):
            result = save(*args, **kwargs)
            self.target.write_bytes(b"new external edit")
            return result
        with patch.object(backups, "save", side_effect=edit):
            response = self.client.post("/api/download/conflicts/resolve", json={
                "session_id": ids["session_id"], "accepted_conflict_ids": [ids["conflict_id"]],
            })
        self.assertEqual(1, response.json()["failed_count"])
        self.assertEqual(b"new external edit", self.target.read_bytes())
        self.assertFalse(self.pending())

    def test_changed_subtitle_invalidates_preview_and_approval(self):
        ids = self.conflict()
        self.target.write_bytes(b"edited")
        self.assertEqual(409, self.client.post("/api/download/conflicts/preview", json=ids).status_code)
        response = self.client.post("/api/download/conflicts/resolve", json={
            "session_id": ids["session_id"], "accepted_conflict_ids": [ids["conflict_id"]],
        })
        self.assertEqual(409, response.status_code)
        self.assertEqual(b"edited", self.target.read_bytes())

    def test_selected_batch_honors_embedded_and_ignored_paths(self):
        embedded = str(self.root / "Embedded.mkv")
        ignored = str(self.root / "Ignored.mkv")
        main.library_manager.update_file({"path": embedded, "embedded_subtitle_languages": ["en"]})
        with patch.object(main.ignored_manager, "is_ignored", side_effect=lambda path: path == ignored), \
                patch.object(main, "_execute_manual_download_groups", return_value={"success": True}) as submit:
            response = self.client.post("/api/download", json={
                "paths": [self.video, embedded, ignored], "languages": ["en"],
            })
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual({("en",): [self.video]}, submit.call_args.kwargs["grouped"])

    def test_backup_api_limits_restore_to_known_ids_and_rejects_busy_operations(self):
        self.publish()
        main._recover_subtitles()
        response = self.client.request("DELETE", "/api/subtitles", json={
            "video_path": self.video, "subtitle_path": str(self.target), "language": "en",
        })
        self.assertEqual(200, response.status_code, response.text)
        self.assertFalse(self.target.exists())
        root = "/api/subtitles/backups"
        history = self.client.get(root).json()
        self.assertEqual(backups.MAX_COUNT, history["max_count"])
        self.assertEqual(backups.MAX_AGE_DAYS, history["max_age_days"])
        self.assertEqual(backups.REPLACE_EXISTING, history["replace_existing"])
        row, = history["backups"]
        self.assertNotIn("provenance", row)
        self.assertEqual("delete", row["operation"])
        self.assertEqual(str(self.target), row["original_path"])
        url = root + "/restore"
        payload = {"id": row["id"]}
        self.assertEqual(422, self.client.post(url, json=dict(payload, path="elsewhere")).status_code)
        self.assertEqual(422, self.client.post(url, json={"id": "../file"}).status_code)
        self.assertEqual(404, self.client.post(url, json={"id": "0"*32}).status_code)
        with patch.object(main, "runtime_admission_state", {"owner": "manual"}):
            self.assertEqual(409, self.client.post(url, json=payload).status_code)
        self.assertFalse(self.target.exists())
        result = self.client.post(url, json=payload)
        self.assertEqual(200, result.status_code, result.text)
        self.assertEqual(b"new", self.target.read_bytes())
        self.assertEqual(1, len(self.provenance()))

    def test_interrupted_restore_replays_content_metadata_and_provenance(self):
        self.publish()
        main._recover_subtitles()
        ops = main._subtitle_operations_for_current_library()
        ops.set_bad_sync(self.video, str(self.target), True)
        ops.delete_subtitle(self.video, str(self.target))
        token = backups.listing()[0]["id"]
        with backups.stage(token) as (row, staged):
            operation = recovery.restore_subtitle(row, staged, replace_existing=False, backup={})
        self.assertEqual([], self.subtitles())
        self.assertEqual(b"new", self.target.read_bytes())
        main._recover_subtitles()
        self.assertFalse(self.pending())
        self.assertTrue(self.subtitles()[0]["bad_sync"])
        restored = self.provenance()[main.normalize_fs_path(self.target)]
        self.assertEqual("fixture", restored["provider"])
        self.assertEqual(operation, restored["record_id"])

    def test_rename_restores_original_without_removing_renamed_copy(self):
        self.publish()
        main._recover_subtitles()
        new = self.root / "Movie.sl.srt"
        ops = main._subtitle_operations_for_current_library()
        ops.build_renamed_path = lambda **kwargs: (str(new), False)
        ops.rename_subtitle(self.video, str(self.target), normalized_lang="sl")
        token = backups.listing()[0]["id"]
        main._restore_backup(token, replace_existing=False)
        self.assertEqual(b"new", new.read_bytes())
        self.assertEqual(b"new", self.target.read_bytes())
        self.assertEqual(2, len({r["record_id"] for r in self.provenance().values()}))
        self.assertEqual(["en", "sl"], sorted(sub["language"] for sub in self.subtitles()))

    def test_restore_destination_policy_and_corrupt_archive(self):
        self.target.write_bytes(b"old")
        token = backups.save(self.video, self.target, "delete")
        self.target.write_bytes(b"current")
        with self.assertRaises(main.HTTPException) as error:
            main._restore_backup(token, replace_existing=False)
        self.assertEqual(409, error.exception.status_code)
        self.assertEqual(b"current", self.target.read_bytes())
        main._restore_backup(token, replace_existing=True)
        self.assertEqual(b"old", self.target.read_bytes())
        undo = next(r for r in backups.listing() if r["operation"] == "restore")
        with backups.stage(undo["id"]) as (_, staged):
            self.assertEqual(b"current", staged.read_bytes())
        (backups.directory() / (token + ".zip")).write_bytes(b"broken")
        with self.assertRaises(main.HTTPException) as error:
            main._restore_backup(token, replace_existing=True)
        self.assertEqual(409, error.exception.status_code)
        self.assertEqual(b"old", self.target.read_bytes())
        self.assertFalse(self.pending())

    def test_full_history_does_not_lose_selected_backup_on_failed_restore(self):
        self.target.write_bytes(b"old")
        token = backups.save(self.video, self.target, "delete")
        self.target.write_bytes(b"current")
        other = backups.save(self.video, self.target, "delete")
        prune = backups.prune
        with patch.object(backups, "prune", side_effect=lambda **kw: prune(2, 30, **kw)), \
                patch.object(recovery, "atomic_copy", side_effect=OSError("read only")), \
                self.assertRaises(main.HTTPException):
            main._restore_backup(token, replace_existing=True)
        self.assertEqual(b"current", self.target.read_bytes())
        self.assertNotIn(other, [item["id"] for item in backups.listing()])
        with backups.stage(token) as (_, staged):
            self.assertEqual(b"old", staged.read_bytes())

    def test_restore_subdir_replacement_before_rescan(self):
        sub = self.root / "Subs" / "English.srt"
        sub.parent.mkdir()
        sub.write_bytes(b"first")
        token = backups.save(self.video, sub, "delete",
                             entry={"path": str(sub), "source": "subdir", "language": "en"})
        sub.write_bytes(b"external")
        main._restore_backup(token, replace_existing=True)
        self.assertEqual(b"first", sub.read_bytes())
        undo = next(r for r in backups.listing() if r["operation"] == "restore")
        main._restore_backup(undo["id"], replace_existing=True)
        self.assertEqual(b"external", sub.read_bytes())
        self.assertEqual("subdir", self.subtitles()[0]["source"])

    def test_newest_backup_survives_equal_filesystem_timestamps(self):
        self.target.write_bytes(b"current")
        with patch.object(backups.time, "time_ns", return_value=backups.time.time_ns()), \
                patch.object(backups.uuid, "uuid4") as generate:
            generate.return_value.hex = "f" * 32
            first = backups.save(self.video, self.target, "delete")
            generate.return_value.hex = "0" * 32
            last = backups.save(self.video, self.target, "delete")
        timestamp = (backups.directory() / (first + ".zip")).stat().st_mtime
        for token in (last, first):
            os.utime(backups.directory() / (token + ".zip"), (timestamp, timestamp))
        backups.prune(1, 30)
        self.assertEqual([last], [row["id"] for row in backups.listing()])

    def test_backup_age_count_and_round_trip(self):
        self.target.write_bytes(b"original\x00")
        tokens = [backups.save(self.video, self.target, "delete") for _ in range(3)]
        middle, newest = tokens[1:]
        for i, token in enumerate(tokens):
            stamp = 1_700_000_000 + i * 86400
            os.utime(backups.directory() / (token + ".zip"), (stamp, stamp))
        with patch.object(backups.time, "time_ns", return_value=1_700_216_000 * 10**9):
            backups.prune(5, 2)
            self.assertEqual([newest, middle], [row["id"] for row in backups.listing()])
            backups.prune(1, 2)
            self.assertEqual([newest], [row["id"] for row in backups.listing()])
        with backups.stage(newest) as (row, staged):
            self.assertEqual(b"original\x00", staged.read_bytes())
            self.assertEqual(str(self.target), row["original_path"])
        self.assertEqual(b"original\x00", self.target.read_bytes())

    def test_failed_backup_prevents_delete_and_overwrite(self):
        self.target.write_bytes(b"original")
        with patch("execution.subtitle_backups.save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.publish()
            with self.assertRaises(OSError):
                main._subtitle_operations_for_current_library().delete_subtitle(self.video, str(self.target))
        self.assertFalse(self.pending())
        self.assertEqual(b"original", self.target.read_bytes())

    def test_changed_video_invalidates_staged_conflict(self):
        ids = self.conflict()
        original = self.target.read_bytes()
        Path(self.video).write_bytes(b"new video from share")
        response = self.client.post("/api/download/conflicts/resolve", json={
            "session_id": ids["session_id"], "accepted_conflict_ids": [ids["conflict_id"]],
        })
        self.assertEqual(409, response.status_code)
        self.assertEqual(original, self.target.read_bytes())

    def test_replacement_does_not_inherit_the_rejected_files_flag(self):
        self.target.write_bytes(b"old")
        main.library_manager.update_file({"path": self.video, "subtitles": [
            {"path": str(self.target), "language": "en", "source": "local", "bad_sync": True},
        ]})
        self.publish()
        main._recover_subtitles()
        self.assertFalse(self.subtitles()[0]["bad_sync"])

    def test_confirmed_conflict_backs_up_before_publishing(self):
        ids = self.conflict()
        original = self.target.read_bytes()
        with patch.object(main, "run_scan_script", return_value={"success": False}):
            response = self.client.post("/api/download/conflicts/resolve", json={
                "session_id": ids["session_id"], "accepted_conflict_ids": [ids["conflict_id"]],
            })
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(1, response.json()["accepted_count"])
        self.assertTrue(self.target.read_bytes().startswith(b"<b>new</b>"))
        rows = backups.listing()
        self.assertEqual(1, len(rows))
        with backups.stage(rows[0]["id"]) as (row, staged):
            self.assertEqual(original, staged.read_bytes())
            self.assertEqual("overwrite", row["operation"])

    def publish(self):
        detail = {"language": "en", "path": str(self.target), "provider": "fixture"}
        recovery.publish_subtitle(self.stage, self.target, video_path=self.video, detail=detail, mode="manual", replace=True)
        return detail

    def pending(self):
        return list(recovery.directory().glob("*.json"))

    def provenance(self):
        return main.automation_retry_state["items"][main.normalize_fs_path(self.video)]["subtitle_provenance"]

    def subtitles(self):
        return main.library_manager.get_by_path(self.video)["subtitles"]

    def test_interruption_after_replacement_and_after_metadata_save(self):
        self.target.write_bytes(b"old")
        detail = self.publish()
        self.assertEqual(self.target.read_bytes(), b"new")
        with patch.object(recovery, "acknowledge"):
            main._recover_subtitles()
        self.assertEqual(1, len(self.pending()))
        self.assertEqual([str(self.target)], [s["path"] for s in self.subtitles()])
        with patch.object(main, "save_automation_retry_state_locked", side_effect=AssertionError):
            main._recover_subtitles()
        self.assertEqual([], self.pending())
        row = self.provenance()[main.normalize_fs_path(self.target)]
        self.assertEqual(detail["_pending_operation"], row["record_id"])
        self.assertEqual("fixture", row["provider"])

    def test_group_result_preserves_original_batch_on_release(self):
        detail = self.publish()
        item = main.build_manual_conflict_resolve_result_item(video_path=self.video, details=[detail])
        main.update_retry_state_from_group_results(
            mode="manual", batch_id="batch", requested_languages=["en"],
            group_results=[{"results": [item]}], apply_backoff=False,
        )
        with patch.object(main, "runtime_admission_state", {"owner": "manual"}):
            main._release_runtime_admission_locked("manual")
        self.assertEqual("batch", self.provenance()[main.normalize_fs_path(self.target)]["batch_id"])
        self.assertEqual([], self.pending())

    def test_unapplied_and_ambiguous_intents(self):
        self.target.write_bytes(b"old")
        recovery.prepare("publish", self.video, self.stage, self.target)
        main._recover_subtitles()
        self.assertFalse(self.pending())
        self.publish()
        self.target.write_bytes(b"user change")
        main._recover_subtitles()
        self.assertTrue(main.subtitle_recovery_failed)
        self.assertFalse(main._try_start_inventory_mutation("file_mutation"))
        self.assertFalse(main._try_start_manual_download("pending"))
        self.assertFalse(main._try_start_automation("download"))
        self.assertEqual(1, len(self.pending()))
        self.assertEqual(b"user change", self.target.read_bytes())
        self.assertEqual([], self.subtitles())

    def test_rename_and_delete_after_file_step_before_metadata(self):
        self.publish()
        main._recover_subtitles()
        new = self.root / "Movie.sl.srt"
        ops = main._subtitle_operations_for_current_library()
        ops.build_renamed_path = lambda **kwargs: (str(new), False)
        with patch.object(ops, "update_library_after_rename", side_effect=OSError), self.assertRaises(OSError):
            ops.rename_subtitle(self.video, str(self.target), normalized_lang="sl")
        main._recover_subtitles()
        self.assertEqual(str(new), self.subtitles()[0]["path"])
        self.assertIn(main.normalize_fs_path(new), self.provenance())
        with patch.object(ops, "remove_provenance", side_effect=OSError), self.assertRaises(OSError):
            ops.delete_subtitle(self.video, str(new))
        main._recover_subtitles()
        self.assertFalse(self.pending())
        self.assertEqual([], self.subtitles())
        self.assertEqual({}, self.provenance())

    def test_copy_failure_and_destination_race(self):
        with patch.object(recovery.shutil, "copyfileobj", side_effect=OSError), self.assertRaises(OSError):
            recovery.atomic_copy(self.stage, self.target)
        self.assertFalse(self.target.exists())
        self.target.write_bytes(b"other")
        with self.assertRaises(FileExistsError):
            recovery.publish_subtitle(self.stage, self.target, video_path=self.video, detail={}, mode="manual")
        self.assertEqual(b"other", self.target.read_bytes())
        self.assertFalse(self.pending())
        recovery.prepare("publish", self.video, self.target, self.target)
        main._recover_subtitles()
        self.assertFalse(self.pending())
        self.assertFalse(main.subtitle_recovery_failed)

    def test_worker_error_checkpoints_completed_rows_before_raising(self):
        detail = self.publish()
        item = main.build_manual_conflict_resolve_result_item(video_path=self.video, details=[detail])
        with patch.object(main, "run_download_script", return_value={"error": "failed", "results": [item]}), \
                patch.object(main, "ensure_manual_conflict_cache_dir", return_value=self.root), \
                self.assertRaises(main.HTTPException) as raised:
            main._execute_manual_download_groups(grouped={("en",): [self.video]}, settings=main.settings_manager.get(),
                                                 normalized_requested=["en"], batch_id="failed-worker")
        self.assertEqual(500, raised.exception.status_code)
        self.assertEqual("failed-worker", self.provenance()[main.normalize_fs_path(self.target)]["batch_id"])

    def test_scan_history_distinguishes_empty_partial_and_unavailable(self):
        root = str(self.root)
        mgr = main.settings_manager
        mgr.update(scan_paths=[{"path": root}, {"path": "disabled", "enabled": False}])
        settings = mgr.get()
        def record(**scope):
            main._record_scan_health(settings, [root], {"success": True, "scan_scopes": [{"path": root, **scope}]})
        def rows():
            return TestClient(main.app).get("/api/scan/sources").json()["sources"]
        self.assertEqual("never_scanned", rows()[0]["status"])
        record(status="completed", available=True, returned_count=0, candidate_count=0,
               min_size_bytes=104857600, below_min_size_count=3, excluded_folder_count=1,
               excluded_file_count=2, ignored_file_count=4)
        source = rows()[0]
        self.assertEqual(104857600, source["min_size_bytes"])
        self.assertEqual(3, source["below_min_size_count"])
        self.assertEqual(1, source["excluded_folder_count"])
        self.assertEqual(2, source["excluded_file_count"])
        self.assertEqual(4, source["ignored_file_count"])
        first = rows()[0]["last_success"]
        self.assertTrue(first)
        record(status="completed", available=True, excluded=True)
        self.assertEqual("excluded", rows()[0]["status"])
        self.assertEqual(first, rows()[0]["last_success"])
        record(status="partial", available=True, error_count=1, errors=["read failed"])
        self.assertEqual("read failed", rows()[0]["last_error"])
        record(status="unavailable", available=False, reason="missing")
        main._record_scan_health(settings, [self.video], {"success": False})
        active, disabled = rows()
        self.assertFalse(disabled["enabled"])
        self.assertFalse(active["available"])
        self.assertEqual("missing", active["last_error"])
        self.assertEqual(first, active["last_success"])
        main._record_scan_health(settings, [root], {"success": True, "cancelled": True,
                                 "scan_scopes": [{"path": root, "status": "unavailable", "available": False}]})
        self.assertEqual("unavailable", rows()[0]["status"])
        main._record_scan_health(settings, [root], {"success": True, "cancelled": True})
        self.assertEqual("cancelled", rows()[0]["status"])
        self.assertEqual(first, rows()[0]["last_success"])
