from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from execution import subtitle_health as health


def cue(i, line, end=None):
    return f"{i}\n00:00:{i:02d},000 --> 00:00:{i+1 if end is None else end:02d},000\n{line}\n\n"


class HealthTests(unittest.TestCase):
    def check(self, text, reason, duration=None, language="sl", fmt="srt"):
        result = health.analyze_bytes(text.encode(), fmt, language, duration)
        self.assertEqual(reason, result["reason"], result)
        return result

    def test_encodings_and_short_dialogue(self):
        for codec in ("utf-8", "utf-8-sig", "cp1250", "iso-8859-2"):
            result = health.analyze_bytes(cue(1, "Že čakaš? Še živi!").encode(codec), "srt", "sl")
            self.assertEqual("healthy", result["status"])
            self.assertEqual("utf-8-sig" if codec.startswith("utf") else codec, result["encoding"])
        self.check(cue(1, "No.") + cue(2, "No."), "valid")
        self.check(cue(1, "damaged\ufffd"), "damaged_text")
        self.check(cue(1, "testing"), "early_ending", duration=3600)

    def test_language_thresholds(self):
        for text in ("Što je ovdje lijepo, gdje si?", "Šta je ovde sada?", "Gdje je nešto što želim?"):
            self.assertEqual("review", self.check(cue(1, text), "ambiguous_language")["status"])
        line = "What would you have here and where are they going with this"
        self.check(cue(1, line), "valid")
        self.check(cue(1, line * 3), "possible_wrong_language")
        text = "".join(cue(i, line + str(i)) for i in range(1, 33))
        self.assertEqual("replace", self.check(text, "wrong_language")["action"])

    def test_timing_and_damage(self):
        self.check("   ", "empty")
        self.check("damaged file", "malformed")
        self.check(cue(1, "a") + "2\nbroken --> time\nb\n", "partial_parse")
        self.check(cue(1, "a", 4) + cue(2, "b"), "overlap")
        self.check(cue(1, "a") + cue(2, "b").replace("00:00:", "00:08:"), "long_gap")
        self.check(cue(1, "a").replace("00:00:02", "00:02:02"), "long_cue")
        self.check(cue(45, "a"), "beyond_video", 10)
        self.check("".join(cue(i, "yes") for i in range(1, 15)), "repeated_dialogue")
        self.check(cue(1, "a", 0), "invalid_time")
        text = cue(1, "a") + cue(4, "č", 3) + cue(6, "c")
        self.assertEqual(2, self.check(text, "reversed_time")["evidence"]["cue"])
        fixed = health.reversed_cue(text, health.parse(text, "srt"), 1)
        self.assertEqual(cue(1, "a") + cue(3, "č").replace("3\n", "4\n", 1) + cue(6, "c"), fixed)
        self.check(fixed, "valid")

    def test_ass(self):
        text = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\i1}Že?\n"
        self.check(text, "valid", fmt="ass")
        self.check(text + "Dialogue: broken\n", "partial_parse", fmt="ass")

    def test_duplicate_bom_only_repairable_for_otherwise_healthy_text(self):
        for fmt, text in (("srt", cue(1, "Že?")),
                          ("ass", "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Že?\n"),
                          ("ssa", "[Events]\nDialogue: Marked=0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Že?\n")):
            with self.subTest(fmt=fmt):
                self.check("\ufeff" + text, "valid", fmt=fmt)
                result = self.check("\ufeff\ufeff" + text, "duplicate_bom", fmt=fmt)
                self.assertEqual("repair", result["action"])
        for text in ("", "broken", cue(1, "bad\ufffd")):
            self.assertEqual("review", self.check("\ufeff\ufeff" + text, "duplicate_bom")["status"])

    def test_files_are_read_only(self):
        Path("cache").mkdir(exist_ok=True)
        with TemporaryDirectory(dir="cache") as tmp:
            path = Path(tmp) / "Film.sl.srt"
            self.assertEqual("unavailable", health.analyze(path, "sl")["reason"])
            self.assertEqual("unsupported_format", health.analyze(path.with_suffix(".sub"), "sl")["reason"])
            path.write_bytes(b"")
            stat = health.identity(path)
            now = stat[3]/1e9 + 65
            self.assertEqual("in_transit", health.analyze(path, "sl", now=now-61)["reason"])
            self.assertEqual("empty", health.analyze(path, "sl", now=now)["reason"])
            with patch.object(health, "identity", side_effect=[stat, [1, 2, 3, 4]]):
                self.assertEqual("in_transit", health.analyze(path, "sl", now=now)["reason"])
            self.assertEqual(stat, health.identity(path))
