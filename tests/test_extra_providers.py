"""Offline provider registration, search and archive fixtures."""

import json
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from babelfish import Language
from subliminal.exceptions import AuthenticationError, ConfigurationError, DownloadLimitExceeded, ProviderError
from subliminal.extensions import get_default_providers, provider_manager
from subliminal.video import Episode, Movie

from execution import extra_providers
from execution.extra_providers import SloPodnapisiProvider, SubDLProvider, TitloviProvider
from execution.subtitle_quality import evaluate_candidate

EN, SL, HR = Language("eng"), Language("slv"), Language("hrv")
TEXT = b"1\n00:00:00,500 --> 00:00:01,500\nHello\n"
TOKEN = {"Token": "token-secret", "UserId": 193}
TITLE = {"name": "Film", "type": "movie", "year": 2020, "imdb_id": "tt0000123"}
SLO_SITE = "https://en.slo-podnapisi.net"
SLO_ARCHIVE = "/prenesi-podnapis/prenos/0123456789abcdef0123456789abcdef.zip/"


def slo_row(flag="slo", *, name="Film", year=2020, season=None, episode=None, site=SLO_SITE):
    tv = season is not None
    fields = f"""
        <span class="podnapisi_naslov_text_sezona">Season:<span class="crna_barva"> {season}</span></span>
        <span class="podnapisi_naslov_text_epizoda">Episode:<span class="crna_barva">{episode}</span></span>
    """ if tv else ""
    return f"""
        <div class="podnapisi_okno_podatki">
          <span class="podnapisi_podnapis_text_levo">
            <a href="{site}/info/p/123/l/{year}/i/{name.lower()}/">{name} ({year})</a>
          </span>
          <img class="podnapisi_jezik_slikca" src="{SLO_SITE}/nastavitve/slike/{flag}.png">
          <span class="podnapisi_naslov_text_fps">23,976</span>
          {fields}
          <span class="podnapisi_naslov_text_relese_ce_{'je_sezona' if tv else 'ni_sezone'}">
            Release:<span class="crna_barva"> {name}.WEBRip...</span>
          </span>
        </div>""".encode()


