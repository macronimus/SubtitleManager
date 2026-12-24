"""Read-only Media Files projection. No filesystem probes or per-query caches."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from operator import attrgetter
from typing import Any, Iterable, Mapping, Sequence

from execution.subtitle_coverage import CoverageRules, coverage_status
from execution.search_metadata import build_search_metadata, project_effective_media
from execution.subtitle_paths import normalize_fs_path


def _name_key(name: str) -> str:
    # Keep accented titles near their base letters without process-global locale changes.
    if name.isascii():
        return name
    return "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))


@dataclass(frozen=True, slots=True)
class _Row:
    source: dict
    correction: dict | None
    path: str
    label: str
    name: str
    title: str
    sort_name: str
    modified: float
    kind: str
    status: str

    def details(self) -> dict:
        # project_effective_media deep-copies the row before applying a correction.
        item = project_effective_media(self.source, self.correction)
        item["search_metadata"] = build_search_metadata(self.source, self.correction)
        item["coverage_status"] = self.status
        item.pop("_search_metadata_projection", None)
        return item


class MediaIndex:
    """Hold references to immutable published library rows, copying only the page."""

    def __init__(
        self, files: Iterable[dict], languages: Sequence[str], ignore_leading_the: bool,
        ignored: set[str], corrections: Mapping[str, dict],
        rules: CoverageRules = CoverageRules(),
    ):
        self._rows = []
        self._paths = set()
        self._types = dict(all=0, movie=0, episode=0, video=0)
        for source in files:
            path = str(source.get("path") or "")
            key = normalize_fs_path(path) if ignored or corrections else path
            if key in ignored:
                continue
            correction = corrections.get(key)
            item = project_effective_media(source, correction) if correction else source
            label = str(item.get("display_name") or item.get("name") or "")
            name = label.lower()
            sort_name = name.strip()
            if ignore_leading_the:
                sort_name = re.sub(r"^the[\s._-]+", "", sort_name)
            kind = str(item.get("type") or "").strip().lower()
            if kind not in ("movie", "episode"):
                kind = "video"
            self._types["all"] += 1
            self._types[kind] += 1
            if path:
                self._paths.add(path)
            title = str(item.get("title") or item.get("series") or "")
            self._rows.append(_Row(
                source, correction, path, label or title or path, name, title.lower(), _name_key(sort_name),
                float(item.get("modified_time") or 0), kind, coverage_status(item, languages, rules),
            ))

    def query(self, request: Any, now: float) -> dict:
        purpose = getattr(request, "purpose", None)
        if purpose == "provider":
            query = request.query.strip().lower()
            offset, limit = request.offset, min(request.limit, 20)
            items = []
            total = 0
            for row in self._rows:
                if not row.path or (query and query not in row.name and query not in row.title and query not in row.path.lower()):
                    continue
                if offset <= total < offset + limit:
                    items.append({"path": row.path, "label": row.label})
                total += 1
            return {"items": items, "total": total, "offset": offset, "limit": limit}
        if purpose == "missing":
            return {"paths": [row.path for row in self._rows if row.path and row.status != "has"]}

        # Age keeps advancing even when no scan changes the library.
        cutoff = now - request.age_hours * 3600 if request.age_hours is not None else None
        query = request.query.lower()
        counts = dict(all=0, missing=0, partial=0, has=0)
        matches = []
        for row in self._rows:
            if request.type != "all" and row.kind != request.type:
                continue
            if cutoff is not None and (not row.modified or row.modified < cutoff):
                continue
            # Status facets reflect type and age only, as in the original UI.
            counts["all"] += 1
            counts[row.status] += 1
            if request.status != "all" and row.status != request.status:
                continue
            if query and query not in row.name and not (request.mobile and query in row.path.lower()):
                continue
            matches.append(row)

        key = "sort_name" if request.sort.startswith("name") else "modified"
        if request.mobile:
            matches.sort(key=lambda row: _name_key(row.name))
        else:
            matches.sort(key=attrgetter(key), reverse=request.sort in ("name-desc", "date-new"))
        if purpose == "filtered":
            return {"paths": [row.path for row in matches if row.path]}

        limit = request.limit
        offset = min(request.offset, max(0, len(matches) - 1) // limit * limit)
        selected = dict.fromkeys(path for path in request.selected_paths if path in self._paths)
        return {
            "items": [row.details() for row in matches[offset:offset + limit]],
            "total": len(matches), "limit": limit, "offset": offset,
            "type_counts": self._types.copy(), "status_counts": counts,
            "selected_paths": list(selected),
            "selected_matching": sum(row.path in selected for row in matches) if selected else 0,
        }
