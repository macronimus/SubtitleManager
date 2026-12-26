"""Opt-in providers for the SubtitleManager search and download workers."""

from __future__ import annotations

import json
import re
import zlib
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
from urllib.parse import urlencode
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from babelfish import Language
from bs4 import BeautifulSoup
from subliminal.exceptions import AuthenticationError, ConfigurationError, DownloadLimitExceeded, ProviderError
from subliminal.extensions import disabled_providers, provider_manager
from subliminal.matches import guess_matches
from subliminal.providers import Provider
from subliminal.subtitle import Subtitle
from subliminal.utils import safely_guessit
from subliminal.video import Episode

RETIRED_PROVIDERS = frozenset({"podnapisi"})
_EN, _SL, _HR = Language("eng"), Language("slv"), Language("hrv")
_LANGUAGES = {"english": _EN, "slovenski": _SL, "en": _EN, "sl": _SL, "slovenian": _SL}
_MAX_BYTES = 4 * 1024 * 1024
_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


def register_extra_providers():
    """Register for catalog discovery only. Keep explicit selection mandatory."""
    providers = {"titlovi": TitloviProvider, "subdl": SubDLProvider, "slopodnapisi": SloPodnapisiProvider}
    for name in RETIRED_PROVIDERS | providers.keys():
        if name not in disabled_providers:
            disabled_providers.append(name)
    for name, cls in providers.items():
        if name not in provider_manager.names():
            provider_manager.register(f"{name} = {__name__}:{cls.__name__}")


def _request(host, path, *, params=None, method="GET", headers=None, binary=False):
    # Titlovi requires query credentials. Do not follow redirects, log HTTP
    # targets or propagate error text that might include a token or password.
    connection = HTTPSConnection(host, timeout=12)
    connection.set_debuglevel(0)
    try:
        if params:
            path += "?" + urlencode(params, doseq=True)
        connection.request(method, path, headers={"User-Agent": "SubtitleManager", **(headers or {})})
        with connection.getresponse() as response:
            if response.status in (401, 403):
                raise AuthenticationError("Credentials rejected or API access disabled")
            if response.status == 429:
                raise DownloadLimitExceeded("Provider quota exceeded")
            if response.status != 200:
                raise ProviderError(f"Unexpected provider status {response.status}")
            content = response.read(_MAX_BYTES + 1)
    except TimeoutError:
        raise TimeoutError("Provider timed out") from None
    except (OSError, HTTPException, ValueError):
        raise ConnectionError("Provider connection failed") from None
    finally:
        connection.close()
    if not content or len(content) > _MAX_BYTES:
        raise ProviderError("Empty or oversized response")
    if binary:
        return content
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        raise ProviderError("Invalid provider response") from None
    if not isinstance(data, dict) or data.get("status") is False:
        raise ProviderError("Provider search failed")
    return data


def _subtitle_bytes(payload, subtitle):
    """Allow a single unambiguous timed file. Never extract paths to disk."""
    if not payload.startswith(b"PK"):
        if payload.startswith(b"Rar!"):
            raise ProviderError("Unsupported subtitle archive")
        return payload
    try:
        with ZipFile(BytesIO(payload)) as archive:
            members = archive.infolist()
            if len(members) > 100 or sum(m.file_size for m in members) > 4 * _MAX_BYTES:
                raise ProviderError("Oversized subtitle archive")
            candidates = []
            exact = []
            for item in members:
                name = item.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/") or ":" in name:
                    raise ProviderError("Invalid archive path")
                if item.is_dir() or not name.lower().endswith((".srt", ".ass", ".ssa", ".vtt", ".sub")):
                    continue
                tag = re.search(r"(?i)(?:s(\d{1,2})e|(?<!\d)(\d{1,2})x)(\d{1,3})(?!\d)", name)
                if tag:
                    if (int(tag[1] or tag[2]), int(tag[3])) == (subtitle.season, subtitle.episode):
                        exact.append(item)
                else:
                    candidates.append(item)
            if exact:
                candidates = exact
            if len(candidates) != 1:
                raise ProviderError("No unambiguous subtitle in archive")
            entry = candidates[0]
            if entry.file_size > _MAX_BYTES or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
                raise ProviderError("Unsupported subtitle file")
            return archive.read(entry)
    except (BadZipFile, RuntimeError, OSError, ValueError, zlib.error, EOFError):
        raise ProviderError("Invalid subtitle archive") from None


