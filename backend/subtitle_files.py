"""Subtitle filesystem operations and library metadata transforms.

Route handlers should validate requests and map errors; this module owns the
small, side-effecting operations that touch subtitle files and their metadata.
It accepts a library adapter at construction time so importing the module is
safe and tests can use a temporary fake or ``LibraryManager``.
"""

from __future__ import annotations

import codecs
import os
import re
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException

from execution.subtitle_recovery import atomic_copy
from execution.subtitle_paths import (
    build_subdir_copy_target_path as build_subdir_copy_target_path_for_subtitle,
    normalize_fs_path,
)


# Keep this fallback aligned with subliminal's configured extension set.  The
# application still injects its live ``SUBTITLE_EXTENSIONS`` tuple at startup;
# the complete fallback keeps pure adapters and direct callers contract-safe.
DEFAULT_SUBTITLE_EXTENSIONS = (
    ".srt",
    ".ass",
    ".ssa",
    ".sub",
    ".vtt",
    ".mpl",
    ".txt",
    ".smi",
)
DEFAULT_PREVIEW_ENCODINGS = ("utf-8-sig", "utf-8", "cp1250", "latin-1")


def sanitize_rename_flags(flags: Optional[Sequence[str]]) -> List[str]:
    valid: List[str] = []
    for flag in flags or []:
        normalized = str(flag).strip().lower()
        if normalized in ("forced", "hi") and normalized not in valid:
            valid.append(normalized)
    return valid


def validate_subtitle_extension(subtitle_path: str, extensions: Sequence[str] = DEFAULT_SUBTITLE_EXTENSIONS) -> None:
    subtitle_ext = os.path.splitext(str(subtitle_path))[1].lower()
    if subtitle_ext not in {str(ext).lower() for ext in extensions}:
        raise HTTPException(status_code=400, detail="Unsupported subtitle extension")


def validate_subtitle_for_video(
    video_path: str,
    subtitle_path: str,
    extensions: Sequence[str] = DEFAULT_SUBTITLE_EXTENSIONS,
) -> None:
    video_dir = os.path.dirname(video_path)
    subtitle_dir = os.path.dirname(subtitle_path)
    if normalize_fs_path(video_dir) != normalize_fs_path(subtitle_dir):
        raise HTTPException(status_code=400, detail="Subtitle must be in the same folder as the video")

    video_root = os.path.splitext(os.path.basename(video_path))[0]
    subtitle_root = os.path.splitext(os.path.basename(subtitle_path))[0]
    if not subtitle_root.startswith(video_root):
        raise HTTPException(status_code=400, detail="Subtitle does not match video basename")
    validate_subtitle_extension(subtitle_path, extensions)


def find_subtitle_for_media(media_item: Dict[str, Any], subtitle_path: str) -> Optional[Dict[str, Any]]:
    normalized_subtitle = normalize_fs_path(str(subtitle_path or "").strip())
    if not normalized_subtitle:
        return None
    subtitles = media_item.get("subtitles") if isinstance(media_item.get("subtitles"), list) else []
    for subtitle in subtitles:
        if not isinstance(subtitle, dict):
            continue
        item_path = str(subtitle.get("path") or "").strip()
        if item_path and normalize_fs_path(item_path) == normalized_subtitle:
            return subtitle
    return None


def is_external_subtitle_source(source_value: Any) -> bool:
    return str(source_value or "local").strip().lower() in {"local", "subdir"}


def build_bad_sync_map_from_subtitles(subtitles: Any) -> Dict[str, bool]:
    mapped: Dict[str, bool] = {}
    if not isinstance(subtitles, list):
        return mapped
    for subtitle in subtitles:
        if not isinstance(subtitle, dict):
            continue
        subtitle_path = normalize_fs_path(str(subtitle.get("path") or "").strip())
        if subtitle_path:
            mapped[subtitle_path] = bool(subtitle.get("bad_sync", False))
    return mapped


