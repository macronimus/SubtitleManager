import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from subliminal.video import Movie

from execution import video_evidence as evidence
from execution.download_subtitles import scan_video_for_search


class VideoEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, CACHE_DIR=temp.name))
        self.path = Path(temp.name) / "Example.2020.mkv"
        self.path.write_bytes(bytes(131072))

    def test_hash_and_timing_reused_until_share_file_changes(self):
        with patch.object(evidence, "_timing", return_value=(25, 600)) as probe:
            def read():
                video = Movie(str(self.path), "Example", size=self.path.stat().st_size)
                evidence.refine_for_search(video, ["opensubtitlescom", "bsplayer"], "probe")
                self.assertEqual((video.frame_rate, video.duration), (25, 600))
                self.assertEqual(video.hashes["opensubtitlescom"], video.hashes["bsplayer"])
                return video.hashes["bsplayer"]
            first = read()
            self.assertEqual(first, read())
            probe.assert_called_once()
            self.path.write_bytes(b"A" + bytes(131071))
            os.utime(self.path, (1000, 1000))
            self.assertNotEqual(first, read())
            self.assertEqual(probe.call_count, 2)

    def test_corrected_identity_drops_hash_but_keeps_timing(self):
        path = str(self.path)
        with patch.object(evidence, "_timing", return_value=(24, 700)):
            video = scan_video_for_search(path, {
                "providers": ["opensubtitlescom"], "ffprobe_path": "probe",
                "search_metadata_by_path": {path: {"has_override": True, "overrides": {"type": "movie", "title": "Another", "year": 2021}}},
            })
        self.assertEqual(video.title, "Another")
        self.assertFalse(video.hashes)
        self.assertEqual(video.frame_rate, 24)

    def test_no_provider_needs_hash_and_no_probe(self):
        video = Movie("missing", "Example")
        evidence.refine_for_search(video, ["podnapisi"])
        self.assertFalse(video.hashes)

    def test_probe_bad_rate_and_container_duration(self):
        with patch.object(evidence.subprocess, "run") as run:
            run.return_value.stdout = b'{"streams":[{"avg_frame_rate":"0/0","r_frame_rate":"24000/1001"}],"format":{"duration":"83.5"}}'
            self.assertEqual(evidence._timing(self.path, "probe"), (24000 / 1001, 83.5))
