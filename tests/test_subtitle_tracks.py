import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend import main
from execution import scan_media as scan


class SubtitleTrackTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(dir=Path("cache").resolve())
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "Example.2025.mkv"
        self.path.write_bytes(b"fixture")
        self.video = scan.scan_video(str(self.path))

    def probe(self, streams, **cache):
        payload = {} if streams is None else {"streams": streams}
        result = Mock(returncode=0, stdout=json.dumps(payload))
        with patch.object(scan.subprocess, "run", return_value=result):
            return scan.video_to_dict(self.video, embedded_subtitle_parser_mode="FFPROBE",
                                      ffprobe_path="probe", **cache)

    def test_inventory_preserves_distinct_streams_and_unknown_flags(self):
        media = self.probe([
            {"index": 2, "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "slv"},
             "disposition": {"forced": 0, "default": 1, "hearing_impaired": 1}},
            {"index": 3, "codec_name": "subrip", "tags": {"language": "slv", "title": "Črke"},
             "disposition": {"forced": 1}},
        ])
        self.assertEqual(["sl"], media["embedded_subtitle_languages"])
        tracks = media["embedded_subtitle_tracks"]
        self.assertEqual(["image", "text"], [track["kind"] for track in tracks])
        self.assertEqual([2, 3], [track["stream_index"] for track in tracks])
        self.assertTrue(tracks[0]["default"] and tracks[0]["hearing_impaired"])
        self.assertIs(tracks[0]["forced"], False)
        self.assertIsNone(tracks[1]["default"])
        self.assertEqual("Črke", tracks[1]["title"])
        self.assertTrue(tracks[1]["forced"])
        self.assertEqual(tracks, [row["track"] for row in main.build_subtitle_inventory(media)])
        media.pop("embedded_subtitle_tracks")
        self.assertEqual(["sl"], [row["language"] for row in main.build_subtitle_inventory(media)])

    def test_failed_probe_preserves_tracks_without_claiming_success(self):
        tracks = [scan.embedded_track("sl", "srt", None, index=2)]
        retry = self.probe(None, cached_embedded_languages={"sl"}, cached_embedded_tracks=tracks,
                           cached_embedded_detected=True)
        self.assertEqual(tracks, retry["embedded_subtitle_tracks"])
        self.assertIsNone(retry["_scan_parser_mode"])

    def test_auto_language_fallback_keeps_known_tracks_and_retries(self):
        tracks = [scan.embedded_track("sl", "srt", None, index=2)]
        with patch.object(scan, "detect_embedded_subtitles_with_enzyme", return_value=(None, False)), \
                patch.object(scan, "detect_embedded_subtitles_with_ffprobe", return_value=(None, False)), \
                patch.object(scan, "refine_embedded_subtitles", return_value=True):
            media = scan.video_to_dict(self.video, cached_embedded_languages={"sl"},
                                       cached_embedded_tracks=tracks, cached_embedded_detected=True)
        self.assertEqual(tracks, media["embedded_subtitle_tracks"])
        self.assertEqual(["sl"], media["subtitle_languages"])
        self.assertFalse(scan.can_reuse_cached_entry(media, *scan.get_file_fingerprint(str(self.path)),
                                                    True, False))

    def test_untagged_stream_remains_unknown(self):
        media = self.probe([{"index": 0}])
        track, = media["embedded_subtitle_tracks"]
        self.assertEqual("und", track["language"])
        self.assertEqual(0, track["stream_index"])
        for field in ("codec", "kind", "forced", "hearing_impaired", "default", "title"):
            self.assertIsNone(track[field])

    def test_matroska_number_is_not_a_stream_index(self):
        track = Mock(language="eng", number=4, codec_id="S_VOBSUB", forced=True, default=False)
        track.name = "Signs"
        with patch.object(scan.enzyme, "MKV", return_value=Mock(subtitle_tracks=[track])):
            media = scan.video_to_dict(self.video)
        row, = media["embedded_subtitle_tracks"]
        self.assertEqual("vobsub", row["codec"])
        self.assertEqual(4, row["track_number"])
        self.assertIsNone(row["stream_index"])
        self.assertIsNone(row["hearing_impaired"])

    def test_refresh_language_only_cache_once(self):
        media = self.probe([{"tags": {"language": "en"}}])
        args = (*scan.get_file_fingerprint(str(self.path)), True, False, "FFPROBE")
        self.assertTrue(scan.can_reuse_cached_entry(media, *args))
        media.pop("embedded_subtitle_tracks")
        self.assertFalse(scan.can_reuse_cached_entry(media, *args))
