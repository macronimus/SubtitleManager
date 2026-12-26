"""Pure helpers for the Missing / Upgrade subtitle worklist.

The composition root supplies policy and inventory snapshots.  This module
does not touch storage, the filesystem, or Subliminal, which keeps GET
projection and query behavior deterministic and easy to test.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple


WORKLIST_STATUSES = ("eligible", "blocked_backoff", "blocked_age", "retired")
WORKLIST_MEDIA_TYPES = ("movie", "episode", "video")
WORKLIST_KINDS = ("missing", "upgrade")


def worklist_target_id(media_path: str, language: str, *, normalize_path=None) -> str:
    """Return the stable opaque ID defined by the Stage 3 contract."""
    path = str(media_path or "")
    if normalize_path is not None:
        path = str(normalize_path(path) or "")
    else:
        path = os.path.normcase(os.path.normpath(path))
    payload = json.dumps([path, str(language or "")], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def tokenize_worklist_query(value: Any) -> List[str]:
    raw = str(value or "").strip().lower()
    if not raw:
        return []
    result: List[str] = []
    for match in re.finditer(r'"([^"]+)"|(\S+)', raw):
        token = str(match.group(1) or match.group(2) or "").strip()
        if token:
            result.append(token)
    return result


def _media_type(value: Any) -> str:
    token = str(value or "").strip().lower()
    return token if token in {"movie", "episode"} else "video"


def _nullable_timestamp(item: Mapping[str, Any], key: str) -> float | None:
    value = item.get(key)
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def query_worklist_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    query: Any = "",
    include_upgrades: bool = False,
    language: Any = "",
    status: str = "all",
    media_type: str = "all",
    sort: str = "title",
    offset: int = 0,
    limit: int = 50,
    desired_languages: Sequence[str] = (),
) -> Dict[str, Any]:
    """Filter, facet, sort, and page already projected worklist rows."""
    tokens = tokenize_worklist_query(query)
    normalized_language = str(language or "").strip().lower()
    if normalized_language == "all":
        normalized_language = ""
    normalized_status = str(status or "all").strip().lower() or "all"
    normalized_type = str(media_type or "all").strip().lower() or "all"
    normalized_sort = str(sort or "title").strip().lower() or "title"

    base: List[Mapping[str, Any]] = []
    for row in rows:
        if not include_upgrades and str(row.get("kind") or "") != "missing":
            continue
        if tokens:
            haystack = " ".join(
                str(row.get(key) or "")
                for key in ("media_display_name", "media_path", "language")
            ).lower()
            if not all(token in haystack for token in tokens):
                continue
        base.append(row)

    facets = {
        "language": {str(lang).strip().lower(): 0 for lang in desired_languages if str(lang).strip()},
        "status": {key: 0 for key in WORKLIST_STATUSES},
        "media_type": {key: 0 for key in WORKLIST_MEDIA_TYPES},
        "kind": {key: 0 for key in WORKLIST_KINDS},
    }
    for row in base:
        lang = str(row.get("language") or "").strip().lower()
        row_status = str(row.get("status") or "").strip().lower()
        row_type = _media_type(row.get("media_type"))
        row_kind = str(row.get("kind") or "").strip().lower()
        if lang not in facets["language"]:
            facets["language"][lang] = 0
        facets["language"][lang] += 1
        if row_status in facets["status"]:
            facets["status"][row_status] += 1
        if row_type in facets["media_type"]:
            facets["media_type"][row_type] += 1
        if row_kind in facets["kind"]:
            facets["kind"][row_kind] += 1

    filtered = [
        row for row in base
        if (not normalized_language or str(row.get("language") or "").lower() == normalized_language)
        and (normalized_status == "all" or str(row.get("status") or "").lower() == normalized_status)
        and (normalized_type == "all" or _media_type(row.get("media_type")) == normalized_type)
    ]

    def tie(row: Mapping[str, Any]) -> Tuple[str, str]:
        path = row.get("_normalized_media_path") or row.get("media_path") or ""
        return (str(path).casefold(), str(row.get("language") or "").casefold())

    if normalized_sort == "next_eligible":
        filtered.sort(key=lambda row: (
            _nullable_timestamp(row, "_next_eligible_ts") is None,
            _nullable_timestamp(row, "_next_eligible_ts") or 0.0,
            *tie(row),
        ))
    elif normalized_sort == "last_attempt":
        filtered.sort(key=lambda row: (
            _nullable_timestamp(row, "_last_attempt_ts") is None,
            -(_nullable_timestamp(row, "_last_attempt_ts") or 0.0),
            *tie(row),
        ))
    else:
        filtered.sort(key=lambda row: (
            str(row.get("media_display_name") or "").casefold(),
            *tie(row),
        ))

    total = len(filtered)
    page = [dict(row) for row in filtered[max(0, int(offset)): max(0, int(offset)) + int(limit)]]
    for row in page:
        for key in list(row):
            if str(key).startswith("_"):
                row.pop(key, None)
    return {"items": page, "total": total, "offset": int(offset), "limit": int(limit), "facets": facets}


def validate_worklist_selection(
    target_ids: Iterable[Any],
    rows_by_id: Mapping[str, Mapping[str, Any]],
    *,
    max_items: int = 200,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Validate IDs and return canonical IDs plus stale target diagnostics."""
    values = list(target_ids) if isinstance(target_ids, (list, tuple)) else []
    if not 1 <= len(values) <= max_items:
        raise ValueError(f"target_ids must contain 1 to {max_items} items")
    canonical: List[str] = []
    seen = set()
    malformed: List[Dict[str, str]] = []
    for raw in values:
        token = str(raw or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", token) or token in seen:
            raise ValueError("target_ids must contain unique 64-character SHA-256 IDs")
        seen.add(token)
        canonical.append(token)
        if token not in rows_by_id:
            malformed.append({"target_id": token, "reason": "target_changed"})
    return canonical, malformed


__all__ = [
    "WORKLIST_STATUSES",
    "WORKLIST_MEDIA_TYPES",
    "WORKLIST_KINDS",
    "query_worklist_rows",
    "tokenize_worklist_query",
    "validate_worklist_selection",
    "worklist_target_id",
]