def _integer(value):
    text = str(value)
    return int(text) if text.isdecimal() and len(text) <= 9 else None


def _flag(value):
    return str(value).lower() in {"1", "true", "yes"}


class _Candidate(Subtitle):
    def __init__(self, provider, sid, language, title, year, release, *, season=None, episode=None,
                 fps=None, hi=None, forced=None, machine=None, ids=None):
        super().__init__(language, str(sid), hearing_impaired=_flag(hi), foreign_only=_flag(forced),
                         fps=float(fps) if re.fullmatch(r"\d{1,3}(\.\d+)?", str(fps)) else None)
        self.provider_name = provider
        self.movie_kind = "episode" if episode is not None else "movie"
        self.series = title if episode is not None else None
        self.title = title if episode is None else None
        self.season, self.episode = season, episode
        self.year = _integer(year) or None
        self.release = str(release or "")[:512]
        self.external_ids = ids or {}
        self.machine_translated = _flag(machine) if machine is not None else None

    @property
    def info(self):
        return self.release or self.series or self.title

    def get_matches(self, video):
        matches = guess_matches(video, {"title": self.series or self.title, "year": self.year,
                                        "season": self.season, "episode": self.episode, "fps": self.fps})
        for key, value in self.external_ids.items():
            if value and str(video.external_ids.get(key)) == str(value):
                matches.add(key)
        if self.release:
            guess = safely_guessit(self.release, {"type": self.movie_kind})
            matches |= guess_matches(video, guess, partial=True)
        return matches


_SLO_HOST = "en.slo-podnapisi.net"
_SLO_LANGUAGES = {_SL: (1, "slo.png"), _HR: (2, "hr.png"), _EN: (3, "en.png")}
_SLO_INFO = re.compile(r"/info/p/([0-9]{1,9})/l/([0-9]{4})/i/[a-zA-Z0-9_-]{1,256}/")
_SLO_DOWNLOAD = re.compile(r"/prenesi-podnapis/prenos/[a-f0-9]{32}\.zip/")


def _row_text(row, selector):
    field = row.select_one(selector)
    return field.get_text(strip=True) if field else ""


