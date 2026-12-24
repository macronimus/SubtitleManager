from pathlib import Path
import os
import unittest
from unittest.mock import patch

from tests import test_subtitle_recovery as base
from backend import main
from execution import subtitle_timing as timing, subtitle_backups


class TimingTests(unittest.TestCase):
    def test_lossless_srt(self):
        for codec in ("utf-8", "utf-8-sig", "cp1250", "iso-8859-2", "utf-16"):
            text = "1\r\n00:00:02,020 --> 00:00:03,120\r\n<i>Če želiš?</i>\r\n"
            row = dict(language="sl", path="Film.sl.srt")
            shifted = timing.transform(text.encode(codec), row, -100)
            self.assertEqual(text.replace("02,020", "01,920").replace("03,120", "03,020").encode(codec), shifted)
            self.assertEqual(text.encode(codec), timing.transform(shifted, row, 100))
            with self.assertRaises(ValueError):
                timing.transform(shifted, row, -2000)

    def test_style_and_format(self):
        ass = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\i1}Že?\n"
        row = dict(language="sl", path="Film.sl.ass")
        self.assertEqual(ass.replace(".00,", ".10,").encode(), timing.transform(ass.encode(), row, 100))
        self.assertIn("Že?", timing.playback(row["path"], ass.encode(), "sl"))
        vtt = b"WEBVTT\n\n01:02.111 --> 01:04.111 align:start\n<b>Yes.</b>\n"
        row["path"] = "Film.en.vtt"
        self.assertEqual(vtt.replace(b".111", b".211"), timing.transform(vtt, row, 100))
        with self.assertRaises(ValueError):
            timing.transform(b"WEBVTT\n\nbroken --> 01:04.111", row, 200)


class TimingApiTests(unittest.TestCase):
    def setUp(self):
        base.RecoveryTests.setUp(self)
        self.addCleanup(self.client.close)
        self.enterContext(patch.dict(os.environ, CACHE_DIR=str(self.root)))
        self.enterContext(patch.object(main, "health_store", main.HealthStore(self.root / "health.json")))
        self.enterContext(patch.object(main.ignored_manager, "is_ignored", return_value=False))
        self.original = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"
        self.target.write_bytes(self.original)
        main.library_manager.update_file(dict(path=self.video, type="movie", subtitles=[
            dict(path=str(self.target), language="en", source="local", bad_sync=True)]))
        self.url = "/api/subtitles/timing"
        self.data = dict(video_path=self.video, subtitle_path=str(self.target))
        response = self.client.post(self.url, json=self.data)
        self.assertEqual(200, response.status_code, response.text)
        self.data.update(version=response.json()["version"], offset_ms=1000)

    def test_no_write_until_apply_restore(self):
        self.assertEqual(self.original, self.target.read_bytes())
        self.assertFalse(subtitle_backups.listing())
        result = self.client.post(self.url + "/apply", json=self.data)
        self.assertEqual(200, result.status_code, result.text)
        self.assertIn(b"02,000 --> 00:00:03,000", self.target.read_bytes())
        self.assertFalse(main.library_manager.get_by_path(self.video)["subtitles"][0]["bad_sync"])
        self.assertEqual(409, self.client.post(self.url + "/apply", json=self.data).status_code)
        restore = self.client.post("/api/subtitles/backups/restore", json={"id":subtitle_backups.listing()[0]["id"]})
        self.assertEqual(200, restore.status_code)
        self.assertEqual(self.original, self.target.read_bytes())
        self.assertTrue(main.library_manager.get_by_path(self.video)["subtitles"][0]["bad_sync"])

    def test_stale_backup_failure_and_range(self):
        for value in (0, -1001, 0.123, 300001):
            self.assertEqual(422, self.client.post(self.url + "/apply", json=dict(self.data, offset_ms=value)).status_code)
        with patch.object(subtitle_backups, "save", side_effect=OSError("disk full")):
            self.assertEqual(409, self.client.post(self.url + "/apply", json=self.data).status_code)
        self.assertEqual(self.original, self.target.read_bytes())
        Path(self.video).write_bytes(b"edited")
        self.assertEqual(409, self.client.post(self.url + "/apply", json=self.data).status_code)
        self.assertFalse(subtitle_backups.listing())
