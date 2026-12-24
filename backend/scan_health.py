"""Persist the last observed outcome of each configured scan root."""
from datetime import datetime, timezone
from pathlib import Path

from backend.storage import JsonStore
from execution.subtitle_paths import normalize_fs_path


def store(settings_file):
    return JsonStore(Path(settings_file).with_name("scan_sources.json"),
                     store_name="scan_sources", default_factory=dict)


def record(settings_file, configured, paths, result):
    all_paths = {normalize_fs_path(entry.path) for entry in configured}
    roots = {normalize_fs_path(entry.path) for entry in configured if entry.enabled}
    requested = roots.intersection(normalize_fs_path(path) for path in paths)
    if not requested:
        return
    history = store(settings_file)
    rows = {key: value for key, value in history.load().items()
            if key in all_paths}
    scopes = {normalize_fs_path(s["path"]): s for s in result.get("scan_scopes") or []}
    now = datetime.now(timezone.utc).isoformat()
    for key in requested:
        scope = scopes.get(key, {})
        status = scope.get("status", "unknown")
        if scope.get("excluded"):
            status = "excluded"
        elif scope.get("error_count") and status == "completed":
            status = "partial"
        elif status not in ("partial", "unavailable"):
            if result.get("cancelled"):
                status = "cancelled"
            elif not result.get("success"):
                status = "failed"
        error = next(iter(scope.get("errors") or []), None) or scope.get("reason")
        if status in ("failed", "cancelled"):
            error = result.get("error") or status
        rows[key] = {
            "status": status, "available": scope.get("available"), "last_checked": now,
            "last_success": now if status == "completed" else rows.get(key, {}).get("last_success"),
            "last_error": str(error or status)[:500] if status not in ("completed", "excluded") else None,
            "error_count": scope.get("error_count", 0),
            "returned_count": scope.get("returned_count", 0),
            **{name: scope[name] for name in (
                "candidate_count", "min_size_bytes", "below_min_size_count",
                "excluded_file_count", "excluded_folder_count", "ignored_file_count",
            ) if name in scope},
        }
    history.save(rows)


def sources(settings_file, configured):
    rows = store(settings_file).load()
    return [dict(rows.get(normalize_fs_path(entry.path), {"status": "never_scanned",
                 "available": None, "last_checked": None, "last_success": None, "last_error": None}),
                 path=entry.path, enabled=entry.enabled) for entry in configured]
