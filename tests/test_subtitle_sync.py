from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import test_subtitle_timing as manual
from backend import main
from execution import subtitle_sync as sync, subtitle_backups, video_evidence


def evidence(**overrides):
    facts = dict(dry_run=True, written=None, reference="audio:1", outcome="synced", offset_ms=2000,
                 ratio=1.0, score_before=.22, score_after=.977, prominence=11, hidden_cues=0,
                 segments=[dict(offset_ms=2000)], splits=0, dialogue_cues=78, cues=78,
                 stretches=[dict(cues=24, offset_ms=i, prominence=7) for i in [10,-10,10]])
    return {**facts, **overrides}


class SyncPolicyTests(unittest.TestCase):
    def test_decisions(self):
        for changes, status in [
            ({}, "proposed"), (dict(ratio=.95904), "proposed"), (dict(ratio=1.009), "review"),
            (dict(offset_ms=11970), "review"), (dict(dialogue_cues=10), "review"),
            (dict(splits=1), "review"), (dict(score_after=.88), "review"),
            (dict(stretches=[]), "review"), (dict(prominence=3.35), "rejected"),
            (dict(outcome="low_confidence"), "rejected"), (dict(hidden_cues=1), "rejected"),
            (dict(outcome="already_synced"), "aligned")]:
            with self.subTest(changes=changes):
                self.assertEqual(status, sync.evaluate(evidence(**changes))["status"])
        self.assertFalse(sync.evaluate(evidence(splits=2))["can_preview"])
        with self.assertRaises(ValueError):
            sync.evaluate(evidence(score_after=float("nan")))

    def test_child_timeout_and_cancel(self):
        with tempfile.TemporaryDirectory(dir="cache") as tmp:
            for stop, error in [(False, TimeoutError), (True, InterruptedError)]:
                with self.assertRaises(error):
                    sync.invoke([sys.executable, "-c", "import time; time.sleep(20)"], .25, lambda: stop, tmp)


class SyncApiTests(unittest.TestCase):
    def setUp(self):
        manual.TimingApiTests.setUp(self)
        self.enterContext(patch.object(main, "sync_store", main.SyncStore(self.root / "sync.json")))
        self.enterContext(patch.object(video_evidence, "_timing", return_value=(24, 80)))
        self.enterContext(patch.object(sync.shutil, "which", return_value="subsyncer"))

    def test_preview_staged_cache_apply_and_stale(self):
        original = self.target.read_bytes()
        with patch.object(sync, "invoke", return_value=evidence(cues=1, dialogue_cues=1)) as engine:
            first = self.client.post(self.url + "/analyze", json=self.data)
            self.assertEqual(200, first.status_code, first.text)
            self.assertEqual("review", first.json()["status"])
            self.assertNotIn(str(self.target), engine.call_args.args[0])
            self.assertFalse(Path(engine.call_args.args[-1]).exists())
            self.assertTrue(self.client.post(self.url + "/analyze", json=self.data).json()["cached"])
            engine.assert_called_once()
        self.assertEqual(original, self.target.read_bytes())
        self.assertFalse(subtitle_backups.listing())
        request = dict(self.data, use_analysis=True)
        self.assertEqual(409, self.client.post(self.url + "/apply", json=request).status_code)
        request.update(offset_ms=2000)
        self.assertEqual(200, self.client.post(self.url + "/apply", json=request).status_code)
        self.assertIn(b"03,000 --> 00:00:04,000", self.target.read_bytes())
        self.assertEqual(1, self.client.get("/api/subtitles/health").json()["counts"]["recovered"])
        self.assertEqual(409, self.client.post(self.url + "/apply", json=request).status_code)

    def test_invalid_engine_result_never_writes(self):
        for report in (evidence(cues=1, offset_ms=-2000), evidence(), evidence(cues=1, dry_run=False)):
            with patch.object(sync, "invoke", return_value=report):
                self.assertEqual(422, self.client.post(self.url + "/analyze", json=self.data).status_code)
        self.assertEqual(self.original, self.target.read_bytes())
        self.assertFalse(subtitle_backups.listing())
