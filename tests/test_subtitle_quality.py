"""Offline admission, fallback and timed subtitle fixtures using Subliminal 2.8."""

import unittest
from unittest.mock import Mock

from babelfish import Language
from subliminal.providers.opensubtitles import OpenSubtitlesSubtitle
from subliminal.providers.opensubtitlescom import OpenSubtitlesComSubtitle
from subliminal.providers.podnapisi import PodnapisiSubtitle
from subliminal.subtitle import Subtitle
from subliminal.video import Episode, Movie

from execution.provider_diagnostics import DiagnosticProviderPool, ProviderDiagnosticsRecorder, diagnostics_from_events
from execution.subtitle_quality import evaluate_candidate, subtitle_fingerprint

EN, SL = Language("eng"), Language("slv")
ENGLISH = "Where are you going and what do you want from the man who was just here with you? I know this is what they want."
SLOVENE = "Kaj lahko zdaj še naredim? Nisem vedel, da si tukaj. Zakaj nisi povedal, da smo že doma in da bomo lahko vse naredili skupaj?"


def timed(text, encoding="utf-8"):
    return f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n\n".encode(encoding)


class Fixture(Subtitle):
    provider_name = "fixture"

    def __init__(self, number, language=EN, *, body=None, matches=("hash",), **kwargs):
        super().__init__(language, str(number), **kwargs)
        self.body = timed("Hello") if body is None else body
        self.matches = matches

    def get_matches(self, video):
        return set(self.matches)


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.movie = Movie("film.mkv", "Film", year=2020, external_ids={"imdb_id": "tt0000123"},
                           alternative_titles=["Drugi naslov"], duration=7200, frame_rate=24)
        self.show = Episode("tv.mkv", "Show", 1, 4, year=2018, alternative_series=["Serija"],
                            external_ids={"series_tmdb_id": "47", "imdb_id": "tt0000987"})
        self.recorder = ProviderDiagnosticsRecorder(emit_events=False)
        self.calls = []

    def choose(self, *candidates, languages=(EN,), video=None, options=None, **kwargs):
        def download(subtitle):
            self.calls.append(subtitle.id)
            subtitle.content = subtitle.body

        with DiagnosticProviderPool(providers=["fixture", "other"], recorder=self.recorder, **kwargs) as pool:
            for provider in pool.providers:
                pool.initialized_providers[provider] = Mock(download_subtitle=download)
            return pool.download_best_subtitles(candidates, video or self.movie, set(languages), **(options or {}))

    def test_explicit_movie_conflicts_override_hash_and_missing_metadata_does_not(self):
        for key, value, reason in [
            ("movie_kind", "episode", "media_type"), ("series_episode", 1, "media_type"),
            ("movie_imdb_id", "tt0000456", "external_id"), ("movie_title", "Other film", "title"),
            ("movie_year", 2019, "year"), ("release", "Film.2019.WEB", "release_year"),
            ("filename", "Film.S01E04.srt", "media_type"),
        ]:
            with self.subTest(key=key):
                candidate = Fixture(key)
                setattr(candidate, key, value)
                result = evaluate_candidate(candidate, self.movie, {EN})
                self.assertEqual((reason, 323, ["hash"]), (result.reason, result.score_raw, result.matches))
        good = Fixture("good")
        good.movie_title = "DRUGI.NASLOV (2020)"
        good.movie_imdb_id = 123
        self.assertEqual([good], self.choose(Fixture("wrong", SL), good))
        self.assertEqual(["good"], self.calls)

    def test_real_episode_adapters_and_distinct_parent_ids(self):
        for sub in (
            OpenSubtitlesSubtitle(EN, "a", movie_kind="episode", movie_name='"Show" Part 4',
                                  series_episode=4, series_season=1, movie_year=2022),
            OpenSubtitlesComSubtitle(EN, "b", movie_kind="episode", series_title="Serija", movie_title="Part 4",
                                     series_episode=4, series_season=1, movie_year=2022, series_tmdb_id=47,
                                     movie_imdb_id="tt0000987"),
            PodnapisiSubtitle(SL, "c", title="Serija", season=1, episode=4, releases=["Show.S01E04.WEB"]),
        ):
            with self.subTest(sub.provider_name):
                result = evaluate_candidate(sub, self.show, {EN, SL})
                self.assertIsNone(result.reason)
                self.assertIn("episode", result.matches)
        for key, value, reason in [
            ("movie_kind", "movie", "media_type"), ("season", 2, "season"), ("episode", 7, "episode"),
            ("series_title", "Another show", "series"), ("series_tmdb_id", 48, "external_id"),
            ("movie_imdb_id", "tt0000988", "external_id"), ("release", "Show.S01E05.WEB", "release_episode"),
            ("file_name", "Show.2x04.srt", "release_episode"),
        ]:
            with self.subTest(key=key):
                candidate = Fixture(key)
                setattr(candidate, key, value)
                self.assertEqual(reason, evaluate_candidate(candidate, self.show, {EN}).reason)

    def test_series_only_evidence_and_scoring_error_never_downloaded(self):
        series = Fixture("series", matches=["series", "year", "country"])
        broken = Fixture("broken")
        broken.get_matches = Mock(side_effect=RuntimeError("secret"))
        episode = Fixture("episode", matches=["series"])
        episode.episode = 4
        self.assertEqual([episode], self.choose(series, broken, episode, video=self.show))
        self.assertEqual(["episode"], self.calls)
        self.assertNotIn("secret", str(self.recorder.events()))
        self.assertEqual({"missing_episode": 1, "invalid_metadata": 1}, self.reasons())

    def reasons(self, provider="fixture"):
        replay = diagnostics_from_events(self.recorder.events())
        reasons = self.recorder.summary()["provider_diagnostics"][provider]["rejection_reasons"]
        self.assertEqual(reasons, replay["provider_diagnostics"][provider]["rejection_reasons"])
        return reasons

    def test_hearing_and_machine_preferences_are_per_language_and_keep_scores(self):
        standard = Fixture(1, SL, matches=["title"])
        hi = Fixture(2, SL, matches=["title"], hearing_impaired=True)
        machine = Fixture(3, SL)
        machine.machine_translated = True
        en = Fixture(4, matches=["title"])
        for preference, expected in (("prefer", hi), ("avoid", standard), ("any", standard)):
            policies = {"sl": {"hearing_impaired": preference, "allow_machine_translated": False,
                               "min_score_percent": 50}}
            with self.subTest(preference):
                self.assertEqual([expected], self.choose(machine, standard, hi, en, languages=(EN, SL),
                                                         language_policies=policies, options={"min_score": 220}))
                self.assertEqual(162, evaluate_candidate(hi, self.movie, {SL}, language_policies=policies).score_raw)
        self.assertEqual({"machine_translated": 3, "score": 3}, self.reasons())

    def test_subliminal_categories_ignore_and_only_one(self):
        forced = Fixture(1, foreign_only=True)
        normal = Fixture(2)
        other = Fixture(3, SL)
        self.assertEqual([other], self.choose(forced, normal, other, languages=(SL, EN),
                                              options={"ignore_subtitles": ["2"], "only_one": True}))
        self.assertEqual({"forced": 1}, self.reasons())
        self.assertEqual([forced], self.choose(forced, normal, options={"subtitle_categories": "fo"}))

    def test_invalid_timing_and_language_rejections_fall_back_for_each_language(self):
        reversed_time = Fixture(1, body=timed("Hey").replace(b"03,000", b"01,000"))
        too_late = Fixture(2, body=timed("Hey").replace(b"00:00:", b"05:00:"))
        wrong_sl, wrong_en = Fixture(3, SL, body=timed(ENGLISH)), Fixture(4, body=timed(SLOVENE))
        sl, en = Fixture(5, SL, body=timed(SLOVENE)), Fixture(6, body=timed(ENGLISH))
        self.assertEqual([sl, en], self.choose(reversed_time, too_late, wrong_sl, wrong_en, sl, en, languages=(SL, EN)))
        self.assertEqual({"invalid_timing": 2, "content_language": 2}, self.reasons())

    def test_preserve_slovene_diacritics_and_bytes_across_encodings(self):
        text = "Čez cesto šel je Žan. Že čakaš? Še žejo imam."
        for encoding in ("utf-8-sig", "cp1250", "iso8859-2"):
            with self.subTest(encoding=encoding):
                sub = Fixture(1, SL, body=timed(text, encoding), encoding="latin-1")
                self.assertEqual([sub], self.choose(sub, languages=(SL,)))
                self.assertEqual(sub.body, sub.content)
                self.assertIn(text, sub.text)
                self.assertEqual(subtitle_fingerprint(timed(text)), subtitle_fingerprint(sub.content, "sl"))

    def test_bad_sync_cross_provider_and_manual_selection_no_fallback(self):
        bad = Fixture(1, body=timed("Hello", "utf-8-sig").replace(b"\n", b"\r\n"))
        duplicate = Fixture(2, body=timed("  Hello   "))
        duplicate.provider_name = "other"
        shifted = Fixture(3, body=timed("Hello").replace(b"03,000", b"04,000"))
        sl = Fixture(4, SL)
        blocked = {"en": [subtitle_fingerprint(timed("Hello"))]}
        self.assertEqual([shifted, sl], self.choose(bad, duplicate, shifted, sl, languages=(EN, SL),
                                                    blocked_fingerprints=blocked))
        self.assertEqual({"bad_sync": 1}, self.reasons("other"))
        self.calls.clear()
        self.assertEqual([], self.choose(bad, duplicate, shifted, blocked_fingerprints=blocked,
                                         selected_candidate=("other", "2")))
        self.assertEqual(["2"], self.calls)

    def test_webvtt_and_ambiguous_short_dialogue_allowed(self):
        sub = Fixture(1, SL, body=b"WEBVTT\n\n00:00:00.500 --> 00:00:01.500\nHello!\n")
        self.assertEqual([sub], self.choose(sub, languages=(SL,)))