def zipped(**entries):
    payload = BytesIO()
    with ZipFile(payload, mode="w", compression=ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return payload.getvalue()


def response(data, status=200):
    result = MagicMock(status=status)
    result.__enter__.return_value = result
    result.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return result


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.movie = Movie("movie.mkv", "Film", year=2020, external_ids={"imdb_id": "tt0000123"})
        self.show = Episode("tv.mkv", "Show", 2, 4, year=2021,
                            external_ids={"imdb_id": "tt0000987", "series_imdb_id": "tt0000765"})
        self.connection = self.enterContext(patch.object(extra_providers, "HTTPSConnection"))
        self.http = self.connection.return_value

    def params(self, index):
        return parse_qs(urlsplit(self.http.request.call_args_list[index].args[1]).query)

    def test_registration_is_opt_in_for_package_and_worker_import(self):
        extra_providers.register_extra_providers()
        extra_providers.register_extra_providers()
        self.assertNotIn("podnapisi", get_default_providers())
        self.assertNotIn("slopodnapisi", get_default_providers())
        plugin = provider_manager["slopodnapisi"].plugin
        self.assertIs(plugin, SloPodnapisiProvider)
        self.assertEqual({EN, SL, HR}, plugin.languages)
        self.assertTrue(plugin.check(self.movie) and plugin.check(self.show))
        with plugin():
            self.connection.assert_not_called()
        for name in ("titlovi", "subdl"):
            self.assertNotIn(name, get_default_providers())
            plugin = provider_manager[name].plugin
            self.assertEqual({EN, SL}, plugin.languages)
            self.assertTrue(plugin.check(self.movie) and plugin.check(self.show))
            with self.assertRaises(ConfigurationError):
                plugin()
        subprocess.run(
            [sys.executable, "-c", "import extra_providers as p; p.register_extra_providers(); "
             "assert p.provider_manager['subdl'].plugin is p.SubDLProvider; "
             "assert p.provider_manager['slopodnapisi'].plugin is p.SloPodnapisiProvider"],
            cwd=Path(__file__).resolve().parents[1] / "execution", check=True, timeout=10,
        )

    def test_slo_search_only_reads_matching_result_rows_and_supported_languages(self):
        sidebar = slo_row().replace(b"podnapisi_okno_podatki", b"sidebar")
        self.http.getresponse.side_effect = [
            response(sidebar + slo_row() + slo_row("en") + slo_row(season=1, episode=1)
                     + slo_row(site="https://example.invalid")),
            response(slo_row("hr")), response(slo_row("en")),
        ]
        languages = {SL, HR, EN, Language("deu")}
        candidates = SloPodnapisiProvider().list_subtitles(self.movie, languages)
        self.assertEqual([SL, HR, EN], [candidate.language for candidate in candidates])
        self.assertEqual(3, self.http.request.call_count)
        for i, candidate in enumerate(candidates):
            self.assertEqual({"isci": ["Film"], "l": ["2020"], "z": ["1"], "j": [str(i + 1)]}, self.params(i))
            self.assertEqual(("123", "Film.WEBRip...", 23.976), (candidate.id, candidate.release, candidate.fps))
            self.assertTrue(evaluate_candidate(candidate, self.movie, languages).eligible)
            self.assertIsNone(candidate.content)

    def test_slo_episode_checks_identity_then_downloads_selected_zip(self):
        rows = (slo_row(name="Show", year=2021, season=2, episode=4)
                + slo_row(name="Show", year=2021, season=2, episode=5) + slo_row())
        detail = f'<a class="prenesi_gumb" href="{SLO_SITE}{SLO_ARCHIVE}">Download subtitle</a>'
        self.http.getresponse.side_effect = [
            response(rows), response(detail.encode()),
            response(zipped(**{"Show.S02E04.srt": TEXT, "Show.S02E05.srt": b"wrong"})),
        ]
        with SloPodnapisiProvider() as provider:
            candidate, = provider.list_subtitles(self.show, {SL})
            self.assertEqual(1, self.http.request.call_count)
            self.assertEqual({"isci": ["Show"], "z": ["2"], "se": ["2"], "ep": ["4"], "j": ["1"]}, self.params(0))
            self.assertTrue(evaluate_candidate(candidate, self.show, {SL}).eligible)
            remake = Episode("remake.mkv", "Show", 2, 4, year=2025)
            self.assertEqual("year", evaluate_candidate(candidate, remake, {SL}).reason)
            provider.download_subtitle(candidate)
            self.assertEqual(TEXT, candidate.content)
            self.assertEqual("/info/p/123/l/2021/i/show/", self.http.request.call_args_list[1].args[1])
            self.assertEqual(SLO_ARCHIVE, self.http.request.call_args.args[1])
            self.assertEqual({"en.slo-podnapisi.net"}, {call.args[0] for call in self.connection.call_args_list})

    def test_slo_empty_search_is_distinct_from_invalid_html_or_unsafe_download(self):
        provider = SloPodnapisiProvider()
        self.http.getresponse.side_effect = [
            response(b'<span class="podnapisi_trenutno_ni_iskanega_podnapisa">No subtitles found.</span>'),
            response(b"<html>Access denied</html>"), response(slo_row()),
            response(f'<a class="prenesi_gumb" href="https://example.invalid{SLO_ARCHIVE}">Download</a>'.encode()),
            response(f'<a class="prenesi_gumb" href="{SLO_ARCHIVE}">Download</a>'.encode()),
            response(b"<html>Not a zip</html>"),
        ]
        self.assertEqual([], provider.list_subtitles(self.movie, {SL}))
        with self.assertRaises(ProviderError):
            provider.list_subtitles(self.movie, {SL})
        candidate, = provider.list_subtitles(self.movie, {SL})
        for expected_requests in (4, 6):
            with self.assertRaises(ProviderError):
                provider.download_subtitle(candidate)
            self.assertEqual(expected_requests, self.http.request.call_count)
            self.assertIsNone(candidate.content)

    def test_titlovi_login_search_and_episode_download(self):
        episode = {"Lang": "Slovenski", "Title": "Serija AKA Show", "Season": 2, "Episode": 4,
                   "Year": 2021, "Release": "Show.S02E04.WEB", "Type": 2, "Id": 10,
                   "Link": "https://example.invalid/ignore-me"}
        data = {"SubtitleResults": [episode, dict(episode, Episode=0), dict(episode, Episode=2),
                                    dict(episode, Lang="Serbian"), dict(episode, Type=1)]}
        self.http.getresponse.side_effect = [
            response(TOKEN), response(data),
            response(zipped(**{"Show.S02E04.srt": TEXT, "Show.S02E05.srt": b"wrong"})),
        ]
        with TitloviProvider("user", "secret") as provider:
            candidate, = provider.list_subtitles(self.show, {EN, SL})
            self.assertEqual(2, self.http.request.call_count)
            self.assertEqual("POST", self.http.request.call_args_list[0].args[0])
            self.assertEqual(["English|Slovenian"], self.params(1)["lang"])
            self.assertEqual(["4"], self.params(1)["episode"])
            self.assertEqual([TOKEN["Token"]], self.params(1)["token"])
            self.assertEqual(SL, candidate.language)
            self.assertTrue(evaluate_candidate(candidate, self.show, {SL}).eligible)
            provider.download_subtitle(candidate)
            self.assertEqual(TEXT, candidate.content)
            self.assertEqual("titlovi.com", self.connection.call_args.args[0])
            self.assertEqual({"type": ["2"], "mediaid": ["10"]}, self.params(2))
        self.assertIsNone(provider.token)

    def test_titlovi_movie_respects_response_year_and_title(self):
        movie = {"Lang": "English", "Type": 1, "Title": "Film", "Year": 2019, "Id": 11}
        self.http.getresponse.side_effect = [response(TOKEN), response({"SubtitleResults": [movie]})]
        with TitloviProvider("user", "secret") as provider:
            candidate, = provider.list_subtitles(self.movie, {EN})
            self.assertEqual(["2020"], self.params(1)["year"])
            self.assertEqual("year", evaluate_candidate(candidate, self.movie, {EN}).reason)

    def test_subdl_episode_uses_series_id_and_only_target_file(self):
        entry = {"file_n_id": "abc", "language": "EN", "season": 2, "episode": 4,
                 "name": "Show.S02E04.srt", "url": "https://example.invalid/file"}
        pack = {"full_season": True, "n_id": "123", "fps": "23.976", "hi": True,
                "unpack_files": [entry, dict(entry, episode=1), dict(entry, file_n_id="../bad")]}
        show = {"type": "tv", "name": "Show", "year": 2021, "imdb_id": "tt0000765"}
        self.http.getresponse.side_effect = [response({"results": [show], "subtitles": [pack]}), response(TEXT)]
        with SubDLProvider("api-secret") as provider:
            candidate, = provider.list_subtitles(self.show, {EN, SL})
            self.assertEqual(["tt0000765"], self.params(0)["imdb_id"])
            self.assertEqual(["en,sl"], self.params(0)["languages"])
            self.assertEqual("api-secret", self.http.request.call_args.kwargs["headers"]["X-API-Key"])
            self.assertNotIn("api-secret", self.http.request.call_args.args[1])
            self.assertEqual((23.976, True), (candidate.fps, candidate.hearing_impaired))
            self.assertIn("series_imdb_id", evaluate_candidate(candidate, self.show, {EN}).matches)
            remake = Episode("remake.mkv", "Show", 2, 4, year=2025)
            self.assertEqual("year", evaluate_candidate(candidate, remake, {EN}).reason)
            provider.download_subtitle(candidate)
            self.assertEqual(TEXT, candidate.content)
            self.assertEqual("/subtitle/123/abc", self.http.request.call_args.args[1])
            self.assertNotIn("X-API-Key", self.http.request.call_args.kwargs["headers"])

    def test_subdl_rejects_ambiguous_titles_and_respects_per_file_flags(self):
        show = {"type": "tv", "name": "Show"}
        row = {"file_n_id": "abc", "language": "EN", "forced": True, "machine_translated": True}
        pack = {"season": 2, "episode": 4, "n_id": "123", "unpack_files": [
            row, dict(row, episode=0), dict(row, season=0),
        ]}
        self.http.getresponse.side_effect = [
            response({"results": [show, dict(show, name="Other")], "subtitles": [pack]}),
            response({"results": [show], "subtitles": [pack]}),
        ]
        with SubDLProvider("key") as provider:
            self.assertEqual([], provider.list_subtitles(self.show, {EN}))
            candidate, = provider.list_subtitles(self.show, {EN})
            self.assertTrue(candidate.machine_translated)
            self.assertTrue(candidate.foreign_only)

    def test_subdl_movie_by_title_without_invented_matches(self):
        sub = {"lang": "slovenian", "n_id": 321, "release_name": "Film.2020.BluRay"}
        self.http.getresponse.side_effect = [
            response({"results": [TITLE], "subtitles": [sub]}), response(zipped(**{"Film.srt": TEXT, "readme.txt": b"ignored"}))]
        video = Movie("movie.mkv", "Film", year=2020)
        with SubDLProvider("key") as provider:
            candidate, = provider.list_subtitles(video, {SL})
            self.assertEqual(["Film"], self.params(0)["film_name"])
            result = evaluate_candidate(candidate, video, {SL})
            self.assertNotIn("imdb_id", result.matches)
            self.assertNotIn("hash", result.matches)
            self.assertGreater(result.score_raw, 193)
            provider.download_subtitle(candidate)
            self.assertTrue(candidate.is_valid())
            self.assertEqual("/api/v2/subtitles/321/download", self.http.request.call_args.args[1])

    def test_errors_are_classified_without_disclosing_credentials_or_redirecting(self):
        for status, error in ((403, AuthenticationError), (429, DownloadLimitExceeded), (302, ProviderError)):
            with self.subTest(status=status):
                self.http.getresponse.return_value = response({"error": "secret"}, status)
                self.http.reset_mock()
                with self.assertRaises(error) as caught:
                    TitloviProvider("user", "secret").initialize()
                self.assertNotIn("secret", str(caught.exception))
                self.assertEqual(1, self.http.request.call_count)
                self.http.close.assert_called_once()
        self.http.getresponse.side_effect = TimeoutError("secret")
        with self.assertRaises(TimeoutError) as caught:
            TitloviProvider("user", "secret").initialize()
        self.assertNotIn("secret", str(caught.exception))

    def test_reject_invalid_or_ambiguous_downloads_and_provider_responses(self):
        provider = SubDLProvider("key")
        sub = {"language": "EN", "n_id": "123"}
        self.http.getresponse.return_value = response({"results": [TITLE], "subtitles": [sub]})
        candidate, = provider.list_subtitles(self.movie, {EN})
        for payload in (b"PKinvalid", zipped(**{"../bad.srt": TEXT}), zipped(**{"a.srt": TEXT, "b.srt": TEXT}),
                        zipped(**{"big.srt": b"x" * (extra_providers._MAX_BYTES + 1)}),
                        b"x" * (extra_providers._MAX_BYTES + 1)):
            with self.subTest(size=len(payload)):
                self.http.getresponse.return_value = response(payload)
                with self.assertRaises(ProviderError):
                    provider.download_subtitle(candidate)
                self.assertIsNone(candidate.content)
        for data in (b"invalid", {}, {"status": False}):
            self.http.getresponse.return_value = response(data)
            with self.assertRaises(ProviderError):
                provider.list_subtitles(self.movie, {EN})
