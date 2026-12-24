import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from execution import scan_media as scan


class ScanCacheTests(unittest.TestCase):
    def setUp(self):
        Path("cache").mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=Path("cache").resolve())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.media = self.root / "media"
        self.media.mkdir()
        env = mock.patch.dict(os.environ, {"CONFIG_DIR": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        self.first = self.episode(self.media, 1)

    def episode(self, folder, number):
        folder.mkdir(exist_ok=True)
        path = folder / f"Example.Show.S01E{number:02d}.720p.mkv"
        path.write_bytes(b"fixture")
        os.utime(path, (1700000000, 1700000000))
        return path

    def run_scan(self, *, subdirs=False, copy=False, mode="AUTO", probe_ok=True, roots=None, minimum=0):
        probe_result = ({"fr"}, True) if probe_ok else (None, False)
        with mock.patch.object(scan, "detect_embedded_subtitles_with_enzyme", return_value=({"en"}, True)), \
                mock.patch.object(scan, "detect_embedded_subtitles_with_ffprobe", return_value=probe_result):
            files, errors, cancelled, stats = scan.scan_paths(
                paths=roots or [str(self.media)], batch_size=10, progress_path=None, job_id=None,
                cancel_path=None, min_size_bytes=minimum, ignored_paths=[], excluded_paths=[],
                embedded_subtitle_detection_enabled=True, embedded_subtitle_parser_mode=mode,
                detect_subdir_external_subtitles=subdirs, copy_subdir_subtitles_next_to_media=copy,
                desired_languages=["sl"], ffprobe_path=None, scan_metadata_cache_enabled=True,
                scan_cache_ttl_days=180, force_refresh_metadata=False, capture_all_scan_errors=True,
            )
        self.assertEqual([], errors)
        self.assertFalse(cancelled)
        self.stats = stats
        return {Path(row["path"]): row for row in files}

    def test_size_skips_and_discovery_count_once_per_overlapping_source(self):
        roots = [str(self.root), str(self.media), str(self.first)]
        minimum = 100 * 1024 * 1024
        self.assertEqual({}, self.run_scan(roots=roots, minimum=minimum))
        for scope in self.stats["scan_scopes"]:
            self.assertEqual(minimum, scope["min_size_bytes"])
            self.assertEqual(1, scope["below_min_size_count"])
            self.assertEqual(0, scope["candidate_count"])
        self.assertEqual([self.first], list(self.run_scan(roots=roots)))
        self.assertEqual(1, self.stats["candidate_count"])
        self.assertEqual(roots, self.stats["completed_scan_paths"])
        for scope in self.stats["scan_scopes"]:
            self.assertEqual(0, scope["below_min_size_count"])
            self.assertEqual(1, scope["candidate_count"])
            self.assertEqual(1, scope["returned_count"])

    def test_unchanged_video_refreshes_added_renamed_and_deleted_sidecars(self):
        self.run_scan()
        subtitle = self.first.with_suffix(".sl.srt")
        subtitle.touch()
        with mock.patch.object(scan, "scan_video", side_effect=AssertionError("unexpected reparse")):
            row = self.run_scan()[self.first]
            self.assertEqual(1, self.stats["cached_reused"])
            self.assertEqual(["en", "sl"], row["subtitle_languages"])
            self.assertEqual(str(subtitle), row["subtitles"][0]["path"])
            renamed = subtitle.rename(self.first.with_suffix(".de.srt"))
            self.assertEqual(["de"], self.run_scan()[self.first]["external_subtitle_languages"])
            renamed.unlink()
            row = self.run_scan()[self.first]
            self.assertEqual(["en"], row["subtitle_languages"])
            self.assertEqual([], row["subtitles"])

    def test_cached_episode_subfolder_and_optional_copy(self):
        self.run_scan(subdirs=True)
        folder = self.media / "Subs" / self.first.stem
        folder.mkdir(parents=True)
        source = folder / "Slovenian.srt"
        source.touch()
        row = self.run_scan(subdirs=True)[self.first]
        self.assertEqual(["sl"], row["subdir_subtitle_languages"])
        self.assertEqual(["subdir"], [s["source"] for s in row["subtitles"]])
        row = self.run_scan(subdirs=True, copy=True)[self.first]
        self.assertEqual(1, self.stats["subdir_copied"])
        self.assertEqual({"subdir", "local"}, {s["source"] for s in row["subtitles"]})
        source.unlink()
        self.assertEqual([], self.run_scan(subdirs=True)[self.first]["subdir_subtitle_languages"])

    def test_copy_ignores_forced_sources_and_preserves_a_forced_companion(self):
        forced = self.first.with_suffix(".sl.forced.srt")
        forced.write_bytes(b"signs")
        folder = self.media / "Subs" / self.first.stem
        folder.mkdir(parents=True)
        (folder / "Slovenian.forced.srt").write_bytes(b"other signs")
        self.run_scan(subdirs=True, copy=True)
        self.assertEqual([forced], list(self.media.glob("*.srt")))
        (folder / "Slovenian.srt").write_bytes(b"dialogue")
        self.run_scan(subdirs=True, copy=True)
        self.assertEqual(1, self.stats["cached_reused"])
        self.assertEqual(1, self.stats["subdir_copied"])
        self.assertEqual(b"signs", forced.read_bytes())
        self.assertEqual(b"dialogue", self.first.with_suffix(".sl.Slovenian.srt").read_bytes())

    def test_equal_fingerprints_keep_distinct_episode_identity(self):
        second = self.episode(self.media, 2)
        for _ in range(2):
            rows = self.run_scan()
            self.assertEqual(0, self.stats["relinked_count"])
            self.assertEqual(1, rows[self.first]["episode"])
            self.assertEqual(2, rows[second]["episode"])

    def test_repair_previously_mislabelled_cache_and_rescan_rename(self):
        self.run_scan()
        f = Path(scan.get_scan_cache_path())
        cache = json.loads(f.read_text(encoding="utf-8"))
        row = next(iter(cache["entries"].values()))
        row.update(name="Old.Name.mkv", episode=99, _scan_relinked_from_path="Old.Name.mkv")
        f.write_text(json.dumps(cache), encoding="utf-8")
        self.assertEqual(1, self.run_scan()[self.first]["episode"])
        renamed = self.first.rename(self.media / "Example.Show.S01E03.720p.mkv")
        self.assertEqual(3, self.run_scan()[renamed]["episode"])
        self.assertEqual(0, self.stats["relinked_count"])

    def test_only_unique_move_can_reuse_a_missing_source(self):
        self.run_scan()
        nested = self.media / "nested"
        nested.mkdir()
        moved = self.first.rename(nested / self.first.name)
        moved.with_suffix(".sl.srt").touch()
        row = self.run_scan()[moved]
        self.assertEqual(1, self.stats["relinked_count"])
        self.assertEqual(["sl"], row["external_subtitle_languages"])
        self.episode(self.media, 1)
        self.assertEqual(2, len(self.run_scan()))
        self.assertEqual(0, self.stats["relinked_count"])
        self.assertEqual(1, self.stats["rescanned"])

    def test_unavailable_source_is_not_a_move(self):
        source = self.media / "old"
        source.mkdir()
        self.first.rename(source / self.first.name)
        self.run_scan()
        source.rename(self.root / "offline")
        self.episode(self.media, 1)
        self.run_scan()
        self.assertEqual(0, self.stats["relinked_count"])
        self.assertEqual(1, self.stats["rescanned"])

    def test_multiple_possible_destinations_require_fresh_metadata(self):
        self.run_scan()
        self.first.unlink()
        self.episode(self.media / "a", 1)
        self.episode(self.media / "b", 1)
        self.assertEqual(2, len(self.run_scan()))
        self.assertEqual(2, self.stats["rescanned"])
        self.assertEqual(0, self.stats["relinked_count"])

    def test_folder_scan_reuses_directory_listing_for_cached_sidecars(self):
        second = self.episode(self.media, 2)
        self.run_scan()
        second.with_suffix(".fr.srt").touch()
        with mock.patch.object(scan, "search_external_subtitles", side_effect=AssertionError) as lookup:
            rows = self.run_scan()
        lookup.assert_not_called()
        self.assertEqual([], rows[self.first]["external_subtitle_languages"])
        self.assertEqual(["fr"], rows[second]["external_subtitle_languages"])

    def test_subliminal_external_ids_keep_existing_library_fields(self):
        ids = {"imdb_id": "tt1234567", "series_imdb_id": "tt2222222", "tvdb_id": "321"}
        video = scan.Episode(str(self.first), "Example Show", 1, [1], external_ids=ids)
        row = scan.video_to_dict(video, embedded_subtitle_detection_enabled=False)
        self.assertEqual(ids, {key: row[key] for key in ids})
        self.assertNotIn("external_ids", row)

    def test_incomplete_index_and_untagged_tracks(self):
        tracks = mock.Mock(video_tracks=[], audio_tracks=[], subtitle_tracks=[])
        with mock.patch.object(scan.enzyme, "MKV", return_value=tracks):
            self.assertEqual((None, False), scan.detect_embedded_subtitles_with_enzyme(str(self.first)))
            tracks.video_tracks.append(object())
            self.assertEqual((set(), True), scan.detect_embedded_subtitles_with_enzyme(str(self.first)))
            tracks.subtitle_tracks.extend([mock.Mock(language="fre"), mock.Mock(language=None)])
            self.assertEqual(({"fr", "und"}, True), scan.detect_embedded_subtitles_with_enzyme(str(self.first)))
        result = mock.Mock(returncode=0, stdout=json.dumps({"streams": [{"tags": {"language": "fre"}}, {}]}))
        with mock.patch.object(scan.subprocess, "run", return_value=result):
            self.assertEqual(({"fr", "und"}, True), scan.detect_embedded_subtitles_with_ffprobe(str(self.first), "probe"))

    def test_recheck_legacy_negative_once(self):
        self.run_scan()
        file = Path(scan.get_scan_cache_path())
        cache = json.loads(file.read_text(encoding="utf-8"))
        row = next(iter(cache["entries"].values()))
        row.pop("_scan_track_check")
        row["embedded_subtitle_languages"] = []
        file.write_text(json.dumps(cache), encoding="utf-8")
        self.assertEqual(["en"], self.run_scan()[self.first]["embedded_subtitle_languages"])
        self.assertEqual(1, self.stats["rescanned"])
        self.run_scan()
        self.assertEqual(1, self.stats["cached_reused"])

    def test_changing_parser_mode_rechecks_embedded_tracks(self):
        self.run_scan()
        self.assertEqual(["fr"], self.run_scan(mode="FFPROBE")[self.first]["subtitle_languages"])
        self.assertEqual(1, self.stats["rescanned"])
        self.run_scan(mode="FFPROBE")
        self.assertEqual(1, self.stats["cached_reused"])

    def test_failed_parser_switch_preserves_tracks_and_retries_with_subfolders(self):
        self.run_scan(subdirs=True)
        row = self.run_scan(subdirs=True, mode="FFPROBE", probe_ok=False)[self.first]
        self.assertEqual(["en"], row["embedded_subtitle_languages"])
        self.assertIsNone(row["_scan_parser_mode"])
        row = self.run_scan(subdirs=True, mode="FFPROBE")[self.first]
        self.assertEqual(["fr"], row["embedded_subtitle_languages"])
        self.assertEqual(1, self.stats["rescanned"])
