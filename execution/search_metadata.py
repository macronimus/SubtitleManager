"""Saved per-file search identity corrections.

The scanner owns the media dictionary.  This module owns the small, pure
projection used to expose a correction and to apply it to the transient
Subliminal object immediately before provider matching.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import unicodedata
from typing import Any, Dict, Mapping, Optional


IDENTITY_KEYS = ("type", "title", "series", "year", "season", "episode")
MOVIE_KEYS = ("type", "title", "year")
EPISODE_KEYS = ("type", "series", "year", "season", "episode")
OVERRIDE_ENVELOPE_KEYS = {"version", "revision", "values", "updated_at"}
TECHNICAL_FIELDS = (
    "source", "release_group", "resolution", "streaming_service", "video_codec",
    "audio_codec", "frame_rate", "duration", "size", "use_ctime", "subtitles",
)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class SearchMetadataValidationError(ValueError):
    """Raised for malformed persisted correction records."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise SearchMetadataValidationError(f"{field} must be a string")
    value = unicodedata.normalize("NFC", value).strip()
    if not value:
        raise SearchMetadataValidationError(f"{field} must not be empty")
    if len(value) > 300:
        raise SearchMetadataValidationError(f"{field} must be at most 300 characters")
    if _CONTROL_RE.search(value) or any(unicodedata.category(char) == "Cc" for char in value):
        raise SearchMetadataValidationError(f"{field} contains a control character")
    return value


def _nullable_int(value: Any, field: str, minimum: int, maximum: int) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise SearchMetadataValidationError(f"{field} must be an integer or null")
    if not minimum <= value <= maximum:
        raise SearchMetadataValidationError(f"{field} must be between {minimum} and {maximum}")
    return value


def _required_int(value: Any, field: str, minimum: int, maximum: int) -> int:
    result = _nullable_int(value, field, minimum, maximum)
    if result is None:
        raise SearchMetadataValidationError(f"{field} is required")
    return result


def canonical_identity_text(value: Any) -> str:
    """Canonical comparison form: NFC, trimmed, collapsed whitespace, casefolded."""
    if value is None:
        return ""
    return " ".join(unicodedata.normalize("NFC", str(value)).strip().split()).casefold()


def normalize_identity_values(value: Mapping[str, Any], *, allow_video: bool = False) -> Dict[str, Any]:
    """Validate and return a complete six-field identity projection."""
    if not isinstance(value, Mapping):
        raise SearchMetadataValidationError("search metadata values must be an object")
    raw = dict(value)
    media_type = raw.get("type")
    if not isinstance(media_type, str):
        raise SearchMetadataValidationError("type must be a string")
    media_type = media_type.strip().lower()
    if media_type not in {"movie", "episode"} and not (allow_video and media_type == "video"):
        raise SearchMetadataValidationError("type must be movie or episode")
    if media_type == "movie":
        expected = set(MOVIE_KEYS)
        if set(raw) != expected:
            raise SearchMetadataValidationError("movie search metadata has invalid fields")
        return {
            "type": "movie",
            "title": _text(raw.get("title"), "title"),
            "series": None,
            "year": _nullable_int(raw.get("year"), "year", 1800, 2199),
            "season": None,
            "episode": None,
        }
    if media_type == "episode":
        expected = set(EPISODE_KEYS)
        if set(raw) != expected:
            raise SearchMetadataValidationError("episode search metadata has invalid fields")
        return {
            "type": "episode",
            "title": None,
            "series": _text(raw.get("series"), "series"),
            "year": _nullable_int(raw.get("year"), "year", 1800, 2199),
            "season": _required_int(raw.get("season"), "season", 0, 999),
            "episode": _required_int(raw.get("episode"), "episode", 1, 9999),
        }
    # This branch is only used to normalize detected rows.
    return {
        "type": "video", "title": None, "series": None, "year": None,
        "season": None, "episode": None,
    }


def canonicalize_override_values(value: Mapping[str, Any]) -> Dict[str, Any]:
    """Validate a request value while retaining the submitted display case."""
    normalized = normalize_identity_values(value)
    if normalized["type"] == "movie":
        return {"type": "movie", "title": normalized["title"], "year": normalized["year"]}
    return {
        "type": "episode", "series": normalized["series"], "year": normalized["year"],
        "season": normalized["season"], "episode": normalized["episode"],
    }


