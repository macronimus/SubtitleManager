"""Pure, read-only helpers for subtitle inventory reconciliation.

The repair workflow deliberately keeps filesystem discovery and JSON mutation in
the backend.  This module contains the small deterministic pieces shared by
scan reconciliation, preview generation, and tests: path containment, exact
identity indexes, status classification, and metadata-only merge helpers.
"""

from __future__ import annotations

import copy
import hashlib
import os
import stat as stat_module
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple


REASON_CODES = frozenset(
    {
        "present",
        "media_missing",
        "subtitle_missing",
        "both_missing",
        "root_unavailable",
        "root_not_configured",
        "scan_incomplete",
        "scan_required",
        "ambiguous_media",
        "ambiguous_subtitle",
        "insufficient_identity",
        "source_still_exists",
        "destination_conflict",
        "no_candidate",
        "unique_match",
    }
)


def normalize_path(path: Any, *, normcase: Callable[[str], str] = os.path.normcase) -> str:
    """Return a stable native path without relying on textual prefixes."""
    value = str(path or "").strip()
    if not value:
        return ""
    return normcase(os.path.normpath(value)).rstrip("\\/") or os.path.sep


def is_within(path: Any, root: Any, *, normcase: Callable[[str], str] = os.path.normcase) -> bool:
    """Check containment with ``commonpath`` and tolerate drive mismatches."""
    child = normalize_path(path, normcase=normcase)
    parent = normalize_path(root, normcase=normcase)
    if not child or not parent:
        return False
    try:
        return os.path.commonpath([child, parent]) == parent
    except (ValueError, OSError):
        return False


def safe_realpath(path: Any, *, realpath: Callable[[str], str] = os.path.realpath) -> str:
    try:
        return normalize_path(realpath(str(path or "")))
    except (OSError, ValueError, TypeError):
        return ""


def _basename(path: Any) -> str:
    return os.path.basename(str(path or "").replace("\\", os.sep))


def _positive_size(value: Any) -> Optional[int]:
    try:
        size = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return size if size > 0 else None


def canonical_language(value: Any) -> str:
    token = str(value or "").strip().lower().replace("_", "-")
    if not token:
        return "und"
    # Keep this intentionally conservative.  ``en-US`` and ``en`` are not
    # interchangeable evidence unless the scanner has already canonicalised it.
    return token


def media_identity(media: Mapping[str, Any]) -> Tuple[str, Optional[int]]:
    """Build the exact release basename/positive-size identity key."""
    return _basename(media.get("path")), _positive_size(media.get("size"))


def build_media_index(
    media_files: Iterable[Mapping[str, Any]],
    *,
    normcase: Callable[[str], str] = os.path.normcase,
) -> Dict[Tuple[str, int], Set[str]]:
    """Index every regular media path by full basename and positive size."""
    index: Dict[Tuple[str, int], Set[str]] = {}
    for media in media_files or []:
        if not isinstance(media, Mapping):
            continue
        if media.get("is_regular") is False or media.get("regular") is False:
            continue
        path = normalize_path(media.get("path"), normcase=normcase)
        basename = _basename(media.get("path"))
        size = _positive_size(media.get("size"))
        if not path or not basename or size is None:
            continue
        index.setdefault((normcase(basename), size), set()).add(path)
    return index


def build_subtitle_index(
    subtitles: Iterable[Mapping[str, Any]],
    *,
    normcase: Callable[[str], str] = os.path.normcase,
) -> Dict[Tuple[str, str, str], Set[str]]:
    """Index exact subtitle basenames/languages associated with media paths."""
    index: Dict[Tuple[str, str, str], Set[str]] = {}
    for subtitle in subtitles or []:
        if not isinstance(subtitle, Mapping):
            continue
        if subtitle.get("is_regular") is False or subtitle.get("regular") is False:
            continue
        media_path = normalize_path(subtitle.get("media_path"), normcase=normcase)
        subtitle_path = normalize_path(subtitle.get("path"), normcase=normcase)
        basename = _basename(subtitle.get("path"))
        if not media_path or not subtitle_path or not basename:
            continue
        key = (media_path, normcase(basename), canonical_language(subtitle.get("language")))
        index.setdefault(key, set()).add(subtitle_path)
    return index


def deterministic_candidate_id(*parts: Any) -> str:
    """Return an opaque token-local style ID suitable for deterministic tests."""
    seed = "\x1f".join(str(part or "") for part in parts)
    return hashlib.sha256(seed.encode("utf-8", "surrogatepass")).hexdigest()[:32]


