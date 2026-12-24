"""Pure subtitle path and naming helpers shared by worker and backend code."""

from __future__ import annotations

import os
from typing import Any, Optional


def normalize_fs_path(path: Any) -> str:
    """Normalize a filesystem path using the current platform semantics.

    This intentionally retains the historical ``normpath`` behavior for empty
    values (``'.'``) used by scan/backend callers.  Download payloads that
    treat empty input as absent use :func:`normalize_download_path` instead.
    """
    return os.path.normcase(os.path.normpath(str(path or "")))


def normalize_download_path(path: Any) -> str:
    """Normalize a download path, preserving its empty-input contract."""
    token = str(path or "").strip()
    if not token:
        return ""
    return normalize_fs_path(token)


def build_subdir_copy_target_path(
    video_path: str,
    source_path: str,
    lang_iso: str,
) -> Optional[str]:
    """Build the established adjacent filename for a subdirectory subtitle."""
    video_root = os.path.splitext(video_path)[0]
    source_name = os.path.basename(source_path)
    source_base, source_ext = os.path.splitext(source_name)
    if not source_base:
        return None
    return f"{video_root}.{lang_iso}.{source_base}{source_ext or '.srt'}"
