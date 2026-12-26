import unittest

from execution.subtitle_coverage import Coverage, CoverageRules, coverage_status, evaluate_coverage


class CoverageTests(unittest.TestCase):
    def evaluate(self, *, tracks=(), files=(), **options):
        media = {"subtitle_languages": ["slv"], "embedded_subtitle_tracks": tracks, "subtitles": files}
        return evaluate_coverage(media, CoverageRules(**options))["sl"]

    def test_summaries_do_not_mask_excluded_tracks(self):
        for codec in ("pgs", "vobsub"):
            track = dict(language="sl", codec=codec, kind="image", forced=False)
            with self.subTest(codec=codec):
                self.assertEqual(Coverage("missing", "bitmap"), self.evaluate(tracks=[track]))
                self.assertEqual(Coverage("covered", codec), self.evaluate(tracks=[track], **{codec: True}))
        forced = dict(language="sl", kind="text", forced=True)
        self.assertEqual(Coverage("missing", "forced"), self.evaluate(tracks=[forced]))
        self.assertEqual("covered", self.evaluate(tracks=[forced], forced=True).status)
        self.assertEqual("embedded_disabled", self.evaluate(tracks=[forced], forced=True, embedded_text=False).reason)

    def test_full_alternative_wins_in_any_order(self):
        usable = dict(language="sl", kind="text", hearing_impaired=True, forced=False)
        rejected = dict(language="sl", bad_sync=True)
        forced = dict(usable, forced=True)
        for tracks in ([forced, usable], [usable, forced]):
            self.assertEqual(Coverage("covered", "embedded_text"), self.evaluate(tracks=tracks, files=[rejected]))
        self.assertEqual(Coverage("recovery", "bad_sync"), self.evaluate(files=[rejected]))
        self.assertEqual("hearing_impaired", self.evaluate(tracks=[usable], hearing_impaired=False).reason)

    def test_external_and_subfolder_flags(self):
        for ext in ("srt", "ass", "ssa", "vtt"):
            for source in ("local", "subdir"):
                file = dict(language="sl", source=source, path="Movie.sl." + ext)
                self.assertEqual("covered", self.evaluate(files=[file]).status)
                self.assertEqual("external_disabled", self.evaluate(files=[file], external_text=False).reason)
                file["normalized_flags"] = ["forced"]
                self.assertEqual("forced", self.evaluate(files=[file]).reason)
                file["normalized_flags"] = ["hi"]
                self.assertEqual("covered", self.evaluate(files=[file]).status)
                self.assertEqual("hearing_impaired", self.evaluate(files=[file], hearing_impaired=False).reason)

    def test_incomplete_evidence_requires_review(self):
        self.assertEqual(Coverage("review", "language_only"), self.evaluate())
        self.assertEqual("review", self.evaluate(files=[dict(language="sl", path="Film.sl.sub")]).status)
        self.assertEqual("unknown_codec", self.evaluate(tracks=[dict(language="sl")]).reason)
        self.assertEqual("unknown_flags", self.evaluate(tracks=[dict(language="sl", kind="text")]).reason)
        self.assertEqual({}, evaluate_coverage({"subtitle_languages": ["und", "", None]}))

    def test_embedded_only_does_not_count_external_alternatives(self):
        media = dict(subtitle_languages=["en", "sl"], embedded_subtitle_languages=["en-GB"],
                     subtitles=[dict(language="sl")])
        self.assertEqual({"en-gb"}, set(evaluate_coverage(media, include_external=False)))

    def test_explicit_regions_are_distinct_but_generic_language_matches(self):
        media = dict(subtitle_languages=["pt-BR"])
        self.assertEqual("has", coverage_status(media, ["pt"]))
        self.assertEqual("missing", coverage_status(media, ["pt-PT"]))
        self.assertEqual("partial", coverage_status(media, ["pt-BR", "pt-PT"]))

    def test_at_least_one_source_is_required(self):
        with self.assertRaises(ValueError):
            CoverageRules(embedded_text=False, external_text=False)