class SloPodnapisiProvider(Provider):
    languages = set(_SLO_LANGUAGES)
    subtitle_class = _Candidate

    def initialize(self):
        pass

    def terminate(self):
        pass

    def list_subtitles(self, video, languages):
        tv = isinstance(video, Episode)
        params = {"isci": video.series if tv else video.title, "z": 2 if tv else 1}
        if tv:
            params.update(se=video.season, ep=video.episode)
        elif video.year:
            params["l"] = video.year
        results = []
        for language, (number, flag) in _SLO_LANGUAGES.items():
            if language not in languages:
                continue
            data = _request(_SLO_HOST, "/podnapisi/", params={**params, "j": number}, binary=True)
            page = BeautifulSoup(data, "html.parser")
            rows = page.select(".podnapisi_okno_podatki")
            if not rows and not page.select_one(".podnapisi_trenutno_ni_iskanega_podnapisa"):
                raise ProviderError("Invalid Slo-Podnapisi search response")
            for row in rows:
                link = row.select_one(".podnapisi_podnapis_text_levo a[href]")
                icon = row.select_one(".podnapisi_jezik_slikca[src]")
                if not link or not icon or not icon["src"].endswith("/" + flag):
                    continue
                path = link["href"].removeprefix(f"https://{_SLO_HOST}")
                info = _SLO_INFO.fullmatch(path)
                label = re.fullmatch(r"(.+?)\s+\(([0-9]{4})\)", link.get_text(" ", strip=True))
                if not info or not label or info[2] != label[2]:
                    continue
                season = _row_text(row, ".podnapisi_naslov_text_sezona .crna_barva")
                episode = _row_text(row, ".podnapisi_naslov_text_epizoda .crna_barva")
                if tv:
                    if (_integer(season), _integer(episode)) != (video.season, video.episode):
                        continue
                elif season or episode:
                    continue
                release = _row_text(row, ".podnapisi_naslov_text_relese_ce_je_sezona .crna_barva, "
                                         ".podnapisi_naslov_text_relese_ce_ni_sezone .crna_barva")
                fps = _row_text(row, ".podnapisi_naslov_text_fps").replace(",", ".")
                candidate = _Candidate("slopodnapisi", info[1], language, label[1], label[2], release,
                                       season=_integer(season), episode=_integer(episode), fps=fps)
                if tv:
                    candidate.series_year = candidate.year
                candidate.info_path = path
                results.append(candidate)
        return results

    def download_subtitle(self, subtitle):
        # Fetch the detail page only for a selected subtitle. Both paths are
        # restricted to the site's known routes, including the ZIP token.
        data = _request(_SLO_HOST, subtitle.info_path, binary=True)
        link = BeautifulSoup(data, "html.parser").select_one("a.prenesi_gumb[href]")
        path = link["href"].removeprefix(f"https://{_SLO_HOST}") if link else ""
        if not _SLO_DOWNLOAD.fullmatch(path):
            raise ProviderError("Invalid Slo-Podnapisi download link")
        payload = _request(_SLO_HOST, path, headers={"Referer": f"https://{_SLO_HOST}{subtitle.info_path}"},
                           binary=True)
        if not payload.startswith(b"PK"):
            raise ProviderError("Invalid Slo-Podnapisi archive")
        subtitle.content = _subtitle_bytes(payload, subtitle)


class TitloviProvider(Provider):
    languages = {_EN, _SL}
    subtitle_class = _Candidate

    def __init__(self, username=None, password=None):
        if not username or not password:
            raise ConfigurationError("Titlovi requires a username and password")
        self.username, self.password = username, password

    def initialize(self):
        data = _request("kodi.titlovi.com", "/api/subtitles/gettoken", method="POST",
                        params={"username": self.username, "password": self.password,
                                "returnStatusCode": True, "json": True})
        if not data.get("UserId") or not data.get("Token"):
            raise AuthenticationError("Titlovi API login failed")
        self.token, self.user_id = data["Token"], data["UserId"]

    def terminate(self):
        self.token = self.user_id = None

    def list_subtitles(self, video, languages):
        tv = isinstance(video, Episode)
        params = {"token": self.token, "userid": self.user_id, "json": True,
                  "returnStatusCode": True, "ignoreLangAndEpisode": False,
                  "query": video.series if tv else video.title,
                  "lang": "|".join(sorted("English" if lang == _EN else "Slovenian" for lang in languages))}
        if tv:
            params.update(type=2, season=video.season, episode=video.episode)
        elif video.year:
            params["year"] = video.year
        data = _request("kodi.titlovi.com", "/api/subtitles/search", params=params)
        if not isinstance(data.get("SubtitleResults"), list):
            raise ProviderError("Invalid Titlovi search response")
        results = []
        for row in data["SubtitleResults"]:
            if not isinstance(row, dict):
                continue
            lang = _LANGUAGES.get(str(row.get("Lang")).lower())
            kind, sid = _integer(row.get("Type")), _integer(row.get("Id"))
            if lang not in languages or not sid or kind not in ((2,) if tv else (1, 3)):
                continue
            season, episode = _integer(row.get("Season")), _integer(row.get("Episode"))
            if tv and (not episode or (season, episode) != (video.season, video.episode)):
                continue
            names = re.split(r"(?i)\s+aka\s+", str(row.get("Title") or ""))
            title = next((name for name in names if video.matches(name)), names[0])
            if not title:
                continue
            candidate = _Candidate("titlovi", sid, lang, title, row.get("Year"), row.get("Release"),
                                   season=season if tv else None, episode=episode if tv else None,
                                   fps=row.get("FPS"), hi=row.get("HearingImpaired"), forced=row.get("Forced"))
            candidate.media_type = kind
            results.append(candidate)
        return results

    def download_subtitle(self, subtitle):
        payload = _request("titlovi.com", "/download/", binary=True,
                           params={"type": subtitle.media_type, "mediaid": subtitle.id},
                           headers={"Referer": "https://titlovi.com/"})
        subtitle.content = _subtitle_bytes(payload, subtitle)