def normalize_search_override_envelope(value: Any, *, allow_none: bool = True) -> Optional[Dict[str, Any]]:
    """Validate a persisted correction envelope without adopting old opaque data."""
    if value is None and allow_none:
        return None
    if not isinstance(value, Mapping):
        raise SearchMetadataValidationError("search_overrides must be an object")
    raw = dict(value)
    if set(raw) != OVERRIDE_ENVELOPE_KEYS:
        raise SearchMetadataValidationError("search_overrides must contain exactly version, revision, values, and updated_at")
    if isinstance(raw.get("version"), bool) or not isinstance(raw.get("version"), int) or raw.get("version") != 1:
        raise SearchMetadataValidationError("search_overrides version must be 1")
    revision = raw.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise SearchMetadataValidationError("search_overrides revision must be a positive integer")
    values = raw.get("values")
    normalized_values = None if values is None else canonicalize_override_values(values)
    updated_at = raw.get("updated_at")
    if updated_at is not None and (not isinstance(updated_at, str) or not updated_at.strip()):
        raise SearchMetadataValidationError("search_overrides updated_at must be a string or null")
    return {
        "version": 1,
        "revision": revision,
        "values": normalized_values,
        "updated_at": updated_at.strip() if isinstance(updated_at, str) else None,
    }


def detected_identity(media: Mapping[str, Any]) -> Dict[str, Any]:
    media_type = str(media.get("type") or "video").strip().lower()
    if media_type not in {"movie", "episode"}:
        media_type = "video"
    return {
        "type": media_type,
        "title": str(media.get("title") or "").strip() or None if media_type == "movie" else None,
        "series": str(media.get("series") or "").strip() or None if media_type == "episode" else None,
        "year": media.get("year") if media_type in {"movie", "episode"} else None,
        "season": media.get("season") if media_type == "episode" else None,
        "episode": media.get("episode") if media_type == "episode" else None,
    }


def _identity_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return all(
        canonical_identity_text(left.get(key)) == canonical_identity_text(right.get(key))
        if key in {"title", "series"}
        else left.get(key) == right.get(key)
        for key in IDENTITY_KEYS
    )


def effective_identity(media: Mapping[str, Any], envelope: Any = None) -> Dict[str, Any]:
    detected = detected_identity(media)
    try:
        parsed = normalize_search_override_envelope(envelope)
    except SearchMetadataValidationError:
        parsed = None
    if not parsed or parsed.get("values") is None:
        return detected
    values = normalize_identity_values(parsed["values"])
    return values


def identity_safety(detected: Mapping[str, Any], effective: Mapping[str, Any]) -> Dict[str, Any]:
    changed = not _identity_equal(detected, effective)
    suppressed: set[str] = set()
    if not changed:
        return {"identity_changed": False, "suppressed_external_ids": [], "hash_lookup_suppressed": False}
    detected_type = detected.get("type")
    effective_type = effective.get("type")
    if detected_type == "movie" and effective_type == "movie":
        if (
            canonical_identity_text(detected.get("title")) != canonical_identity_text(effective.get("title"))
            or detected.get("year") != effective.get("year")
        ):
            suppressed.update({"imdb_id", "tmdb_id"})
    elif detected_type == "episode" and effective_type == "episode":
        series_same = canonical_identity_text(detected.get("series")) == canonical_identity_text(effective.get("series"))
        year_same = detected.get("year") == effective.get("year")
        if series_same and year_same:
            suppressed.update({"imdb_id", "tmdb_id", "tvdb_id"})
        else:
            suppressed.update({
                "imdb_id", "tmdb_id", "tvdb_id", "series_imdb_id", "series_tmdb_id", "series_tvdb_id",
            })
    else:
        suppressed.update({
            "imdb_id", "tmdb_id", "tvdb_id", "series_imdb_id", "series_tmdb_id", "series_tvdb_id",
        })
    return {
        "identity_changed": True,
        "suppressed_external_ids": sorted(suppressed),
        "hash_lookup_suppressed": True,
    }


def _display_name(identity: Mapping[str, Any], fallback: str = "") -> str:
    if identity.get("type") == "movie":
        title = str(identity.get("title") or fallback).strip()
        year = identity.get("year")
        return f"{title} ({year})" if title and year is not None else title
    if identity.get("type") == "episode":
        series = str(identity.get("series") or fallback).strip()
        season, episode = identity.get("season"), identity.get("episode")
        if series and season is not None and episode is not None:
            return f"{series} S{int(season):02d}E{int(episode):02d}"
        return series
    return fallback


