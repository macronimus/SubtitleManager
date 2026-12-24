"""Offline selection and content checks shared by search and download workers."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import unicodedata
from dataclasses import dataclass

import srt
from pysubs2 import SSAFile
from subliminal.matches import fps_matches
from subliminal.score import compute_score as default_compute_score, get_scores, score_keys

_IDS = {"imdb_id", "tmdb_id", "tvdb_id"}
_SERIES_IDS = {"series_" + key for key in _IDS}
_EVIDENCE = score_keys | _IDS | _SERIES_IDS
_EPISODE = re.compile(r"(?i)(?<![a-z0-9])(?:s(\d{1,2})[ ._-]*e|(\d{1,2})x)(\d{1,3})(?!\d)")
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


@dataclass(frozen=True)
class CandidateEvaluation:
    score_raw: int | None
    matches: list[str]
    preference: int
    reason: str | None

    @property
    def eligible(self):
        return self.reason is None


def _number(value):
    token = str(value).strip().lower().removeprefix("tt")
    return int(token) if token.isdecimal() and len(token) < 16 else None


def _title(value):
    value = unicodedata.normalize("NFKD", str(value or "")).casefold().replace("&", "and")
    token = "".join(c for c in value if c.isalnum())
    return "" if token in {"unknown", "none", "null"} else token


def _first(obj, *keys):
    for key in keys:
        value = getattr(obj, key, None)
        if value is not None and value != "":
            return value
    return None


def _identity_reason(subtitle, video, matches):
    """Compare like-for-like fields. Episode and parent identifiers are distinct."""
    tv = bool(getattr(video, "series", None))
    kind = getattr(subtitle, "movie_kind", None)
    if kind == ("movie" if tv else "episode"):
        return "media_type"
    identity = getattr(video, "external_ids", {}) or {}
    candidate_ids = getattr(subtitle, "external_ids", {}) or {}
    exact_id = False
    for key in (_IDS | _SERIES_IDS if tv else _IDS):
        expected = _number(identity.get(key) or getattr(video, key, None))
        actual = _number(candidate_ids.get(key) or _first(subtitle, key, "movie_" + key))
        if expected and actual:
            if expected != actual:
                return "external_id"
            if key in _IDS:
                exact_id = True

    season = _number(getattr(video, "season", None))
    episodes = getattr(video, "episodes", None) or [getattr(video, "episode", None)]
    episodes = {n for x in episodes if (n := _number(x)) is not None}
    sub_season = _number(_first(subtitle, "season", "series_season"))
    sub_episode = _number(_first(subtitle, "episode", "series_episode"))
    if not tv and (sub_season or sub_episode):
        return "media_type"
    if tv and sub_season is not None and season is not None and sub_season != season:
        return "season"
    if tv and sub_episode is not None and episodes and sub_episode not in episodes:
        return "episode"

    # Podnapisi calls the series "title". Legacy OpenSubtitles and BSPlayer
    # call the individual episode "series_title", unlike OpenSubtitles.com.
    if tv:
        name = _first(subtitle, "series", "series_name")
        if getattr(subtitle, "provider_name", "") == "podnapisi":
            name = subtitle.title
        elif not hasattr(subtitle, "series_name"):
            name = name or getattr(subtitle, "series_title", None)
        titles = [video.series, *getattr(video, "alternative_series", [])]
        # movie_year on episode records can be the air year, not series debut.
        year = _number(getattr(subtitle, "series_year", None))
    else:
        name = _first(subtitle, "movie_title", "movie_name", "title")
        titles = [getattr(video, "title", None), *getattr(video, "alternative_titles", [])]
        year = _number(_first(subtitle, "movie_year", "year"))
    expected_year = _number(getattr(video, "year", None))
    labeled_year = re.search(r"\(((?:19|20)\d{2})\)\s*$", str(name or ""))
    if labeled_year:
        name = name[:labeled_year.start()]
        year = year or int(labeled_year[1])
    if expected_year and year and expected_year != year:
        return "year"
    aliases = {_title(t) for t in titles if _title(t)}
    if aliases and _title(name) and _title(name) not in aliases | {_title(" ".join(t for t in titles if t))}:
        return "series" if tv else "title"

    # A provider may advertise several compatible releases. One matching
    # episode is sufficient, but a hash must never hide an explicit conflict.
    releases = [getattr(subtitle, key, "") for key in ("release", "movie_release_name", "file_name", "filename")]
    releases.extend(getattr(subtitle, "releases", None) or [])
    release_episodes = set()
    for release in releases:
        text = str(release or "")
        for hit in _EPISODE.finditer(text):
            release_episodes.add((int(hit[1] or hit[2]), int(hit[3])))
        if not tv and expected_year:
            for hit in _YEAR.finditer(text):
                if _title(text[:hit.start()]) in aliases and int(hit[0]) != expected_year:
                    return "release_year"
    if release_episodes:
        if not tv:
            return "media_type"
        if not any((season is None or s == season) and (not episodes or e in episodes)
                   for s, e in release_episodes):
            return "release_episode"
    if (tv and episodes and not exact_id and sub_episode is None and not release_episodes
            and not matches.intersection(_IDS | {"hash", "episode", "title"})):
        return "missing_episode"
    return None


def evaluate_candidate(subtitle, video, languages, *, min_score=0, skip_wrong_fps=False,
                       language_policies=None, compute_score=None, allow_forced=False):
    """Return safe evidence and an admission reason without touching subtitle content."""
    language = str(getattr(subtitle, "language", "")).lower()
    policy = (language_policies or {}).get(language) or {}
    matches = set()
    score = None
    preference = 0
    try:
        if hasattr(subtitle, "get_matches"):
            matches = _EVIDENCE.intersection(subtitle.get_matches(video))
        score = int((compute_score or default_compute_score)(subtitle, video))
        if policy.get("min_score_percent") is not None:
            min_score = (get_scores(video)["hash"] * policy["min_score_percent"] + 99) // 100
        hi = getattr(subtitle, "hearing_impaired", None)
        if hi is not None:
            preference = {"prefer": 1, "avoid": -1}.get(policy.get("hearing_impaired"), 0) * (1 if hi else -1)
        if language not in {str(lang).lower() for lang in languages}:
            reason = "language"
        elif not allow_forced and any(getattr(subtitle, key, None) is True
                                      for key in ("foreign_only", "forced", "foreign_parts_only")):
            reason = "forced"
        elif policy.get("allow_machine_translated") is False and getattr(subtitle, "machine_translated", None) is True:
            reason = "machine_translated"
        elif skip_wrong_fps and getattr(video, "frame_rate", None) and not fps_matches(
                video, fps=getattr(subtitle, "fps", None), strict=False):
            reason = "fps"
        else:
            reason = _identity_reason(subtitle, video, matches)
            if not reason and score < min_score:
                reason = "score"
    except Exception:
        # A broken provider record must not stop other providers or expose
        # exception text containing URLs, credentials or user search terms.
        reason = "invalid_metadata"
    return CandidateEvaluation(score, sorted(matches), preference, reason)


def _encoding(content, language):
    if content.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    try:
        content.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        if language == "sl":
            # ISO-8859-2 has ŠšŽž at A9/B9/AE/BE, Windows-1250 uses C1 bytes.
            if re.search(rb"[\xa9\xb9\xae\xbe]", content) and not re.search(rb"[\x80-\x9f]", content):
                return "iso-8859-2"
            return "cp1250"
        return None


def prepare_encoding(subtitle):
    """Correct decoding before Subliminal caches subtitle.text, preserving original bytes."""
    content = getattr(subtitle, "content", None)
    if isinstance(content, bytes) and content and str(subtitle.language) == "sl":
        encoding = _encoding(content, "sl")
        if subtitle.encoding != encoding:
            subtitle.encoding = encoding
            subtitle.set_content(content, fix=False)


def subtitle_fingerprint(content: bytes | str, language: str = "") -> str:
    """Fingerprint timed content across BOM, line ending and whitespace differences."""
    if isinstance(content, bytes):
        try:
            content = content.decode(_encoding(content, language) or "cp1252")
        except UnicodeDecodeError:
            return ""
    normalized = " ".join(unicodedata.normalize("NFC", content or "").lstrip("\ufeff").split())
    return "v1:" + hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""


def subtitle_file_fingerprint(path, language):
    """Read only bounded regular subtitle files, without following a final symlink."""
    try:
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            return ""
        limit = 8 * 1024 * 1024
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        return subtitle_fingerprint(data, language) if len(data) <= limit else ""
    except (OSError, ValueError):
        return ""


# Conservative evidence for obvious mislabelling only. Avoid rejecting
# sparse dialogue, names, songs and bilingual content on weak evidence.
_WORDS = {
    "sl": set("sem ali kaj kar kako kje zakaj ker lahko tudi samo zdaj zelo bom boš bomo boste hvala prosim "
              "še če že čez nič vendar ampak nisem nisi smo bila bilo imam imaš tukaj treba kdo vse".split()),
    "en": set("the you and this that with what when your are have for can could would was were there was "
              "they from about know just want where why how here thank will don going she his them".split()),
}


def _wrong_language(dialogue, language):
    if language not in _WORDS:
        return False
    words = re.findall(r"[^\W\d_]+", dialogue.casefold())
    if len(words) < 24:
        return False
    other = _WORDS["sl" if language == "en" else "en"]
    hits = [w for w in words if w in other]
    return (len(set(hits)) >= 6 and len(hits) >= max(10, len(words) * 0.1)
            and len(hits) >= 5 * sum(w in _WORDS[language] for w in words))


def content_rejection(subtitle, video, blocked_fingerprints=None):
    """Check decoded content after Subliminal validation and before selecting a winner."""
    try:
        text = subtitle.text
        language = str(subtitle.language).lower()
        if not text or "\ufffd" in text or "\x00" in text:
            return "invalid_encoding"
        blocked = (blocked_fingerprints or {}).get(language)
        target = subtitle.get_path(video) if hasattr(subtitle, "get_path") else None
        existing = subtitle_file_fingerprint(target, language) if target else ""
        fingerprint = subtitle_fingerprint(text, language) if blocked or existing else ""
        if blocked and fingerprint in blocked:
            return "bad_sync"
        if existing and existing == fingerprint:
            return "duplicate"
        fmt = getattr(subtitle, "subtitle_format", None)
        if fmt in {None, "srt"}:
            cues = ((cue.start.total_seconds(), cue.end.total_seconds(), cue.content)
                    for cue in srt.parse(text))
        else:
            fps = getattr(subtitle, "fps", None) or getattr(video, "frame_rate", None)
            parsed = SSAFile.from_string(text, format_=fmt, fps=fps)
            cues = ((cue.start / 1000, cue.end / 1000, cue.plaintext) for cue in parsed if not cue.is_comment)
        duration = getattr(video, "duration", None)
        dialogue = []
        for start, end, line in cues:
            if start < 0 or end <= start or (duration and duration > 0 and end > duration + max(120, duration * .1)):
                return "invalid_timing"
            dialogue.append(line)
        plain = re.sub(r"<[^>\n]*>|\{\\[^}\n]*\}", "", "\n".join(dialogue))
        if not plain.strip():
            return "invalid_content"
        if _wrong_language(plain, language):
            return "content_language"
    except Exception:
        return "invalid_content"
    return None