def classify_status(
    *,
    media_exists: Optional[bool],
    subtitle_exists: Optional[bool],
    source_accessible: bool = True,
    configured: bool = True,
    conflict: bool = False,
    ambiguous: bool = False,
    reason: Optional[str] = None,
) -> Tuple[str, str]:
    """Apply the contract's status precedence to read-only evidence."""
    if conflict:
        return "needs_review", "destination_conflict"
    if not source_accessible:
        return "source_unavailable", reason or "root_unavailable"
    if not configured:
        return "source_unavailable", reason or "root_not_configured"
    if ambiguous:
        return "needs_review", reason or "ambiguous_media"
    if media_exists is True and subtitle_exists is True:
        return "available", reason or "present"
    if media_exists is False and subtitle_exists is False:
        return "missing", reason or "both_missing"
    if media_exists is False:
        return "missing", reason or "media_missing"
    if subtitle_exists is False:
        return "missing", reason or "subtitle_missing"
    return "source_unavailable", reason or "scan_required"


def candidate_matches(
    record: Mapping[str, Any],
    media_files: Iterable[Mapping[str, Any]],
    subtitles: Iterable[Mapping[str, Any]],
    *,
    normcase: Callable[[str], str] = os.path.normcase,
    allow_same_media: bool = False,
) -> List[Dict[str, Any]]:
    """Return exact basename/size/language candidates in deterministic order.

    A missing size or unknown language is retained as a manual-only suggestion,
    while a known value is never treated as a wildcard.
    """
    old_media = str(record.get("media_path") or "")
    identity = record.get("media_identity") if isinstance(record.get("media_identity"), Mapping) else {}
    basename = str(identity.get("filename") or _basename(old_media))
    expected_size = _positive_size(identity.get("size"))
    language = canonical_language(record.get("language"))
    subtitle_basename = _basename(record.get("subtitle_path"))
    normalized_old_media = normalize_path(old_media, normcase=normcase)
    by_media: Dict[str, Mapping[str, Any]] = {}
    for media in media_files or []:
        if not isinstance(media, Mapping):
            continue
        path = normalize_path(media.get("path"), normcase=normcase)
        if not path or (path == normalized_old_media and not allow_same_media):
            continue
        if normcase(_basename(media.get("path"))) != normcase(basename):
            continue
        size = _positive_size(media.get("size"))
        if expected_size is not None and size != expected_size:
            continue
        by_media[path] = media

    result: List[Dict[str, Any]] = []
    for media_path in sorted(by_media):
        media = by_media[media_path]
        for subtitle in subtitles or []:
            if not isinstance(subtitle, Mapping):
                continue
            if normalize_path(subtitle.get("media_path"), normcase=normcase) != media_path:
                continue
            if normcase(_basename(subtitle.get("path"))) != normcase(subtitle_basename):
                continue
            subtitle_language = canonical_language(subtitle.get("language"))
            if language != "und" and subtitle_language != language:
                continue
            subtitle_path = normalize_path(subtitle.get("path"), normcase=normcase)
            result.append(
                {
                    "media_path": media_path,
                    "subtitle_path": subtitle_path,
                    "media_size": _positive_size(media.get("size")),
                    "language": subtitle_language,
                }
            )
    deduped: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for item in result:
        key = (normalize_path(item.get("media_path"), normcase=normcase), normalize_path(item.get("subtitle_path"), normcase=normcase))
        deduped[key] = item
    result = list(deduped.values())
    result.sort(key=lambda item: (str(item.get("media_path")), str(item.get("subtitle_path"))))
    return result


def candidate_is_high_confidence(record: Mapping[str, Any], candidate: Mapping[str, Any]) -> bool:
    """Return whether a candidate has enough identity for automatic migration."""
    identity = record.get("media_identity") if isinstance(record.get("media_identity"), Mapping) else {}
    expected_size = _positive_size(identity.get("size"))
    candidate_size = _positive_size(candidate.get("media_size"))
    language = canonical_language(record.get("language"))
    candidate_language = canonical_language(candidate.get("language"))
    basename = _basename(identity.get("filename") or record.get("media_path"))
    return bool(
        expected_size is not None
        and candidate_size == expected_size
        and language != "und"
        and candidate_language != "und"
        and candidate_language == language
        and normcase_basename(candidate.get("media_path")) == normcase_basename(basename)
    )


def normcase_basename(path: Any, *, normcase: Callable[[str], str] = os.path.normcase) -> str:
    return normcase(_basename(path))


def merge_missing_fields(destination: Mapping[str, Any], source: Mapping[str, Any]) -> Dict[str, Any]:
    """Copy only absent fields; false/zero values are valid existing values."""
    merged = copy.deepcopy(dict(destination or {}))
    for key, value in (source or {}).items():
        if key not in merged or merged[key] is None or merged[key] == "":
            merged[key] = copy.deepcopy(value)
    return merged