def project_effective_media(media: Mapping[str, Any], envelope: Any = None) -> Dict[str, Any]:
    """Deep-copy a library row and apply only the active identity correction."""
    source = copy.deepcopy(dict(media))
    parsed = normalize_search_override_envelope(envelope)
    original_detected = detected_identity(source)
    effective = effective_identity(source, parsed)
    safety = identity_safety(original_detected, effective)
    if parsed and parsed.get("values") is not None:
        source.update({
            "type": effective["type"], "title": effective.get("title"), "series": effective.get("series"),
            "year": effective.get("year"), "season": effective.get("season"), "episode": effective.get("episode"),
            "display_name": _display_name(effective, str(source.get("display_name") or source.get("name") or "")),
        })
        if effective["type"] == "episode":
            source["title"] = None
        if safety["identity_changed"]:
            for field in safety["suppressed_external_ids"]:
                source[field] = None
            detected_type = original_detected.get("type")
            if effective["type"] == "movie" and detected_type == "movie":
                source["alternative_titles"] = []
                source["country"] = None
            elif effective["type"] == "episode" and detected_type == "episode":
                same_series = canonical_identity_text(original_detected.get("series")) == canonical_identity_text(effective.get("series"))
                same_year = original_detected.get("year") == effective.get("year")
                source["title"] = None
                source["alternative_titles"] = []
                if not (same_series and same_year):
                    source["alternative_series"] = []
                    source["country"] = None
            else:
                source["alternative_titles"] = []
                source["alternative_series"] = []
                source["country"] = None
                source["title"] = None
    return source