def merge_bad_sync_flags_into_media_entry(
    scanned_media: Dict[str, Any],
    existing_media: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(scanned_media, dict) or not isinstance(scanned_media.get("subtitles"), list):
        return scanned_media
    marked = {
        normalize_fs_path(row["path"]): row.get("bad_sync_fingerprint")
        for row in (existing_media or {}).get("subtitles") or []
        if isinstance(row, dict) and row.get("path") and row.get("bad_sync")
    }
    changed = False
    merged_subtitles: List[Any] = []
    for subtitle in scanned_media["subtitles"]:
        if not isinstance(subtitle, dict):
            merged_subtitles.append(subtitle)
            continue
        normalized_path = normalize_fs_path(str(subtitle.get("path") or "").strip())
        merged_bad_sync = normalized_path in marked
        if (merged_bad_sync or "bad_sync" not in subtitle or subtitle.get("bad_sync")
                or "bad_sync_fingerprint" in subtitle):
            updated = dict(subtitle)
            updated["bad_sync"] = merged_bad_sync
            updated.pop("bad_sync_fingerprint", None)
            if marked.get(normalized_path):
                updated["bad_sync_fingerprint"] = marked[normalized_path]
            merged_subtitles.append(updated)
            changed = True
        else:
            merged_subtitles.append(subtitle)
    if not changed:
        return scanned_media
    merged_media = dict(scanned_media)
    merged_media["subtitles"] = merged_subtitles
    return merged_media


class SubtitleFileOperations:
    """Own subtitle file mutations and related library metadata updates."""

    def __init__(
        self,
        *,
        library: Optional[Any] = None,
        canonical_language: Optional[Callable[[Any], Optional[str]]] = None,
        subtitle_extensions: Sequence[str] = DEFAULT_SUBTITLE_EXTENSIONS,
        preview_encodings: Sequence[str] = DEFAULT_PREVIEW_ENCODINGS,
        build_renamed_path: Optional[Callable[..., Tuple[Optional[str], bool]]] = None,
        remove_provenance: Optional[Callable[[str, str], None]] = None,
        rename_provenance: Optional[Callable[..., None]] = None,
        rescan_media: Optional[Callable[[str], None]] = None,
        journal: Callable = lambda *a, **kw: nullcontext(),
    ) -> None:
        self.library = library
        self.canonical_language = canonical_language or self._default_language
        self.subtitle_extensions = tuple(subtitle_extensions)
        self.preview_encodings = tuple(preview_encodings)
        self.build_renamed_path = build_renamed_path
        self.remove_provenance = remove_provenance
        self.rename_provenance = rename_provenance
        self.rescan_media = rescan_media
        self.journal = journal

    @staticmethod
    def _default_language(value: Any) -> Optional[str]:
        token = str(value or "").strip().lower()
        return token or None

    def validate_subtitle_extension(self, subtitle_path: str) -> None:
        validate_subtitle_extension(subtitle_path, self.subtitle_extensions)

    def validate_subtitle_for_video(self, video_path: str, subtitle_path: str) -> None:
        validate_subtitle_for_video(video_path, subtitle_path, self.subtitle_extensions)

    def snippet(self, subtitle_path: str) -> Dict[str, Any]:
        """Bound both bytes and lines, including a candidate with no line breaks."""
        self.validate_subtitle_extension(subtitle_path)
        try:
            with open(subtitle_path, "rb") as stream:
                raw = stream.read(8193)
        except OSError as exc:
            raise HTTPException(409, "Subtitle is no longer available") from exc
        for encoding in self.preview_encodings:
            try:
                decoder = codecs.getincrementaldecoder(encoding)()
                lines = decoder.decode(raw[:8192], final=len(raw) <= 8192).splitlines()
                break
            except UnicodeDecodeError:
                continue
        else:
            lines = raw[:8192].decode("utf-8", errors="replace").splitlines()
        return {"lines": lines[:16], "truncated": len(raw) > 8192 or len(lines) > 16}

    def preview(self, subtitle_path: str, max_lines: int) -> Dict[str, Any]:
        if not os.path.exists(subtitle_path):
            raise HTTPException(status_code=404, detail="Subtitle file not found")
        if not os.path.isfile(subtitle_path):
            raise HTTPException(status_code=400, detail="Target path is not a file")
        self.validate_subtitle_extension(subtitle_path)
        line_limit = max(1, min(int(max_lines or 200), 500))
        for encoding in self.preview_encodings:
            try:
                lines: List[str] = []
                truncated = False
                with open(subtitle_path, "r", encoding=encoding, errors="replace") as handle:
                    for index, line in enumerate(handle):
                        if index >= line_limit:
                            truncated = True
                            break
                        lines.append(line.rstrip("\r\n"))
                return {
                    "success": True,
                    "text": "\n".join(lines),
                    "truncated": truncated,
                    "encoding": encoding,
                }
            except (OSError, UnicodeError):
                continue
        raise HTTPException(status_code=500, detail="Unable to read subtitle preview")

    build_subdir_copy_target_path = staticmethod(build_subdir_copy_target_path_for_subtitle)

    @staticmethod
    def delete_file(subtitle_path: str) -> None:
        if not os.path.exists(subtitle_path):
            raise HTTPException(status_code=404, detail="Subtitle file not found")
        if not os.path.isfile(subtitle_path):
            raise HTTPException(status_code=400, detail="Target path is not a file")
        try:
            os.remove(subtitle_path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @staticmethod
    def copy_file(source_path: str, target_path: str) -> None:
        if not os.path.exists(source_path):
            raise HTTPException(status_code=404, detail="Subdirectory subtitle file not found")
        if not os.path.isfile(source_path):
            raise HTTPException(status_code=400, detail="Subtitle path is not a file")
        if normalize_fs_path(source_path) == normalize_fs_path(target_path):
            raise HTTPException(status_code=400, detail="Target subtitle path resolves to source path")
        if os.path.exists(target_path):
            raise HTTPException(status_code=409, detail="Target subtitle path already exists")
        try:
            atomic_copy(source_path, target_path)
        except FileExistsError as exc:
            raise HTTPException(status_code=409, detail="Target subtitle path already exists") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @staticmethod
    def rename_file(source_path: str, target_path: str) -> bool:
        if not os.path.exists(source_path):
            raise HTTPException(status_code=404, detail="Subtitle file not found")
        if not os.path.isfile(source_path):
            raise HTTPException(status_code=400, detail="Target subtitle path is not a file")
        if normalize_fs_path(source_path) == normalize_fs_path(target_path):
            return False
        if os.path.exists(target_path):
            raise HTTPException(status_code=409, detail="Target subtitle path already exists")
        try:
            os.rename(source_path, target_path)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return True

    def find_subdir_entry(self, video_path: str, subtitle_path: str) -> Optional[Dict[str, Any]]:
        if self.library is None:
            return None
        media = self.library.get_by_path(video_path)
        normalized_subtitle = normalize_fs_path(subtitle_path)
        for subtitle in (media or {}).get("subtitles") or []:
            if normalize_fs_path(str(subtitle.get("path") or "")) != normalized_subtitle:
                continue
            if str(subtitle.get("source") or "").strip().lower() == "subdir":
                return subtitle
        return None

    def rebuild_media_subtitle_language_fields(self, media: Dict[str, Any]) -> None:
        subtitles = media.get("subtitles") or []
        external_languages = sorted({
            self.canonical_language(sub.get("language")) or "und"
            for sub in subtitles
            if isinstance(sub, dict) and sub.get("language") is not None
        })
        subdir_languages = sorted({
            self.canonical_language(sub.get("language")) or "und"
            for sub in subtitles
            if isinstance(sub, dict)
            and str(sub.get("source") or "").strip().lower() == "subdir"
            and sub.get("language") is not None
        })
        embedded_languages = sorted({
            self.canonical_language(lang) or str(lang).strip().lower()
            for lang in media.get("embedded_subtitle_languages") or []
            if str(lang).strip()
        })
        media["external_subtitle_languages"] = external_languages
        media["subdir_subtitle_languages"] = subdir_languages
        media["embedded_subtitle_languages"] = embedded_languages
        media["subtitle_languages"] = sorted({*external_languages, *embedded_languages})
        media["has_subtitle"] = bool(media["subtitle_languages"])

    def update_library_after_restore(self, video_path, target, entry, provenance):
        key = normalize_fs_path(target)
        restored = dict(entry or {}, path=target)
        restored.setdefault("language", (provenance or {}).get("language") or "und")
        restored.setdefault("source", "local")
        restored.setdefault("bad_sync", bool((provenance or {}).get("bad_sync")))

        def transform(media):
            subtitles = media.get("subtitles") or []
            for index, existing in enumerate(subtitles):
                if normalize_fs_path(existing.get("path")) == key:
                    if existing == restored:
                        return None
                    subtitles[index] = restored
                    break
            else:
                subtitles.append(restored)
            media["subtitles"] = subtitles
            self.rebuild_media_subtitle_language_fields(media)
            return media

        return self.library.update_transform(video_path, transform)

    def update_library_after_delete(self, video_path: str, subtitle_path: str) -> bool:
        if self.library is None:
            return False
        normalized_video = normalize_fs_path(video_path)
        normalized_subtitle = normalize_fs_path(subtitle_path)

        def transform(media: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if normalize_fs_path(str(media.get("path") or "")) != normalized_video:
                return None
            subtitles = media.get("subtitles") or []
            filtered = [
                subtitle for subtitle in subtitles
                if normalize_fs_path(str(subtitle.get("path") or "")) != normalized_subtitle
            ]
            if len(filtered) == len(subtitles):
                return None
            media["subtitles"] = filtered
            self.rebuild_media_subtitle_language_fields(media)
            return media

        return self.library.update_transform(video_path, transform)

    def update_library_after_copy(
        self,
        video_path: str,
        source_subdir_subtitle: Dict[str, Any],
        target_path: str,
        normalized_lang: str,
    ) -> bool:
        if self.library is None:
            return False
        normalized_video = normalize_fs_path(video_path)
        normalized_target = normalize_fs_path(target_path)

        def transform(media: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if normalize_fs_path(str(media.get("path") or "")) != normalized_video:
                return None
            subtitles = media.get("subtitles") or []
            if not any(normalize_fs_path(str(item.get("path") or "")) == normalized_target for item in subtitles):
                subtitles.append({
                    "language": normalized_lang,
                    "raw_language": normalized_lang,
                    "path": target_path,
                    "detected_by_normalization": False,
                    "normalized_lang": normalized_lang,
                    "normalized_language_name": source_subdir_subtitle.get("normalized_language_name"),
                    "normalized_flags": sanitize_rename_flags(source_subdir_subtitle.get("normalized_flags") or []),
                    "rename_preview_path": None,
                    "needs_manual_language_assignment": False,
                    "source": "local",
                    "bad_sync": False,
                })
                media["subtitles"] = subtitles
            self.rebuild_media_subtitle_language_fields(media)
            return media

        return self.library.update_transform(video_path, transform)

    def update_library_after_rename(
        self,
        video_path: str,
        old_subtitle_path: str,
        new_subtitle_path: str,
        resolved_lang: Optional[str] = None,
    ) -> bool:
        if self.library is None:
            return False
        normalized_video = normalize_fs_path(video_path)
        normalized_old = normalize_fs_path(old_subtitle_path)

        def transform(media: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            if normalize_fs_path(str(media.get("path") or "")) != normalized_video:
                return None
            for subtitle in media.get("subtitles") or []:
                if normalize_fs_path(str(subtitle.get("path") or "")) != normalized_old:
                    continue
                subtitle["path"] = new_subtitle_path
                if resolved_lang:
                    subtitle["language"] = resolved_lang
                    subtitle["raw_language"] = resolved_lang
                subtitle["detected_by_normalization"] = False
                subtitle["rename_preview_path"] = None
                subtitle["needs_manual_language_assignment"] = False
                subtitle["source"] = "local"
                self.rebuild_media_subtitle_language_fields(media)
                return media
            return None

        return self.library.update_transform(video_path, transform)

    def set_bad_sync(self, video_path: str, subtitle_path: str, bad_sync: bool, fingerprint="") -> bool:
        if self.library is None:
            return False

        def transform(media: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            target = find_subtitle_for_media(media, subtitle_path)
            if not target:
                return None
            target["bad_sync"] = bool(bad_sync)
            target.pop("bad_sync_fingerprint", None)
            if bad_sync and fingerprint:
                target["bad_sync_fingerprint"] = fingerprint
            return media

        return self.library.update_transform(video_path, transform)

    def delete_subtitle(self, video_path: str, subtitle_path: str) -> Dict[str, Any]:
        """Delete a subtitle, then update library and provenance state."""
        with self.journal("delete", video_path, subtitle_path):
            self.delete_file(subtitle_path)
            library_updated = self.update_library_after_delete(video_path, subtitle_path)
            if self.remove_provenance:
                self.remove_provenance(video_path, subtitle_path)
        return {"success": True, "library_updated": bool(library_updated)}

    def copy_subdir_subtitle(
        self,
        video_path: str,
        source_path: str,
        source_entry: Dict[str, Any],
        normalized_lang: str,
    ) -> Dict[str, Any]:
        """Build and copy a subdirectory subtitle, then persist its metadata."""
        target_path = self.build_subdir_copy_target_path(video_path, source_path, normalized_lang)
        if not target_path:
            raise HTTPException(status_code=400, detail="Unable to build target subtitle path")
        with self.journal("copy", video_path, source_path, target_path,
                          entry=source_entry, language=normalized_lang):
            self.copy_file(source_path, target_path)
            library_updated = self.update_library_after_copy(
                video_path, source_entry, target_path, normalized_lang
            )
        return {
            "success": True,
            "source_path": source_path,
            "target_path": target_path,
            "language": normalized_lang,
            "library_updated": bool(library_updated),
        }

    def rename_subtitle(
        self,
        video_path: str,
        subtitle_path: str,
        *,
        normalized_lang: str,
        normalized_language_name: Optional[str] = None,
        normalized_flags: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Resolve a destination name, rename, and reconcile metadata/provenance."""
        builder = self.build_renamed_path
        if builder is None:
            raise RuntimeError("rename path builder is not configured")
        new_path, conflict_resolved = builder(
            video_path=video_path,
            subtitle_path=subtitle_path,
            normalized_lang=normalized_lang,
            normalized_language_name=normalized_language_name,
            normalized_flags=normalized_flags,
        )
        if not new_path:
            raise HTTPException(status_code=400, detail="Unable to build target subtitle path")
        with self.journal("rename", video_path, subtitle_path, new_path, language=normalized_lang):
            changed = self.rename_file(subtitle_path, new_path)
            library_updated = self.update_library_after_rename(
                video_path, subtitle_path, new_path, normalized_lang
            )
            if not library_updated and self.rescan_media:
                self.rescan_media(video_path)
            if self.rename_provenance:
                self.rename_provenance(
                    video_path=video_path,
                    old_subtitle_path=subtitle_path,
                    new_subtitle_path=new_path,
                    resolved_lang=normalized_lang,
                )
        return {
            "success": True,
            "old_path": subtitle_path,
            "new_path": new_path,
            "conflict_resolved": bool(conflict_resolved),
            "library_updated": bool(library_updated),
            "changed": bool(changed),
        }


def read_text_with_fallback_encodings(
    file_path: str,
    encodings: Sequence[str] = DEFAULT_PREVIEW_ENCODINGS,
) -> Tuple[str, str]:
    for encoding in encodings:
        try:
            with open(file_path, "r", encoding=encoding, errors="replace") as handle:
                return handle.read(), encoding
        except (OSError, UnicodeError):
            continue
    raise HTTPException(status_code=500, detail="Unable to read subtitle file")


def convert_srt_to_webvtt(srt_text: str) -> str:
    lines = srt_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    converted: List[str] = ["WEBVTT", ""]
    for line in lines:
        if line.strip().isdigit():
            continue
        if "-->" in line:
            line = re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", line)
            line = re.sub(r"(\d{2}:\d{2}),(\d{3})", r"\1.\2", line)
        converted.append(line)
    return "\n".join(converted).rstrip("\n") + "\n"


def build_webvtt_payload(subtitle_path: str) -> str:
    ext = os.path.splitext(str(subtitle_path or "").strip())[1].lower()
    if ext == ".srt":
        text, _ = read_text_with_fallback_encodings(subtitle_path)
        return convert_srt_to_webvtt(text)
    if ext == ".vtt":
        text, _ = read_text_with_fallback_encodings(subtitle_path)
        cleaned = text.lstrip("\ufeff")
        if cleaned.strip() and not cleaned.lstrip().upper().startswith("WEBVTT"):
            cleaned = f"WEBVTT\n\n{cleaned.lstrip()}"
        return cleaned.rstrip("\n") + "\n"
    raise HTTPException(status_code=415, detail="Subtitle format is not supported for in-browser playback")


def parse_single_byte_range(range_header: str, file_size: int) -> Tuple[int, int]:
    if file_size <= 0:
        raise ValueError("range_not_satisfiable")
    header_value = str(range_header or "").strip().lower()
    if "," in header_value:
        raise ValueError("multi_range_not_supported")
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header_value)
    if not match:
        raise ValueError("invalid_range_header")
    raw_start, raw_end = match.groups()
    if raw_start == "" and raw_end == "":
        raise ValueError("empty_range")
    if raw_start == "":
        suffix_length = int(raw_end)
        if suffix_length <= 0:
            raise ValueError("invalid_suffix")
        return max(0, file_size - suffix_length), file_size - 1
    start = int(raw_start)
    end = int(raw_end) if raw_end else file_size - 1
    if start < 0 or end < 0 or start > end:
        raise ValueError("invalid_bounds")
    if start >= file_size:
        raise ValueError("range_start_out_of_bounds")
    return start, min(end, file_size - 1)


def iter_file_chunk_range(file_path: str, start: int, end: int, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    with open(file_path, "rb") as handle:
        handle.seek(start)
        remaining = max(0, end - start + 1)
        while remaining > 0:
            chunk = handle.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
