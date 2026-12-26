import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from backend.ignored import IgnoredManager
from backend.library import LibraryManager
from backend.settings import SettingsManager


class MediaPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="cache")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.library = LibraryManager(str(root / "library.json"))
        self.ignored = IgnoredManager(str(root / "ignored.json"))
        self.settings = SettingsManager(str(root / "settings.json"))
        self.settings.update(languages=["en", "sl"], ignore_leading_the=True)
        self.rows = [
            dict(path=str(root / name), display_name=name, type=kind, modified_time=mtime,
                 subtitle_languages=languages, has_subtitle=bool(languages), subtitles=[{"path": "sub"}])
            for name, kind, mtime, languages in [
                ("Zebra", "episode", 100, []), ("The.Alpha", "movie", 200, ["en-US", "sl"]),
                ("Beta", "movie", 300, ["sl"]), ("Other", "video", 0, ["de"]),
            ]
        ]
        self.library.update_batch(self.rows)
        self.paths = [r["path"] for r in self.rows]
        managers = patch.multiple(
            main, library_manager=self.library, settings_manager=self.settings, ignored_manager=self.ignored,
            storage_diagnostics_initialized=True, automation_retry_state={"items": {}},
            automation_retry_revision=0, _media_index=None, _media_index_revisions=None,
        )
        managers.start()
        self.addCleanup(managers.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def page(self, **filters):
        response = self.client.post("/api/media/page", json=filters)
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def paths_for(self, purpose, **filters):
        response = self.client.post("/api/media/paths", json=dict(filters, purpose=purpose))
        self.assertEqual(200, response.status_code, response.text)
        return response.json()

    def test_library_buttons_match_every_page_including_legacy_types(self):
        unknown = dict(self.rows[1], path=self.paths[1] + "-old", type="legacy")
        untyped = dict(self.rows[2], path=self.paths[2] + "-old")
        del untyped["type"]
        self.library.update_batch([unknown, untyped])
        summary, _ = main._build_dashboard_summary_payload(
            self.library.get_all(), self.settings.get(), set(), {}, 1700000000)
        self.assertEqual(3, summary["library"]["video"]["total"])
        for kind in ("movie", "episode", "video"):
            counts = summary["library"][kind]
            for status in ("all", "has", "partial", "missing"):
                with self.subTest(kind=kind, status=status):
                    page = self.page(type=kind, status=status)
                    self.assertEqual(counts["total" if status == "all" else status], page["total"])
                    self.assertEqual(counts["total"], page["type_counts"][kind])

    def test_global_sort_facets_and_selection_across_pages(self):
        page = self.page(type="movie", limit=1, selected_paths=self.paths + ["gone"])
        self.assertEqual(self.paths[1], page["items"][0]["path"])
        self.assertEqual(2, page["total"])
        self.assertEqual(dict(all=4, movie=2, episode=1, video=1), page["type_counts"])
        self.assertEqual(dict(all=2, has=1, partial=1, missing=0), page["status_counts"])
        self.assertEqual(self.paths, page["selected_paths"])
        self.assertEqual(2, page["selected_matching"])
        page = self.page(query="BE", status="partial", offset=999, limit=1)
        self.assertEqual(0, page["offset"])
        self.assertEqual(self.paths[2], page["items"][0]["path"])
        self.assertEqual(4, page["status_counts"]["all"])
        self.assertEqual(2, self.page(offset=12, limit=2)["offset"])
        for sort, expected in (("date-new", 2), ("date-old", 3), ("name-desc", 0)):
            self.assertEqual(self.paths[expected], self.page(sort=sort, limit=1)["items"][0]["path"])
        for bad in ({"limit": 101}, {"offset": -1}, {"status": "unknown"}, {"age_hours": 0}):
            self.assertEqual(422, self.client.post("/api/media/page", json=bad).status_code)

    def test_coverage_changes_without_touching_inventory_or_rescanning(self):
        path = self.paths[0]
        media = dict(self.rows[0], has_subtitle=True, subtitle_languages=["sl", "en"],
                     embedded_subtitle_languages=["sl"], embedded_subtitle_tracks=[
                         dict(language="sl", kind="image", codec="pgs", forced=False)],
                     subtitles=[dict(language="en", path=path + ".en.srt", source="local")])
        self.library.update_file(media)
        original = self.library.get_by_path(path)

        def check(status, missing):
            settings = self.settings.get()
            page = self.page(query="Zebra")
            self.assertEqual(status, page["items"][0]["coverage_status"])
            self.assertEqual(bool(missing), path in self.paths_for("missing")["paths"])
            summary, _ = main._build_dashboard_summary_payload([media], settings, set(), {}, 1700000000)
            self.assertEqual(1, summary["library"]["episode"][status])
            self.assertEqual(len(missing), summary["worklist"]["missing"])
            rows, _, _ = main._worklist_projection_rows(settings, [media])
            self.assertEqual(["bitmap"] if missing else [], [row["reason"] for row in rows])
            grouped, skipped, _ = main.group_download_targets(
                [path], ["sl", "en"], True, settings.subtitle_coverage)
            self.assertEqual({tuple(missing): [path]} if missing else {}, grouped)
            self.assertEqual([] if missing else [path], skipped)
            details = self.client.get("/api/media/details", params={"path": path}).json()
            self.assertEqual(status, details["media"]["coverage_status"])
            row = next(item for item in details["subtitle_inventory"] if item.get("track"))
            self.assertEqual("bitmap" if missing else "pgs", row["coverage"]["reason"])
            self.assertEqual(original, self.library.get_by_path(path))

        check("partial", ["sl"])
        self.settings.update(subtitle_coverage={"pgs": True})
        check("has", [])

    def test_embedded_only_policy_does_not_schedule_repeated_sidecar_writes(self):
        self.settings.update(subtitle_coverage={"external_text": False})
        rows, _, _ = main._worklist_projection_rows(self.settings.get(), self.rows)
        self.assertEqual([], rows)

    def test_wizard_coverage_change_preserves_advanced_rules(self):
        self.settings.update(subtitle_coverage={"pgs": True, "forced": True, "hearing_impaired": False})
        before = self.client.get("/api/settings").json()["subtitle_coverage"]
        response = self.client.put("/api/settings", json={"subtitle_coverage": {"embedded_text": False}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["subtitle_coverage"], {**before, "embedded_text": False})

    def test_coverage_cannot_disable_every_source(self):
        response = self.client.put("/api/settings", json={
            "subtitle_coverage": {"external_text": False, "embedded_text": False}
        })
        self.assertEqual(422, response.status_code)
        self.assertTrue(self.settings.get().subtitle_coverage.external_text)

    def test_accented_titles_sort_near_base_letters_on_desktop_and_mobile(self):
        self.library.update_file(dict(self.rows[1], display_name="\u00c1lpha"))
        for mobile in (False, True):
            self.assertEqual(self.paths[1], self.page(mobile=mobile, limit=1)["items"][0]["path"])

    def test_bulk_actions_and_mobile_are_independent_of_visible_page(self):
        self.assertEqual(self.paths[1:3], self.paths_for("filtered", type="movie", limit=1)["paths"])
        self.assertEqual([self.paths[0], *self.paths[2:]], self.paths_for("missing", type="movie")["paths"])
        self.assertEqual(1, len(self.paths_for("provider", limit=1)["items"]))
        directory = os.path.dirname(self.paths[0])
        self.assertEqual(0, self.page(query=directory)["total"])
        self.assertEqual(4, self.page(query=directory, mobile=True)["total"])
        self.assertEqual("Beta", self.page(mobile=True, limit=1)["items"][0]["display_name"])

    def test_provider_picker_pages_matching_titles_and_paths_only(self):
        from execution.media_index import MediaIndex

        rows = [dict(path=f"library/Folder {n:05}/movie.mkv", display_name=f"Video {n:05}", title=f"Title {n:05}")
                for n in range(10000)]
        index = MediaIndex(rows, ["en"], False, set(), {})
        def find(**filters):
            return index.query(main.MediaPathsRequest(purpose="provider", **filters), now=0)

        self.assertEqual(10000, find()["total"])
        self.assertEqual(20, len(find(limit=100)["items"]))
        page = find(query="  VIDEO 002 ", offset=80, limit=20)
        self.assertEqual(100, page["total"])
        self.assertEqual([{"label": row["display_name"], "path": row["path"]} for row in rows[280:300]], page["items"])
        for value in ("video 09999", "TITLE 09999", "folder 09999/movie"):
            result = find(query=value)
            self.assertEqual(1, result["total"])
            self.assertEqual(rows[-1]["path"], result["items"][0]["path"])
        self.assertEqual([], find(query="absent")["items"])
        self.assertEqual([], find(offset=10000)["items"])

    def test_page_reads_only_copy_visible_rows_and_age_is_live(self):
        with patch.object(self.library, "get_all", side_effect=AssertionError("full copy")), \
                patch.object(self.library, "build_media_index", wraps=self.library.build_media_index) as build:
            with patch("execution.media_index.build_search_metadata", wraps=main.build_search_metadata) as project:
                result = self.page(limit=1)
                self.assertEqual(1, project.call_count)
                self.assertFalse(result["items"][0]["subtitles"][0]["bad_sync"])
            with patch.object(main.time, "time", return_value=3900):
                self.assertEqual(1, self.page(age_hours=1)["total"])
            with patch.object(main.time, "time", return_value=3901):
                self.assertEqual(0, self.page(age_hours=1)["total"])
            self.assertEqual(1, build.call_count)
        self.assertNotIn("bad_sync", self.library.get_by_path(self.paths[1])["subtitles"][0])
        self.assertEqual(main.get_media()[1], result["items"][0])

    def test_settings_ignore_corrections_and_concurrent_write_invalidate_index(self):
        self.assertEqual(1, self.page(status="has")["total"])
        self.settings.update(languages=["sl"])
        self.assertEqual(2, self.page(status="has")["total"])
        self.ignored.add(self.paths[1])
        self.assertEqual(1, self.page(status="has")["total"])
        main.automation_retry_state["items"][main.normalize_fs_path(self.paths[0])] = {
            "search_overrides": {"version": 1, "revision": 1, "updated_at": None,
                                 "values": {"type": "movie", "title": "Corrected", "year": 2021}},
        }
        main.automation_retry_revision += 1
        self.assertEqual(1, self.page(query="corrected", type="movie")["total"])
        build = self.library.build_media_index
        def during_build(*args):
            index = build(*args)
            self.library.update_file(dict(self.rows[2], display_name="New"))
            return index
        self.ignored.add(self.paths[3])
        with patch.object(self.library, "build_media_index", side_effect=during_build):
            self.assertEqual(1, self.page(query="new")["total"])
        self.assertEqual([], self.page(query="beta")["items"])