def provenance_events_compatible(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Check coherent event identity before merging metadata fields."""
    left_provider = str(left.get("provider") or "").strip().lower()
    right_provider = str(right.get("provider") or "").strip().lower()
    left_id = str(left.get("subtitle_id") or "").strip()
    right_id = str(right.get("subtitle_id") or "").strip()
    if left_provider and right_provider and left_provider != right_provider:
        return False
    if left_id and right_id and left_id != right_id:
        return False
    return True


def merge_provenance(destination: Mapping[str, Any], source: Mapping[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """Merge compatible provenance without splicing fields from another event."""
    target = copy.deepcopy(dict(destination or {}))
    incoming = copy.deepcopy(dict(source or {}))
    if not target:
        return incoming, True
    if not provenance_events_compatible(target, incoming):
        return target, False
    event_fields = {"provider", "subtitle_id", "downloaded_at", "score_raw", "score_percent", "matches"}
    target_event = {field: target.get(field) for field in event_fields if target.get(field) not in (None, "", [])}
    source_event = {field: incoming.get(field) for field in event_fields if incoming.get(field) not in (None, "", [])}
    if target_event and source_event and target_event.get("downloaded_at") and source_event.get("downloaded_at") and target_event.get("downloaded_at") != source_event.get("downloaded_at"):
        return target, False
    return merge_missing_fields(target, incoming), True


def _iso_timestamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    except (TypeError, ValueError, OverflowError):
        return None


def _merge_history_values(destination: Any, source: Any) -> Any:
    if isinstance(destination, list) or isinstance(source, list):
        values: List[Any] = []
        for value in (destination if isinstance(destination, list) else [destination], source if isinstance(source, list) else [source]):
            if value not in (None, "") and value not in values:
                values.append(copy.deepcopy(value))
        return values
    if isinstance(destination, Mapping) and isinstance(source, Mapping):
        merged = copy.deepcopy(dict(destination))
        if dict(destination) != dict(source):
            history = merged.setdefault("history", [])
            if not isinstance(history, list):
                history = [history]
                merged["history"] = history
            if copy.deepcopy(dict(source)) not in history:
                history.append(copy.deepcopy(dict(source)))
        for key, value in source.items():
            if key not in merged or merged[key] in (None, ""):
                merged[key] = copy.deepcopy(value)
            elif key in {"history", "events", "attempt_history", "downloads"}:
                merged[key] = _merge_history_values(merged[key], value)
        return merged
    return copy.deepcopy(destination if destination not in (None, "") else source)


def merge_retry_items(
    destination: Mapping[str, Any],
    source: Mapping[str, Any],
    *,
    destination_correction_authoritative: bool = False,
) -> Dict[str, Any]:
    """Merge retry state without discarding lifecycle, counters, or opaque fields.

    ``destination_correction_authoritative`` is true only when the destination
    retry item existed before a proven relocation. It lets an existing active
    correction or reset tombstone win over a source snapshot while differing
    corrections from multiple incoming sources remain unresolved when the
    destination began without an envelope.
    """
    merged = copy.deepcopy(dict(destination or {}))
    incoming = copy.deepcopy(dict(source or {}))
    for key, value in incoming.items():
        if key == "search_overrides" and isinstance(merged.get(key), Mapping) and isinstance(value, Mapping):
            destination_values = merged[key].get("values")
            source_values = value.get("values")
            # A pre-existing destination tombstone or active correction is
            # authoritative. Without that authority, two differing source
            # envelopes (including active-versus-tombstone) are ambiguous;
            # retain both in history and leave the destination unresolved.
            if destination_values != source_values:
                if destination_correction_authoritative:
                    # The source envelope is retained by the caller's
                    # archived source snapshot. Never erase explicit
                    # destination intent during relocation.
                    continue
                conflict_history = merged.setdefault("search_override_conflicts", [])
                if not isinstance(conflict_history, list):
                    conflict_history = [conflict_history]
                    merged["search_override_conflicts"] = conflict_history
                if value not in conflict_history:
                    conflict_history.append(copy.deepcopy(value))
                if merged[key] not in conflict_history:
                    conflict_history.append(copy.deepcopy(merged[key]))
                merged.pop(key, None)
                merged["search_override_needs_review"] = True
                continue
        if (
            key == "search_overrides"
            and isinstance(merged.get("search_override_conflicts"), list)
            and bool(merged.get("search_override_conflicts"))
            and not destination_correction_authoritative
        ):
            # Once multiple source corrections disagree, the destination is
            # deliberately unresolved.  Never let a later relocation source
            # become authoritative merely because the active key was removed.
            conflict_history = merged["search_override_conflicts"]
            if isinstance(value, Mapping) and value not in conflict_history:
                conflict_history.append(copy.deepcopy(value))
            merged.pop("search_overrides", None)
            merged["search_override_needs_review"] = True
            continue
        if key not in merged or merged[key] in (None, ""):
            merged[key] = copy.deepcopy(value)
        elif key == "rejected_subtitles" and isinstance(value, Mapping):
            for lang, fingerprints in value.items():
                merged[key][lang] = list(dict.fromkeys(merged[key].get(lang, []) + fingerprints))[:20]
        elif key in {"languages", "subtitle_provenance"} and isinstance(value, Mapping):
            target = merged.setdefault(key, {})
            for nested_key, nested_value in value.items():
                if nested_key not in target:
                    target[nested_key] = copy.deepcopy(nested_value)
        elif key in {"last_download", "download_history", "history", "events"}:
            merged[key] = _merge_history_values(merged.get(key), value)
        # Overlapping counters belong to the destination item.  The caller
        # archives the complete source item before it is removed, so taking a
        # max here would silently rewrite the destination lifecycle while
        # still failing to preserve the source event as a separate history.
    for field, choose_newer in (("first_seen_at", False), ("last_seen_at", True)):
        left = _iso_timestamp(merged.get(field))
        right = _iso_timestamp(incoming.get(field))
        if left is None and right is not None:
            merged[field] = incoming[field]
        elif left is not None and right is not None and ((right < left and not choose_newer) or (right > left and choose_newer)):
            merged[field] = incoming[field]
    return merged


def scan_evidence_is_complete(
    *,
    configured_roots: Sequence[str],
    completed_scan_paths: Sequence[str],
    incomplete_scan_paths: Sequence[str],
    cancelled: bool = False,
    error_count: int = 0,
    unprocessed_paths: Optional[Sequence[str]] = None,
    settings_signature: Optional[str] = None,
    current_signature: Optional[str] = None,
) -> bool:
    """Require all enabled roots to be covered and no partial/cancelled scope."""
    try:
        normalized_error_count = int(error_count or 0)
    except (TypeError, ValueError):
        return False
    if cancelled or normalized_error_count > 0 or unprocessed_paths or not isinstance(completed_scan_paths, Sequence) or not isinstance(incomplete_scan_paths, Sequence):
        return False
    if incomplete_scan_paths:
        return False
    if settings_signature is not None and settings_signature != current_signature:
        return False
    completed = [normalize_path(path) for path in completed_scan_paths if str(path or "").strip()]
    if len(set(completed)) != len(completed):
        completed = sorted(set(completed))
    if not configured_roots:
        return False
    for root in configured_roots or []:
        normalized_root = normalize_path(root)
        # A completed ancestor covers a configured root.  A completed child
        # cannot prove that the rest of the configured root was inspected.
        if not normalized_root or not any(path == normalized_root or is_within(normalized_root, path) for path in completed):
            return False
    return True


def file_fingerprint(path: Any, *, stat: Callable[[str], Any] = os.stat) -> Optional[Tuple[int, int, int]]:
    """Return a compact stat fingerprint, requiring a regular file."""
    try:
        info = stat(str(path))
        if not stat_module.S_ISREG(int(getattr(info, "st_mode", 0))):
            return None
        return (int(getattr(info, "st_size", 0)), int(getattr(info, "st_mtime_ns", 0)), int(getattr(info, "st_mode", 0)))
    except (OSError, ValueError, TypeError):
        return None


def sort_and_dedupe_paths(paths: Iterable[str], *, normcase: Callable[[str], str] = os.path.normcase) -> List[str]:
    return sorted({normalize_path(path, normcase=normcase) for path in paths or [] if normalize_path(path, normcase=normcase)})


# Descriptive aliases keep the execution seam easy to discover for callers and
# leave room for the scan worker to use its existing vocabulary.
is_path_within = is_within
build_media_identity_index = build_media_index
build_subtitle_identity_index = build_subtitle_index
classify_inventory_status = classify_status
match_inventory_candidates = candidate_matches
merge_provenance_entry = merge_provenance


__all__ = [
    "REASON_CODES",
    "normalize_path",
    "is_within",
    "safe_realpath",
    "canonical_language",
    "media_identity",
    "build_media_index",
    "build_subtitle_index",
    "deterministic_candidate_id",
    "classify_status",
    "candidate_matches",
    "candidate_is_high_confidence",
    "normcase_basename",
    "merge_missing_fields",
    "provenance_events_compatible",
    "merge_provenance",
    "merge_retry_items",
    "scan_evidence_is_complete",
    "file_fingerprint",
    "sort_and_dedupe_paths",
    "is_path_within",
    "build_media_identity_index",
    "build_subtitle_identity_index",
    "classify_inventory_status",
    "match_inventory_candidates",
    "merge_provenance_entry",
]