def build_search_metadata(media: Mapping[str, Any], envelope: Any = None, *, path: Optional[str] = None) -> Dict[str, Any]:
    parsed = normalize_search_override_envelope(envelope)
    detected = detected_identity(media)
    effective = effective_identity(media, parsed)
    path_value = str(path or media.get("path") or "").strip()
    fingerprint = {
        "size": media.get("_scan_fingerprint_size", media.get("size")),
        "mtime": media.get("_scan_fingerprint_mtime", media.get("modified_time")),
    }
    token_payload = {
        "path": os.path.normcase(os.path.normpath(path_value)) if path_value else "",
        "revision": int(parsed.get("revision", 0)) if parsed else 0,
        "values": parsed.get("values") if parsed else None,
        "detected": detected,
        "fingerprint": fingerprint,
    }
    token = hashlib.sha256(json.dumps(token_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return {
        "path": path_value,
        "revision": token,
        "has_override": bool(parsed and parsed.get("values") is not None),
        "updated_at": parsed.get("updated_at") if parsed else None,
        "detected": detected,
        "effective": effective,
        "overrides": copy.deepcopy(parsed.get("values")) if parsed and parsed.get("values") is not None else None,
        "search_safety": identity_safety(detected, effective),
    }


def _technical_kwargs(video: Any, fallback: Optional[Mapping[str, Any]] = None, *, hashes: Any = None) -> Dict[str, Any]:
    source = fallback if isinstance(fallback, Mapping) else video
    kwargs: Dict[str, Any] = {}
    for field in TECHNICAL_FIELDS:
        value = getattr(source, field, None) if not isinstance(source, Mapping) else source.get(field)
        if value is not None:
            kwargs[field] = copy.deepcopy(value)
    if hashes is not None:
        kwargs["hashes"] = copy.deepcopy(hashes)
    return kwargs


def video_identity(video: Any) -> Dict[str, Any]:
    if video.__class__.__name__.lower() == "movie":
        return {"type": "movie", "title": getattr(video, "title", None), "series": None, "year": getattr(video, "year", None), "season": None, "episode": None}
    if video.__class__.__name__.lower() == "episode":
        return {"type": "episode", "title": None, "series": getattr(video, "series", None), "year": getattr(video, "year", None), "season": getattr(video, "season", None), "episode": getattr(video, "episode", None)}
    return {key: ("video" if key == "type" else None) for key in IDENTITY_KEYS}


def apply_search_metadata_to_video(video: Any, envelope: Any = None) -> Any:
    """Return a fresh Subliminal object with the active correction applied."""
    parsed = normalize_search_override_envelope(envelope)
    if not parsed or parsed.get("values") is None:
        return video
    values = normalize_identity_values(parsed["values"])
    detected = video_identity(video)
    safety = identity_safety(detected, values)
    if (
        values["type"] == "episode"
        and video.__class__.__name__.lower() == "episode"
        and list(getattr(video, "episodes", []) or []) != [values["episode"]]
    ):
        safety = {
            "identity_changed": True,
            "suppressed_external_ids": ["imdb_id", "tmdb_id", "tvdb_id"],
            "hash_lookup_suppressed": True,
        }
    hashes = getattr(video, "hashes", None)
    if safety["hash_lookup_suppressed"]:
        hashes = {}
    kwargs = _technical_kwargs(video, hashes=hashes)
    for key in ("size", "frame_rate", "duration"):
        if key in kwargs and kwargs[key] is None:
            kwargs.pop(key, None)
    external_ids = getattr(video, "external_ids", {})
    if values["type"] == "movie":
        preserve = not safety["identity_changed"]
        kwargs.update({
            "title": values["title"], "year": values["year"],
            "country": getattr(video, "country", None) if preserve else None,
            "external_ids": dict(external_ids) if preserve else {},
            "alternative_titles": list(getattr(video, "alternative_titles", []) or []) if preserve else [],
        })
        from subliminal.video import Movie
        return Movie(str(getattr(video, "name", "")), **kwargs)
    preserve_series = not safety["identity_changed"] or (
        detected.get("type") == "episode"
        and canonical_identity_text(detected.get("series")) == canonical_identity_text(values.get("series"))
        and detected.get("year") == values.get("year")
    )
    preserve_original_series = (
        detected.get("type") == "episode"
        and canonical_identity_text(detected.get("series")) == canonical_identity_text(values.get("series"))
        and detected.get("year") == values.get("year")
    )
    kwargs.update({
        "series": values["series"], "season": values["season"], "episodes": [values["episode"]],
        "year": values["year"], "title": getattr(video, "title", None) if not safety["identity_changed"] else None,
        "original_series": (
            getattr(video, "original_series", None)
            if preserve_original_series
            else values["year"] is None
        ),
        "external_ids": {
            key: value for key, value in external_ids.items()
            if not safety["identity_changed"] or (preserve_series and key.startswith("series_"))
        },
        "alternative_series": list(getattr(video, "alternative_series", []) or []) if preserve_series else [],
        "country": getattr(video, "country", None) if preserve_series else None,
    })
    from subliminal.video import Episode
    return Episode(str(getattr(video, "name", "")), **kwargs)


def is_recognized_parse_failure(exc: BaseException) -> bool:
    # Subliminal raises GuessingError for a filename that does not contain
    # enough metadata. GuessIt's GuessitException is an internal-error
    # wrapper, even though it is commonly rendered with a ``guessit`` message;
    # accepting it here would hide parser failures as a successful fallback.
    try:
        from subliminal.exceptions import GuessingError
    except ImportError:  # pragma: no cover - subliminal is a runtime dependency
        return False
    if not isinstance(exc, GuessingError):
        return False
    message = str(exc or "").strip().lower()
    prefix = "insufficient data to process the guess"
    return message == prefix or message.startswith(prefix + " for ")


def build_parse_failure_video(path: str, envelope: Any, fallback: Optional[Mapping[str, Any]] = None) -> Any:
    """Build a corrected object only for a known filename-guess failure."""
    parsed = normalize_search_override_envelope(envelope)
    if not parsed or parsed.get("values") is None:
        raise SearchMetadataValidationError("an active correction is required")
    if not os.path.isfile(path):
        raise OSError("media file is not a readable regular file")
    values = normalize_identity_values(parsed["values"])
    try:
        stat = os.stat(path)
        # A regular-file check is not enough to prove that a parser fallback
        # may safely search the media.  Probe the actual read handle so
        # permission/lock failures remain failures instead of being masked.
        with open(path, "rb") as media_file:
            media_file.read(0)
    except OSError:
        raise
    kwargs = _technical_kwargs({}, fallback if isinstance(fallback, Mapping) else None)
    kwargs["size"] = int(stat.st_size)
    kwargs.pop("hashes", None)
    kwargs["name"] = path
    if values["type"] == "movie":
        from subliminal.video import Movie
        kwargs.update(title=values["title"], year=values["year"], alternative_titles=[])
        return Movie(path, **{key: value for key, value in kwargs.items() if key != "name"})
    from subliminal.video import Episode
    kwargs.update(
        series=values["series"], season=values["season"], episodes=[values["episode"]],
        year=values["year"], title=None, original_series=values["year"] is None,
        alternative_series=[],
    )
    return Episode(path, **{key: value for key, value in kwargs.items() if key != "name"})


# Short aliases make the execution boundary easy to discover for callers and tests.
apply_search_override_to_video = apply_search_metadata_to_video
build_effective_media = project_effective_media
build_search_metadata_projection = build_search_metadata


__all__ = [
    "IDENTITY_KEYS", "SearchMetadataValidationError", "canonical_identity_text",
    "canonicalize_override_values", "normalize_identity_values", "normalize_search_override_envelope",
    "detected_identity", "effective_identity", "identity_safety", "project_effective_media",
    "build_search_metadata", "video_identity", "apply_search_metadata_to_video",
    "apply_search_override_to_video", "is_recognized_parse_failure", "build_parse_failure_video",
]