class SubDLProvider(Provider):
    languages = {_EN, _SL}
    subtitle_class = _Candidate

    def __init__(self, api_key=None):
        if not api_key:
            raise ConfigurationError("SubDL requires an API key")
        self.headers = {"X-API-Key": api_key}

    def initialize(self):
        pass

    def terminate(self):
        pass

    def list_subtitles(self, video, languages):
        tv = isinstance(video, Episode)
        prefix = "series_" if tv else ""
        params = {"type": "tv" if tv else "movie", "unpack": 1,
                  "languages": ",".join(sorted(map(str, languages)))}
        if tv:
            params.update(season=video.season, episode=video.episode)
        for key in ("imdb_id", "tmdb_id"):
            if video.external_ids.get(prefix + key):
                params[key] = video.external_ids[prefix + key]
                break
        else:
            params["film_name"] = video.series if tv else video.title
        data = _request("api.subdl.com", "/api/v2/subtitles/search", params=params, headers=self.headers)
        if not isinstance(data.get("results"), list) or not isinstance(data.get("subtitles"), list):
            raise ProviderError("Invalid SubDL search response")
        # Packs have no reliable join key when a title search returns multiple films.
        if len(data["results"]) != 1:
            return []
        identity = data["results"][0]
        if not isinstance(identity, dict) or identity.get("type") != params["type"] or not identity.get("name"):
            return []
        ids = {prefix + k: identity[k] for k in ("imdb_id", "tmdb_id") if identity.get(k)}
        title = identity["name"]
        if identity.get("original_name") and video.matches(identity["original_name"]):
            title = identity["original_name"]
        results = []
        for pack in data["subtitles"]:
            if not isinstance(pack, dict) or not isinstance(pack.get("unpack_files") or [], list):
                continue
            sid = str(pack.get("n_id") or "")
            if not _ID.fullmatch(sid):
                continue
            for row in pack.get("unpack_files") or [pack]:
                if not isinstance(row, dict):
                    continue
                lang = _LANGUAGES.get(str(row.get("language") or pack.get("language") or pack.get("lang")).lower())
                if lang not in languages:
                    continue
                season = _integer(row.get("season", pack.get("season")))
                episode = _integer(row.get("episode", pack.get("episode")))
                if tv and (not episode or (season, episode) != (video.season, video.episode)):
                    continue
                if not tv and (season or episode):
                    continue
                if _flag(pack.get("full_season")) and not row.get("file_n_id"):
                    continue
                file_id = str(row.get("file_n_id") or "")
                if file_id and not _ID.fullmatch(file_id):
                    continue
                candidate = _Candidate(
                    "subdl", f"{sid}/{file_id}" if file_id else sid, lang, title, identity.get("year"),
                    row.get("release_name") or row.get("name") or pack.get("release_name"),
                    season=season if tv else None, episode=episode if tv else None, ids=ids,
                    fps=row.get("fps", pack.get("fps")), hi=row.get("hi", pack.get("hi")),
                    forced=_flag(row.get("forced")) or _flag(pack.get("forced")),
                    machine=_flag(row.get("machine_translated")) or _flag(pack.get("machine_translated")),
                )
                if tv:
                    candidate.series_year = candidate.year
                candidate.file_name = str(row.get("name") or "")
                results.append(candidate)
        return results

    def download_subtitle(self, subtitle):
        if "/" in subtitle.id:
            payload = _request("dl.subdl.com", f"/subtitle/{subtitle.id}", binary=True)
        else:
            payload = _request("api.subdl.com", f"/api/v2/subtitles/{subtitle.id}/download",
                               headers=self.headers, binary=True)
        subtitle.content = _subtitle_bytes(payload, subtitle)
