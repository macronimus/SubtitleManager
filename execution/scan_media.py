#!/usr/bin/env python3
"""
Scan media files using subliminal library.
This script uses subliminal.scan_videos to detect media and extract metadata.
"""
import sys
import json
import os
import shutil
import subprocess
import time
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Optional, Tuple, Set, Sequence

try:
    from execution.subtitle_paths import (
        build_subdir_copy_target_path,
        normalize_fs_path,
    )
except ImportError:  # Running this file directly from the execution directory.
    from subtitle_paths import build_subdir_copy_target_path, normalize_fs_path

try:
    from subliminal import scan_video, Video, Episode, Movie
    from subliminal.core import ExternalSubtitle, parse_language_code, search_external_subtitles, refine, SUBTITLE_EXTENSIONS
    from subliminal.video import VIDEO_EXTENSIONS as SUBLIMINAL_VIDEO_EXTENSIONS
except ImportError:
    print(json.dumps({'error': 'subliminal library not installed'}))
    sys.exit(1)

try:
    from execution.subtitle_language import (
        analyze_external_subtitle,
        detect_normalized_language,
        is_unresolved_language,
        normalize_language_code_for_template,
    )
except ImportError:
    from subtitle_language import (
        analyze_external_subtitle,
        detect_normalized_language,
        is_unresolved_language,
        normalize_language_code_for_template,
    )

try:
    from execution.subtitle_coverage import CoverageRules, external_coverage, language_matches, present_languages
    from execution.subtitle_recovery import atomic_copy
    from execution.search_metadata import is_recognized_parse_failure
except ImportError:  # Running this file directly from the execution directory.
    from subtitle_coverage import CoverageRules, external_coverage, language_matches, present_languages
    from subtitle_recovery import atomic_copy
    from search_metadata import is_recognized_parse_failure

try:
    import enzyme
except ImportError:
    enzyme = None

VIDEO_EXTENSIONS = {ext.lower() for ext in SUBLIMINAL_VIDEO_EXTENSIONS} if 'SUBLIMINAL_VIDEO_EXTENSIONS' in globals() else {
    '.mkv', '.mp4', '.avi', '.mov', '.m4v', '.wmv', '.flv', '.webm'
}
SCAN_CACHE_SCHEMA = 2
SCAN_METADATA_CACHE_VERSION = 1
ENZYME_EMBEDDED_EXTENSIONS = {".mkv", ".mk3d"}
PARSER_MODES = {"AUTO", "ENZYME", "FFPROBE", "SUBLIMINAL"}
FFPROBE_TIMEOUT_SECONDS = 8
SUBTITLE_FILE_EXTENSIONS = {ext.lower() for ext in SUBTITLE_EXTENSIONS}
SCAN_ERROR_SAMPLE_LIMIT = 20


def is_video_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS


def write_progress(progress_path: Optional[str], data: Dict[str, Any]) -> None:
    if not progress_path:
        return
    try:
        progress_dir = os.path.dirname(progress_path)
        if progress_dir:
            os.makedirs(progress_dir, exist_ok=True)
        temp_path = f"{progress_path}.tmp"
        with open(temp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(temp_path, progress_path)
    except Exception:
        pass


def collect_files_by_path(
    paths: List[str],
    progress_path: Optional[str],
    job_id: Optional[str],
    min_size_bytes: Optional[int],
    ignored_normalized: Optional[Set[str]],
    excluded_normalized: Optional[Set[str]],
    scope_statuses: Optional[List[Dict[str, Any]]] = None,
    sidecars: Optional[Dict[str, List[str]]] = None,
) -> List[Tuple[str, List[str]]]:
    discovered: List[Tuple[str, List[str]]] = []
    seen = set() if len(paths) > 1 else None

    for path_str in paths:
        scope: Dict[str, Any] = {
            "path": str(path_str),
            "status": "unavailable",
            "available": False,
            "candidate_count": 0,
            "min_size_bytes": min_size_bytes,
            "below_min_size_count": 0,
            "excluded_file_count": 0,
            "excluded_folder_count": 0,
            "ignored_file_count": 0,
            "returned_count": 0,
            "error_count": 0,
            "discovery_error_count": 0,
            "errors": [],
        }
        if scope_statuses is not None:
            scope_statuses.append(scope)

        def record_discovery_error(message: str) -> None:
            detail = str(message or "discovery failed").strip() or "discovery failed"
            scope["error_count"] += 1
            scope["discovery_error_count"] += 1
            scope["errors"].append(detail)
            if scope["available"]:
                scope["status"] = "partial"

        write_progress(progress_path, {
            "job_id": job_id,
            "stage": "discovering",
            "processed": 0,
            "total": 0,
            "current_path": path_str,
            "error": None
        })

        try:
            path_exists = os.path.exists(path_str)
        except OSError:
            path_exists = False
        if not path_exists:
            scope["reason"] = "missing_or_unavailable"
            record_discovery_error("path is missing or unavailable")
            continue
        try:
            is_file = os.path.isfile(path_str)
            is_directory = os.path.isdir(path_str)
        except OSError as exc:
            is_file = False
            is_directory = False
            record_discovery_error(f"path type check failed: {exc}")

        if is_excluded_path(normalize_path(path_str), excluded_normalized):
            scope["available"] = True
            scope["status"] = "completed"
            scope["excluded"] = True
            if is_directory:
                scope["excluded_folder_count"] = 1
            elif is_file and is_video_file(path_str):
                scope["excluded_file_count"] = 1
            continue

        if not (is_file or is_directory):
            scope["reason"] = "not_a_regular_file_or_directory"
            record_discovery_error("path is not a regular file or directory")
            continue

        scope["available"] = True
        files: List[str] = []

        def consider_video(file_path: str) -> None:
            if not is_video_file(file_path):
                return
            key = normalize_path(file_path)
            if is_excluded_path(key, excluded_normalized):
                scope["excluded_file_count"] += 1
                return
            if ignored_normalized and key in ignored_normalized:
                scope["ignored_file_count"] += 1
                return
            if min_size_bytes is not None:
                try:
                    size = os.path.getsize(file_path)
                except OSError:
                    record_discovery_error(f"size check failed: {file_path}")
                    return
                if size < min_size_bytes:
                    scope["below_min_size_count"] += 1
                    return
            # Each overlapping scope gets its own count. Processing once feeds
            # the result (including failures) to all scopes in process_for_scope.
            scope["candidate_count"] += 1
            if seen is not None:
                if key in seen:
                    return
                seen.add(key)
            files.append(file_path)

        if is_file:
            consider_video(path_str)
        else:
            def on_walk_error(error: OSError) -> None:
                record_discovery_error(f"directory traversal failed: {error}")

            for root, dirs, filenames in os.walk(path_str, onerror=on_walk_error):
                normalized_root = normalize_path(root)
                if is_excluded_path(normalized_root, excluded_normalized):
                    scope["excluded_folder_count"] += 1
                    dirs[:] = []
                    continue
                child_count = len(dirs)
                dirs[:] = [
                    d for d in dirs
                    if not is_excluded_path(normalize_path(os.path.join(root, d)), excluded_normalized)
                ]
                scope["excluded_folder_count"] += child_count - len(dirs)
                if sidecars is not None:
                    sidecars[normalized_root] = sorted(
                        name for name in filenames if os.path.splitext(name)[1].lower() in SUBTITLE_FILE_EXTENSIONS
                    )
                for filename in filenames:
                    consider_video(os.path.join(root, filename))
        discovered.append((path_str, files))
        if scope["status"] != "partial":
            scope["status"] = "completed"

    return discovered


def chunked(items: List[str], size: int) -> List[List[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


normalize_path = normalize_fs_path


def get_file_fingerprint(path: str) -> Tuple[Optional[int], Optional[float]]:
    try:
        stat = os.stat(path)
    except OSError:
        return None, None
    return stat.st_size, stat.st_mtime


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def get_scan_cache_path() -> str:
    config_dir = os.environ.get("CONFIG_DIR", "config")
    return os.path.join(config_dir, "scan_metadata_cache.json")


def get_library_fallback_cache_index() -> Dict[str, Dict[str, Any]]:
    config_dir = os.environ.get("CONFIG_DIR", "config")
    library_path = os.path.join(config_dir, "library.json")
    if not os.path.exists(library_path):
        return {}

    try:
        with open(library_path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return {}

    if isinstance(data, dict):
        entries = data.values()
    elif isinstance(data, list):
        entries = data
    else:
        return {}

    index: Dict[str, Dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        if not path:
            continue
        index[normalize_path(str(path))] = dict(entry)
    return index


def normalize_last_seen_timestamp(value: Any) -> Optional[datetime]:
    token = str(value or "").strip()
    if not token:
        return None
    try:
        if token.endswith("Z"):
            token = f"{token[:-1]}+00:00"
        parsed = datetime.fromisoformat(token)
    except Exception:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def ensure_cache_entry_last_seen(entry: Dict[str, Any], now_iso: str) -> None:
    if normalize_last_seen_timestamp(entry.get("last_seen_at")) is not None:
        return
    entry["last_seen_at"] = now_iso


def load_scan_cache_index() -> Tuple[Dict[str, Dict[str, Any]], str]:
    now_iso = utc_now_iso()
    cache_path = get_scan_cache_path()
    loaded_index: Dict[str, Dict[str, Any]] = {}
    used_fallback = False

    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                entries = payload.get("entries")
                if isinstance(entries, dict):
                    for key, value in entries.items():
                        if not isinstance(value, dict):
                            continue
                        normalized_key = normalize_path(str(key))
                        item = dict(value)
                        if not str(item.get("path") or "").strip():
                            item["path"] = str(value.get("path") or key)
                        ensure_cache_entry_last_seen(item, now_iso)
                        loaded_index[normalized_key] = item
                else:
                    used_fallback = True
            else:
                used_fallback = True
        except Exception:
            used_fallback = True
    else:
        used_fallback = True

    if not used_fallback:
        return loaded_index, "scan_cache"

    fallback = get_library_fallback_cache_index()
    for normalized_key, item in fallback.items():
        ensure_cache_entry_last_seen(item, now_iso)
        loaded_index[normalized_key] = item
    return loaded_index, "library_fallback"


def save_scan_cache_index(cache_index: Dict[str, Dict[str, Any]]) -> None:
    cache_path = get_scan_cache_path()
    cache_dir = os.path.dirname(cache_path)
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
    payload = {
        "version": SCAN_METADATA_CACHE_VERSION,
        "entries": cache_index,
    }
    temp_path = f"{cache_path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(temp_path, cache_path)


def purge_stale_cache_entries(
    cache_index: Dict[str, Dict[str, Any]],
    ttl_days: int,
) -> int:
    if int(ttl_days or 0) <= 0:
        return 0

    threshold = utc_now() - timedelta(days=int(ttl_days))
    purged = 0
    for key in list(cache_index.keys()):
        entry = cache_index.get(key)
        if not isinstance(entry, dict):
            del cache_index[key]
            purged += 1
            continue
        parsed = normalize_last_seen_timestamp(entry.get("last_seen_at"))
        if parsed is None:
            continue
        if parsed < threshold:
            del cache_index[key]
            purged += 1
    return purged


def matches_cached_video(
    entry: Optional[Dict[str, Any]],
    fingerprint_size: Optional[int],
    fingerprint_mtime: Optional[float],
) -> bool:
    if not isinstance(entry, dict):
        return False
    if fingerprint_size is None or fingerprint_mtime is None:
        return False
    try:
        cached_schema = int(entry.get("_scan_cache_schema", 0) or 0)
    except (TypeError, ValueError):
        return False
    # Older loose relinks changed the path but left the original episode name.
    if entry.get("name") != os.path.basename(str(entry.get("path") or "")):
        return False
    if cached_schema != SCAN_CACHE_SCHEMA:
        return False

    try:
        cached_size = int(entry.get("_scan_fingerprint_size"))
        cached_mtime = float(entry.get("_scan_fingerprint_mtime"))
    except (TypeError, ValueError):
        return False

    return cached_size == int(fingerprint_size) and abs(cached_mtime - float(fingerprint_mtime)) <= 1e-6


def can_reuse_cached_entry(
    entry: Optional[Dict[str, Any]],
    fingerprint_size: Optional[int],
    fingerprint_mtime: Optional[float],
    embedded_detection_enabled: bool,
    subdir_detection_enabled: bool,
    parser_mode: str = "AUTO",
) -> bool:
    if not matches_cached_video(entry, fingerprint_size, fingerprint_mtime):
        return False

    if bool(entry.get("_scan_parse_failed", False)):
        return True

    if embedded_detection_enabled and (
        not entry.get("_scan_track_check") or not isinstance(entry.get("embedded_subtitle_tracks"), list)
    ):
        # A language summary alone loses multiple tracks in the same language.
        return False
    if embedded_detection_enabled and entry.get("_scan_parser_mode", "AUTO") != parser_mode:
        return False
    if embedded_detection_enabled and not bool(entry.get("_scan_embedded_detected", False)):
        return False
    if subdir_detection_enabled and not bool(entry.get("_scan_subdir_detected", False)):
        return False
    if not subdir_detection_enabled and bool(entry.get("_scan_subdir_detected", False)):
        return False

    return True


def is_same_or_child(path: str, parent: str) -> bool:
    if path == parent:
        return True
    return path.startswith(parent + os.sep)


def is_excluded_path(path: str, excluded_paths: Optional[Set[str]]) -> bool:
    if not excluded_paths:
        return False
    for excluded in excluded_paths:
        if is_same_or_child(path, excluded):
            return True
    return False


def format_episode_display(series: Optional[str], season: Optional[int], episode: Optional[int]) -> Optional[str]:
    if not series:
        return None
    if season is None or episode is None:
        return series
    try:
        season_num = int(season)
        episode_num = int(episode)
    except (TypeError, ValueError):
        return series
    return f"{series} S{season_num:02d}E{episode_num:02d}"


def normalize_language_value(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    token = str(value).strip()
    if not token:
        return None
    normalized = normalize_language_code_for_template(token)
    return normalized or token.lower()


def normalize_embedded_parser_mode(value: Optional[str]) -> str:
    mode = str(value or "AUTO").strip().upper()
    if mode not in PARSER_MODES:
        return "AUTO"
    return mode


def _inc(scan_stats: Optional[Dict[str, Any]], key: str, amount: float = 1) -> None:
    if scan_stats is None:
        return
    current = scan_stats.get(key, 0)
    scan_stats[key] = current + amount


def _append_stat_item(scan_stats: Optional[Dict[str, Any]], key: str, item: Any) -> None:
    if scan_stats is None:
        return
    existing = scan_stats.get(key)
    if not isinstance(existing, list):
        existing = []
        scan_stats[key] = existing
    existing.append(item)


def embedded_track(language, codec, title, *, index=None, number=None, forced=None,
                   hearing_impaired=None, default=None):
    """Keep FFmpeg stream indexes distinct from Matroska TrackNumber values."""
    token = codec.strip().lower() if isinstance(codec, str) else ""
    codec_name = {
        "s_text/utf8": "srt", "subrip": "srt", "s_text/ass": "ass", "s_text/ssa": "ssa",
        "s_text/webvtt": "webvtt", "s_hdmv/pgs": "pgs", "hdmv_pgs_subtitle": "pgs",
        "s_vobsub": "vobsub", "dvd_subtitle": "vobsub", "s_dvbsub": "dvb_subtitle",
    }.get(token, token)
    kind = None
    if codec_name in {"srt", "ass", "ssa", "webvtt", "mov_text", "text", "ttml"}:
        kind = "text"
    elif codec_name in {"pgs", "vobsub", "dvb_subtitle", "xsub"}:
        kind = "image"

    def flag(value):
        return bool(value) if isinstance(value, int) and value in (0, 1) else None

    return {
        "language": normalize_language_value(language) or "und",
        "stream_index": index if type(index) is int and index >= 0 else None,
        "track_number": number if type(number) is int and number > 0 else None,
        "codec": codec_name or None, "kind": kind,
        "forced": flag(forced), "hearing_impaired": flag(hearing_impaired), "default": flag(default),
        "title": title.strip()[:256] if isinstance(title, str) and title.strip() else None,
    }


def detect_embedded_subtitles_with_enzyme(
    video_path: str,
    scan_stats: Optional[Dict[str, Any]] = None,
    *, tracks: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Optional[Set[str]], bool]:
    """
    Detect embedded subtitle languages using enzyme for MKV containers.
    Returns:
        (languages, True) when detection completed successfully (languages may be empty),
        (None, False) when enzyme is unavailable, format unsupported, or parsing failed.
    """
    if enzyme is None:
        _inc(scan_stats, "enzyme_unavailable")
        _inc(scan_stats, "embedded_probe_unavailable")
        return None, False

    extension = os.path.splitext(video_path)[1].lower()
    if extension not in ENZYME_EMBEDDED_EXTENSIONS:
        _inc(scan_stats, "enzyme_skipped")
        _inc(scan_stats, "embedded_probe_skipped")
        return None, False

    _inc(scan_stats, "enzyme_attempted")
    _inc(scan_stats, "embedded_probe_attempted")

    started = time.perf_counter()
    try:
        with open(video_path, "rb") as stream:
            mkv = enzyme.MKV(stream, recurse_seek_head=False)
            if not (mkv.video_tracks or mkv.audio_tracks or mkv.subtitle_tracks):
                # An incomplete SeekHead can hide the entire Tracks element.
                raise ValueError("Missing Matroska track table")

        elapsed = time.perf_counter() - started
        _inc(scan_stats, "enzyme_seconds", elapsed)
        _inc(scan_stats, "embedded_probe_seconds", elapsed)

        parsed = [
            embedded_track(
                getattr(track, "language", None), getattr(track, "codec_id", None),
                getattr(track, "name", None), number=getattr(track, "number", None),
                forced=getattr(track, "forced", None), default=getattr(track, "default", None),
                hearing_impaired=getattr(track, "hearing_impaired", None),
            )
            for track in mkv.subtitle_tracks
        ]
        if tracks is not None:
            tracks.extend(parsed)
        languages = {track["language"] for track in parsed}

        _inc(scan_stats, "enzyme_success")
        _inc(scan_stats, "embedded_probe_success")

        return languages, True
    except Exception:
        elapsed = time.perf_counter() - started
        _inc(scan_stats, "enzyme_seconds", elapsed)
        _inc(scan_stats, "embedded_probe_seconds", elapsed)
        _inc(scan_stats, "enzyme_failed")
        _inc(scan_stats, "embedded_probe_failed")
        return None, False


def detect_embedded_subtitles_with_ffprobe(
    video_path: str,
    ffprobe_path: Optional[str],
    scan_stats: Optional[Dict[str, Any]] = None,
    *, tracks: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[Optional[Set[str]], bool]:
    executable = str(ffprobe_path or "").strip()
    if not executable:
        discovered = shutil.which("ffprobe")
        executable = discovered or ""

    if not executable:
        _inc(scan_stats, "ffprobe_unavailable")
        _inc(scan_stats, "embedded_probe_unavailable")
        return None, False

    _inc(scan_stats, "ffprobe_attempted")
    _inc(scan_stats, "embedded_probe_attempted")
    started = time.perf_counter()

    try:
        result = subprocess.run(
            [
                executable,
                "-v",
                "error",
                "-select_streams",
                "s",
                "-show_entries",
                "stream=index,codec_name:stream_tags=language,title:stream_disposition=default,forced,hearing_impaired",
                "-of",
                "json",
                video_path,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=FFPROBE_TIMEOUT_SECONDS,
        )
        elapsed = time.perf_counter() - started
        _inc(scan_stats, "ffprobe_seconds", elapsed)
        _inc(scan_stats, "embedded_probe_seconds", elapsed)

        if result.returncode != 0:
            _inc(scan_stats, "ffprobe_failed")
            _inc(scan_stats, "embedded_probe_failed")
            return None, False

        payload = json.loads(result.stdout or "{}")
        streams = payload.get("streams") if isinstance(payload, dict) else None
        if not isinstance(streams, list):
            raise ValueError("Missing FFprobe stream list")

        parsed = []
        for stream in streams:
            if not isinstance(stream, dict):
                raise ValueError("Invalid FFprobe stream")
            tags = stream.get("tags") if isinstance(stream.get("tags"), dict) else {}
            flags = stream.get("disposition") or {}
            parsed.append(embedded_track(
                tags.get("language"), stream.get("codec_name"), tags.get("title"),
                index=stream.get("index"), forced=flags.get("forced"), default=flags.get("default"),
                hearing_impaired=flags.get("hearing_impaired"),
            ))
        if tracks is not None:
            tracks.extend(parsed)
        languages = {track["language"] for track in parsed}

        _inc(scan_stats, "ffprobe_success")
        _inc(scan_stats, "embedded_probe_success")
        return languages, True
    except Exception:
        elapsed = time.perf_counter() - started
        _inc(scan_stats, "ffprobe_seconds", elapsed)
        _inc(scan_stats, "embedded_probe_seconds", elapsed)
        _inc(scan_stats, "ffprobe_failed")
        _inc(scan_stats, "embedded_probe_failed")
        return None, False


def refine_embedded_subtitles(video: Video) -> bool:
    """Populate embedded subtitle metadata using subliminal's metadata refiner."""
    try:
        refine(
            video,
            refiners=["metadata"],
            refiner_configs={"metadata": {"embedded_subtitles": True}},
        )
        return True
    except Exception:
        # Best-effort only: keep scan resilient even when metadata tools are unavailable.
        return False


def subtitle_identity_key(subtitle: Any) -> Tuple[bool, str, str]:
    return (
        bool(getattr(subtitle, "embedded", False)),
        str(getattr(subtitle, "language", "")),
        str(getattr(subtitle, "subtitle_path", "") or ""),
    )


def merge_external_subtitles(video: Video, video_path: str) -> None:
    """Merge discovered external subtitles into video.subtitles without duplicates."""
    try:
        external_subs = search_external_subtitles(video_path)
    except Exception:
        return

    existing_keys = {subtitle_identity_key(subtitle) for subtitle in (video.subtitles or [])}
    for external_subtitle in external_subs.values():
        subtitle_key = subtitle_identity_key(external_subtitle)
        if subtitle_key in existing_keys:
            continue
        video.subtitles.append(external_subtitle)
        existing_keys.add(subtitle_key)


def find_case_insensitive_subdirectory(parent_dir: str, child_name: str) -> Optional[str]:
    if not parent_dir or not os.path.isdir(parent_dir):
        return None
    target = str(child_name or "").strip().lower()
    if not target:
        return None
    try:
        for entry in os.listdir(parent_dir):
            if entry.strip().lower() == target:
                candidate = os.path.join(parent_dir, entry)
                if os.path.isdir(candidate):
                    return candidate
    except Exception:
        return None
    return None


def resolve_subdir_search_directory(video_path: str, is_episode: bool) -> Optional[str]:
    video_dir = os.path.dirname(video_path)
    if is_episode:
        episode_name = os.path.splitext(os.path.basename(video_path))[0]
        episode_subdir_direct = find_case_insensitive_subdirectory(video_dir, episode_name)
        if episode_subdir_direct:
            return episode_subdir_direct
    subs_dir = find_case_insensitive_subdirectory(video_dir, "subs")
    if not subs_dir:
        return None
    if is_episode:
        episode_name = os.path.splitext(os.path.basename(video_path))[0]
        episode_subdir = find_case_insensitive_subdirectory(subs_dir, episode_name)
        if episode_subdir:
            return episode_subdir
    return subs_dir


def build_subdir_subtitle_entry(video_path: str, subtitle_path: str) -> Optional[Dict[str, Any]]:
    root = os.path.splitext(os.path.basename(subtitle_path))[0]
    detection = detect_normalized_language(root, current_language=None)
    normalized_lang = normalize_language_value(detection.get("normalized_lang"))
    if not normalized_lang or is_unresolved_language(normalized_lang):
        return None

    normalized_flags = [flag for flag in (detection.get("normalized_flags") or []) if str(flag).strip().lower() in {"forced", "hi"}]
    return {
        "language": normalized_lang,
        "raw_language": "und",
        "path": subtitle_path,
        "detected_by_normalization": True,
        "normalized_lang": normalized_lang,
        "normalized_language_name": detection.get("normalized_language_name"),
        "normalized_flags": normalized_flags,
        "rename_preview_path": None,
        "needs_manual_language_assignment": False,
        "source": "subdir",
    }


def detect_subdir_subtitle_entries(video_path: str, is_episode: bool) -> List[Dict[str, Any]]:
    search_dir = resolve_subdir_search_directory(video_path, is_episode)
    if not search_dir:
        return []

    entries: List[Dict[str, Any]] = []
    try:
        for name in sorted(os.listdir(search_dir), key=lambda value: value.lower()):
            candidate_path = os.path.join(search_dir, name)
            if not os.path.isfile(candidate_path):
                continue
            if os.path.splitext(name)[1].lower() not in SUBTITLE_FILE_EXTENSIONS:
                continue
            parsed = build_subdir_subtitle_entry(video_path, candidate_path)
            if parsed is not None:
                entries.append(parsed)
    except Exception:
        return []
    return entries


def find_missing_desired_languages(desired_languages: Sequence[str], available_languages: Set[str]) -> List[str]:
    normalized_desired = []
    seen: Set[str] = set()
    for lang in desired_languages:
        token = normalize_language_value(lang)
        if not token or token in seen:
            continue
        seen.add(token)
        normalized_desired.append(token)
    if not normalized_desired:
        return []
    missing: List[str] = []
    for desired in normalized_desired:
        if not any(language_matches(available, desired) for available in available_languages):
            missing.append(desired)
    return missing


build_subdir_copy_target_path_v2 = build_subdir_copy_target_path


def copy_subdir_subtitles_for_missing_desired(
    video_path: str,
    subdir_entries: Sequence[Dict[str, Any]],
    desired_languages: Sequence[str],
    available_languages: Set[str],
    scan_stats: Optional[Dict[str, Any]] = None,
    rules: CoverageRules = CoverageRules(),
) -> int:
    missing_languages = find_missing_desired_languages(desired_languages, available_languages)
    if not missing_languages:
        return 0

    candidates = [
        entry for entry in subdir_entries
        if external_coverage(entry, rules).status == "covered"
        and any(language_matches(entry.get("language", ""), missing) for missing in missing_languages)
    ]
    if not candidates:
        return 0

    copied_count = 0
    for entry in sorted(candidates, key=lambda item: str(item.get("path", "")).lower()):
        source_path = str(entry.get("path") or "").strip()
        if not source_path:
            _inc(scan_stats, "subdir_copy_failed")
            continue

        normalized_lang = normalize_language_value(entry.get("normalized_lang") or entry.get("language"))
        if not normalized_lang:
            _inc(scan_stats, "subdir_copy_failed")
            continue

        target_path = build_subdir_copy_target_path_v2(video_path, source_path, normalized_lang)
        if not target_path:
            _inc(scan_stats, "subdir_copy_failed")
            continue
        if os.path.exists(target_path):
            _inc(scan_stats, "subdir_copy_skipped_existing")
            continue

        try:
            atomic_copy(source_path, target_path)
            copied_count += 1
            _inc(scan_stats, "subdir_copied")
            _append_stat_item(scan_stats, "subdir_copied_paths", target_path)
        except Exception:
            _inc(scan_stats, "subdir_copy_failed")
            continue

    return copied_count


def collect_subtitle_fields(
    video: Video,
    video_path: str,
    subdir_entries: Optional[Sequence[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], Set[str], Set[str], Set[str], Set[str]]:
    subtitle_details: List[Dict[str, Any]] = []
    embedded_languages: Set[str] = set()
    external_languages: Set[str] = set()
    subdir_languages: Set[str] = set()
    all_languages: Set[str] = set()
    video_dir = os.path.dirname(video_path)

    for subtitle in video.subtitles:
        raw_language = normalize_language_value(str(subtitle.language)) or "und"

        if subtitle.embedded:
            embedded_languages.add(raw_language)
            all_languages.add(raw_language)
            continue

        subtitle_path = subtitle.subtitle_path
        if not subtitle_path:
            continue
        if subtitle_path and not os.path.isabs(subtitle_path):
            subtitle_path = os.path.join(video_dir, subtitle_path)

        normalized = analyze_external_subtitle(video_path, subtitle_path, raw_language)
        detected_language = normalized.get("normalized_lang") if normalized.get("detected_by_normalization") else raw_language
        display_language = normalize_language_value(detected_language) or raw_language or "und"
        external_languages.add(display_language)
        all_languages.add(display_language)
        needs_manual_assignment = is_unresolved_language(display_language) and not bool(normalized.get("normalized_lang"))

        subtitle_details.append({
            'language': display_language,
            'raw_language': raw_language,
            'path': subtitle_path,
            'detected_by_normalization': bool(normalized.get("detected_by_normalization")),
            'normalized_lang': normalized.get("normalized_lang"),
            'normalized_language_name': normalized.get("normalized_language_name"),
            'normalized_flags': normalized.get("normalized_flags") or [],
            'rename_preview_path': normalized.get("rename_preview_path"),
            'needs_manual_language_assignment': needs_manual_assignment,
            'source': 'local',
        })

    for entry in (subdir_entries or []):
        subtitle_path = str(entry.get("path") or "").strip()
        if not subtitle_path:
            continue
        display_language = normalize_language_value(entry.get("language")) or "und"
        subdir_languages.add(display_language)
        external_languages.add(display_language)
        all_languages.add(display_language)
        subtitle_details.append({
            'language': display_language,
            'raw_language': normalize_language_value(entry.get("raw_language")) or "und",
            'path': subtitle_path,
            'detected_by_normalization': bool(entry.get("detected_by_normalization", True)),
            'normalized_lang': entry.get("normalized_lang"),
            'normalized_language_name': entry.get("normalized_language_name"),
            'normalized_flags': entry.get("normalized_flags") or [],
            'rename_preview_path': None,
            'needs_manual_language_assignment': False,
            'source': 'subdir',
        })

    for language in video.subtitle_languages:
        normalized_language = normalize_language_value(str(language))
        if normalized_language:
            all_languages.add(normalized_language)

    return subtitle_details, embedded_languages, external_languages, subdir_languages, all_languages


def is_parse_failure_exception(exc: Exception) -> bool:
    """Compatibility alias for the shared narrow parser-failure classifier."""
    return is_recognized_parse_failure(exc)


def build_unrecognized_fallback_entry(
    file_path: str,
    fingerprint_size: Optional[int],
    fingerprint_mtime: Optional[float],
    error_text: str,
) -> Dict[str, Any]:
    base_name = os.path.basename(file_path)
    display_name = os.path.splitext(base_name)[0] or base_name
    trimmed_error = str(error_text or "").strip()
    if len(trimmed_error) > 240:
        trimmed_error = f"{trimmed_error[:237]}..."

    return {
        "path": file_path,
        "name": base_name,
        "display_name": display_name,
        "type": "video",
        "size": int(fingerprint_size if fingerprint_size is not None else 0),
        "modified_time": float(fingerprint_mtime if fingerprint_mtime is not None else 0.0),
        "has_subtitle": False,
        "subtitle_languages": [],
        "embedded_subtitle_languages": [],
        "external_subtitle_languages": [],
        "subdir_subtitle_languages": [],
        "subtitles": [],
        "_scan_fingerprint_size": int(fingerprint_size) if fingerprint_size is not None else None,
        "_scan_fingerprint_mtime": float(fingerprint_mtime) if fingerprint_mtime is not None else None,
        "_scan_cache_schema": SCAN_CACHE_SCHEMA,
        "_scan_embedded_detected": False,
        "_scan_subdir_detected": False,
        "_scan_parse_failed": True,
        "_scan_parse_error": trimmed_error,
    }


def missing_relink_source(old_path: str, sidecars: Dict[str, List[str]]) -> bool:
    # Only trust a missing file in a directory actually visited in this scan.
    parent = os.path.dirname(old_path)
    if normalize_path(parent) not in sidecars:
        return False
    try:
        os.stat(old_path)
    except FileNotFoundError:
        return os.path.isdir(parent)
    except OSError:
        return False
    return False


def refresh_cached_entry_path_subtitles(
    entry: Dict[str, Any],
    video_path: str,
    detect_subdir_external_subtitles: bool,
    *,
    sidecar_names: Optional[List[str]] = None,
    copy_subdir: bool = False,
    coverage_rules: CoverageRules = CoverageRules(),
    desired_languages: Sequence[str] = (),
    scan_stats: Optional[Dict[str, Any]] = None,
) -> None:
    """Reuse the video probe, but rebuild external coverage from this scan."""
    video = Video(video_path)
    if sidecar_names is None:
        # A single-file scan has no directory discovery pass.
        merge_external_subtitles(video, video_path)
    else:
        filename = os.path.basename(video_path)
        stem = os.path.splitext(filename)[0]
        for i in range(bisect_left(sidecar_names, stem), len(sidecar_names)):
            name = sidecar_names[i]
            if not name.startswith(stem):
                break
            code = parse_language_code(name, filename)
            if code is not None:
                video.subtitles.append(ExternalSubtitle.from_language_code(code, subtitle_path=name))

    embedded = set(entry.get("embedded_subtitle_languages") or [])
    subdir_entries = []
    if detect_subdir_external_subtitles:
        subdir_entries = detect_subdir_subtitle_entries(video_path, entry.get("type") == "episode")
        _inc(scan_stats, "subdir_detected", len(subdir_entries))
        if copy_subdir and subdir_entries:
            local, _, _, _, _ = collect_subtitle_fields(video, video_path)
            available = present_languages({
                "subtitles": local, "embedded_subtitle_languages": embedded,
                "embedded_subtitle_tracks": entry.get("embedded_subtitle_tracks"),
            }, coverage_rules)
            if copy_subdir_subtitles_for_missing_desired(
                video_path, subdir_entries, desired_languages, available, scan_stats, coverage_rules
            ):
                merge_external_subtitles(video, video_path)

    details, _, external, subdir, _ = collect_subtitle_fields(video, video_path, subdir_entries)
    entry["external_subtitle_languages"] = sorted(external)
    entry["subdir_subtitle_languages"] = sorted(subdir)
    entry["subtitle_languages"] = sorted(embedded | external)
    entry["subtitles"] = details
    entry["has_subtitle"] = bool(embedded or external)
    entry["_scan_subdir_detected"] = bool(detect_subdir_external_subtitles)


def video_to_dict(
    video: Video,
    source_path: Optional[str] = None,
    embedded_subtitle_detection_enabled: bool = True,
    embedded_subtitle_parser_mode: str = "AUTO",
    detect_subdir_external_subtitles: bool = False,
    copy_subdir_subtitles_next_to_media: bool = False,
    desired_languages: Optional[List[str]] = None,
    ffprobe_path: Optional[str] = None,
    file_size: Optional[int] = None,
    file_mtime: Optional[float] = None,
    scan_stats: Optional[Dict[str, Any]] = None,
    cached_embedded_languages: Optional[Set[str]] = None,
    cached_embedded_detected: bool = False,
    cached_embedded_tracks: Optional[List[Dict[str, Any]]] = None,
    coverage_rules: CoverageRules = CoverageRules(),
) -> Dict[str, Any]:
    """
    Convert a subliminal Video object (Episode or Movie) to a dictionary.
    Includes rich metadata and backward-compatible fields.
    """
    # Force search for external subtitles if they haven't been scanned/attached yet
    video_path_str = str(source_path or video.name)
    parser_mode = normalize_embedded_parser_mode(embedded_subtitle_parser_mode)

    embedded_detected = False
    detector_embedded_languages: Optional[Set[str]] = None
    tracks = []

    if embedded_subtitle_detection_enabled:
        detector_success = False

        if parser_mode == "AUTO":
            detector_embedded_languages, detector_success = detect_embedded_subtitles_with_enzyme(
                video_path_str,
                tracks=tracks,
                scan_stats=scan_stats,
            )
            if not detector_success:
                detector_embedded_languages, detector_success = detect_embedded_subtitles_with_ffprobe(
                    video_path_str,
                    ffprobe_path,
                    tracks=tracks,
                    scan_stats=scan_stats,
                )
            if detector_success:
                embedded_detected = True
            else:
                _inc(scan_stats, "embedded_probe_fallback")
                _inc(scan_stats, "subliminal_attempted")
                refine_started = time.perf_counter()
                if refine_embedded_subtitles(video):
                    embedded_detected = True
                    _inc(scan_stats, "embedded_refined")
                    _inc(scan_stats, "subliminal_success")
                else:
                    _inc(scan_stats, "subliminal_failed")
                refine_elapsed = time.perf_counter() - refine_started
                _inc(scan_stats, "subliminal_seconds", refine_elapsed)
                _inc(scan_stats, "embedded_refine_seconds", refine_elapsed)
        elif parser_mode == "ENZYME":
            detector_embedded_languages, detector_success = detect_embedded_subtitles_with_enzyme(
                video_path_str,
                tracks=tracks,
                scan_stats=scan_stats,
            )
            embedded_detected = detector_success
        elif parser_mode == "FFPROBE":
            detector_embedded_languages, detector_success = detect_embedded_subtitles_with_ffprobe(
                video_path_str,
                ffprobe_path,
                tracks=tracks,
                scan_stats=scan_stats,
            )
            embedded_detected = detector_success
        else:  # SUBLIMINAL
            _inc(scan_stats, "subliminal_attempted")
            refine_started = time.perf_counter()
            if refine_embedded_subtitles(video):
                embedded_detected = True
                _inc(scan_stats, "embedded_refined")
                _inc(scan_stats, "subliminal_success")
            else:
                _inc(scan_stats, "subliminal_failed")
            refine_elapsed = time.perf_counter() - refine_started
            _inc(scan_stats, "subliminal_seconds", refine_elapsed)
            _inc(scan_stats, "embedded_refine_seconds", refine_elapsed)

    merge_external_subtitles(video, video_path_str)

    subdir_entries: List[Dict[str, Any]] = []
    if detect_subdir_external_subtitles:
        subdir_entries = detect_subdir_subtitle_entries(video_path_str, isinstance(video, Episode))
        _inc(scan_stats, "subdir_detected", float(len(subdir_entries)))

    if subdir_entries and copy_subdir_subtitles_next_to_media:
        local, embedded, _, _, _ = collect_subtitle_fields(video, video_path_str)
        fallback = detector_embedded_languages is None and parser_mode != "SUBLIMINAL"
        known_languages = cached_embedded_languages if fallback else detector_embedded_languages
        available_languages_for_copy = present_languages({
            "subtitles": local,
            "embedded_subtitle_languages": embedded | (known_languages or set()),
            "embedded_subtitle_tracks": cached_embedded_tracks if fallback else tracks,
        }, coverage_rules)
        copied_subdir_count = copy_subdir_subtitles_for_missing_desired(
            video_path_str,
            subdir_entries,
            desired_languages or [],
            available_languages_for_copy,
            scan_stats=scan_stats, rules=coverage_rules,
        )
        if copied_subdir_count > 0:
            merge_external_subtitles(video, video_path_str)

    subtitle_details, embedded_languages_set, external_languages_set, subdir_languages_set, subtitle_languages_set = collect_subtitle_fields(
        video,
        video_path_str,
        subdir_entries if detect_subdir_external_subtitles else [],
    )

    # A fallback to old track data must not mark a new parser as successful.
    probed_mode = parser_mode if embedded_detected else None
    if embedded_subtitle_detection_enabled:
        if detector_embedded_languages is not None:
            embedded_languages_set = set(embedded_languages_set) | set(detector_embedded_languages)
        elif not embedded_detected or (parser_mode == "AUTO" and cached_embedded_languages):
            # A language-only fallback cannot verify or replace known stream details.
            embedded_languages_set.update(cached_embedded_languages or ())
            embedded_detected = embedded_detected or cached_embedded_detected
            probed_mode = None
        subtitle_languages_set = set(external_languages_set) | set(embedded_languages_set)
    elif cached_embedded_languages is not None:
        # If embedded detection is disabled and fingerprint matches cached entry,
        # preserve previously known embedded metadata instead of downgrading it.
        embedded_languages_set = set(cached_embedded_languages)
        subtitle_languages_set = set(external_languages_set) | set(embedded_languages_set)

    if file_mtime is None:
        _, file_mtime = get_file_fingerprint(video_path_str)
    if file_size is None:
        file_size, _ = get_file_fingerprint(video_path_str)

    base_name = os.path.basename(video_path_str)
    display_name = base_name

    # Base fields common to all videos
    data = {
        'path': video_path_str,
        'name': base_name,
        'display_name': display_name,
        'size': int(file_size if file_size is not None else (video.size or 0)),
        'modified_time': float(file_mtime or 0.0), # New field for sorting
        'has_subtitle': len(subtitle_languages_set) > 0,
        'subtitle_languages': sorted(subtitle_languages_set),
        'embedded_subtitle_languages': sorted(embedded_languages_set),
        'embedded_subtitle_tracks': tracks if probed_mode else (cached_embedded_tracks or []),
        'external_subtitle_languages': sorted(external_languages_set),
        'subdir_subtitle_languages': sorted(subdir_languages_set),
        'subtitles': subtitle_details, # New field with explicit paths
        'resolution': video.resolution,
        'video_codec': video.video_codec,
        'audio_codec': video.audio_codec,
        'year': video.year,
        'imdb_id': video.external_ids.get('imdb_id'),
        'hashes': video.hashes,
        '_scan_fingerprint_size': int(file_size) if file_size is not None else None,
        '_scan_fingerprint_mtime': float(file_mtime) if file_mtime is not None else None,
        '_scan_cache_schema': SCAN_CACHE_SCHEMA,
        '_scan_parser_mode': probed_mode,
        '_scan_track_check': bool(probed_mode),
        '_scan_embedded_detected': bool(
            embedded_detected if embedded_subtitle_detection_enabled else cached_embedded_detected
        ),
        '_scan_subdir_detected': bool(detect_subdir_external_subtitles),
    }

    # Helper to serialize Country
    if video.country:
        data['country'] = str(video.country)

    # Specific fields for Episode
    if isinstance(video, Episode):
        episode_display = format_episode_display(video.series, video.season, video.episode)
        if episode_display:
            data['display_name'] = episode_display
        data.update({
            'type': 'episode',
            'series': video.series,
            'season': video.season,
            'episode': video.episode,
            'title': video.title,
            'tvdb_id': video.external_ids.get('tvdb_id'),
            'series_imdb_id': video.external_ids.get('series_imdb_id'),
            'original_series': video.original_series
        })
    # Specific fields for Movie
    elif isinstance(video, Movie):
        if video.title:
            if video.year:
                data['display_name'] = f"{video.title} ({video.year})"
            else:
                data['display_name'] = video.title
        data.update({
            'type': 'movie',
            'title': video.title,
            'alternative_titles': video.alternative_titles
        })
    else:
        data['type'] = 'video'

    return data


def is_cancelled(cancel_path: Optional[str]) -> bool:
    if not cancel_path:
        return False
    return os.path.exists(cancel_path)


def scan_paths(
    paths: List[str],
    batch_size: int,
    progress_path: Optional[str],
    job_id: Optional[str],
    cancel_path: Optional[str],
    min_size_bytes: Optional[int],
    ignored_paths: Optional[List[str]],
    excluded_paths: Optional[List[str]],
    embedded_subtitle_detection_enabled: bool,
    embedded_subtitle_parser_mode: str,
    detect_subdir_external_subtitles: bool,
    copy_subdir_subtitles_next_to_media: bool,
    desired_languages: Optional[List[str]],
    ffprobe_path: Optional[str],
    scan_metadata_cache_enabled: bool,
    scan_cache_ttl_days: int,
    force_refresh_metadata: bool,
    capture_all_scan_errors: bool,
    coverage_rules: CoverageRules = CoverageRules(),
) -> Tuple[List[Dict[str, Any]], List[str], bool, Dict[str, Any]]:
    """Scan multiple paths using subliminal.scan_videos with progress tracking."""
    all_results: List[Dict[str, Any]] = []
    errors: List[str] = []
    error_total = 0
    stats: Dict[str, Any] = {
        "candidate_count": 0,
        "error_total": 0,
        "errors_truncated": False,
        "parse_fallback_count": 0,
        "parse_fallback_with_subtitles": 0,
        "parse_fallback_samples": [],
        "cached_reused": 0,
        "relinked_count": 0,
        "rescanned": 0,
        "cache_source": "scan_cache",
        "cache_purged_count": 0,
        "cache_entry_count": 0,
        "embedded_refined": 0,
        "embedded_probe_attempted": 0,
        "embedded_probe_success": 0,
        "embedded_probe_failed": 0,
        "embedded_probe_fallback": 0,
        "embedded_probe_unavailable": 0,
        "embedded_probe_skipped": 0,
        "enzyme_attempted": 0,
        "enzyme_success": 0,
        "enzyme_failed": 0,
        "enzyme_unavailable": 0,
        "enzyme_skipped": 0,
        "ffprobe_attempted": 0,
        "ffprobe_success": 0,
        "ffprobe_failed": 0,
        "ffprobe_unavailable": 0,
        "ffprobe_skipped": 0,
        "subliminal_attempted": 0,
        "subliminal_success": 0,
        "subliminal_failed": 0,
        "scan_video_seconds": 0.0,
        "enzyme_seconds": 0.0,
        "ffprobe_seconds": 0.0,
        "subliminal_seconds": 0.0,
        "embedded_probe_seconds": 0.0,
        "embedded_refine_seconds": 0.0,
        "subdir_detected": 0,
        "subdir_copied": 0,
        "subdir_copy_skipped_existing": 0,
        "subdir_copy_failed": 0,
        "subdir_copied_paths": [],
        "scan_scopes": [],
        "completed_scan_paths": [],
        "incomplete_scan_paths": [],
    }
    ignored_normalized = {normalize_path(path) for path in (ignored_paths or []) if path}
    excluded_normalized = {normalize_path(path) for path in (excluded_paths or []) if path}
    cache_index, cache_source = load_scan_cache_index()
    cache_purged_count = purge_stale_cache_entries(cache_index, scan_cache_ttl_days)
    stats["cache_source"] = cache_source
    stats["cache_purged_count"] = int(cache_purged_count)
    scope_statuses: List[Dict[str, Any]] = []
    sidecars: Dict[str, List[str]] = {}
    discovered = collect_files_by_path(
        paths,
        progress_path,
        job_id,
        min_size_bytes,
        ignored_normalized,
        excluded_normalized,
        scope_statuses,
        sidecars,
    )
    # Index the pre-scan cache only. Never transfer an identity between two
    # newly discovered episodes or choose between duplicate source/target names.
    prior_by_name: Dict[str, Optional[str]] = {}
    discovered_names = Counter()
    reuse_metadata = scan_metadata_cache_enabled and not force_refresh_metadata
    if reuse_metadata and cache_index:
        for key, row in cache_index.items():
            name = os.path.basename(str(row.get("path") or ""))
            prior_by_name[name] = key if name not in prior_by_name else None
        discovered_names.update(os.path.basename(path) for _, files in discovered for path in files)
    stats["scan_scopes"] = scope_statuses
    for scope in scope_statuses:
        scope_errors = [
            str(error).strip()
            for error in (scope.get("errors") or [])
            if str(error or "").strip()
        ]
        if scope_errors:
            errors.extend(
                f"{scope.get('path')}: {error}"
                for error in scope_errors
                if len(errors) < SCAN_ERROR_SAMPLE_LIMIT
            )
        error_total += int(scope.get("discovery_error_count", 0) or 0)
    total = sum(len(files) for _, files in discovered)
    stats["candidate_count"] = int(total)
    parse_fallback_sample_paths: Set[str] = set()

    def finalize_stats() -> None:
        stats["error_total"] = int(error_total)
        stats["errors_truncated"] = bool(error_total > len(errors))
        stats["cache_entry_count"] = int(len(cache_index))
        completed_scan_paths: List[str] = []
        incomplete_scan_paths: List[str] = []
        for scope in scope_statuses:
            scope_path = str(scope.get("path") or "")
            scope_complete = (
                bool(scope_path)
                and str(scope.get("status") or "") == "completed"
                and int(scope.get("error_count", 0) or 0) == 0
                and int(scope.get("returned_count", 0) or 0) >= int(scope.get("candidate_count", 0) or 0)
            )
            target = completed_scan_paths if scope_complete else incomplete_scan_paths
            if scope_path and scope_path not in target:
                target.append(scope_path)
        stats["completed_scan_paths"] = completed_scan_paths
        stats["incomplete_scan_paths"] = incomplete_scan_paths

    def flush_cache() -> None:
        try:
            save_scan_cache_index(cache_index)
        except Exception:
            pass

    if total == 0:
        finalize_stats()
        flush_cache()
        write_progress(progress_path, {
            "job_id": job_id,
            "stage": "done",
            "processed": 0,
            "total": 0,
            "current_path": None,
            "error": None
        })
        return all_results, errors, False, stats

    processed = 0

    def process_discovered_file(file_path: str) -> bool:
        nonlocal error_total
        normalized_video = normalize_path(file_path)
        if is_excluded_path(normalized_video, excluded_normalized):
            return True
        if ignored_normalized and normalized_video in ignored_normalized:
            return True

        fingerprint_size, fingerprint_mtime = get_file_fingerprint(file_path)
        cached_entry = cache_index.get(normalized_video)
        sidecar_names = sidecars.get(normalize_path(os.path.dirname(file_path)))
        try:
            if reuse_metadata:
                name = os.path.basename(file_path)
                source_key = normalized_video
                if cached_entry is None and discovered_names[name] == 1:
                    previous_key = prior_by_name.get(name)
                    previous = cache_index.get(previous_key) if previous_key else None
                    if previous and missing_relink_source(previous["path"], sidecars):
                        source_key = previous_key
                source = cache_index.get(source_key)
                if can_reuse_cached_entry(
                    source, fingerprint_size, fingerprint_mtime, embedded_subtitle_detection_enabled,
                    detect_subdir_external_subtitles, embedded_subtitle_parser_mode,
                ):
                    reused = dict(source, path=file_path, last_seen_at=utc_now_iso())
                    refresh_cached_entry_path_subtitles(
                        reused, file_path, detect_subdir_external_subtitles, sidecar_names=sidecar_names,
                        copy_subdir=copy_subdir_subtitles_next_to_media, desired_languages=desired_languages,
                        coverage_rules=coverage_rules,
                        scan_stats=stats,
                    )
                    if source_key != normalized_video:
                        reused["_scan_relinked_from_path"] = source["path"]
                        del cache_index[source_key]
                        stats["relinked_count"] += 1
                    else:
                        stats["cached_reused"] += 1
                    cache_index[normalized_video] = reused
                    all_results.append(reused)
                    return True

            scan_video_started = time.perf_counter()
            video = scan_video(file_path)
            stats["scan_video_seconds"] += time.perf_counter() - scan_video_started
            stats["rescanned"] += 1
            cached_embedded_languages: Optional[Set[str]] = None
            cached_embedded_detected = False
            cached_tracks = None
            if matches_cached_video(cached_entry, fingerprint_size, fingerprint_mtime):
                cached_tracks = cached_entry.get("embedded_subtitle_tracks")
                cached_embedded_languages = {
                    normalize_language_value(str(lang)) or str(lang).strip().lower()
                    for lang in (cached_entry.get("embedded_subtitle_languages") or [])
                    if str(lang).strip()
                }
                cached_embedded_detected = bool(cached_entry.get("_scan_embedded_detected", False))
            scanned_entry = video_to_dict(
                video,
                source_path=file_path,
                embedded_subtitle_detection_enabled=embedded_subtitle_detection_enabled,
                embedded_subtitle_parser_mode=embedded_subtitle_parser_mode,
                detect_subdir_external_subtitles=detect_subdir_external_subtitles,
                copy_subdir_subtitles_next_to_media=copy_subdir_subtitles_next_to_media,
                desired_languages=desired_languages or [],
                ffprobe_path=ffprobe_path,
                file_size=fingerprint_size,
                file_mtime=fingerprint_mtime,
                scan_stats=stats,
                cached_embedded_languages=cached_embedded_languages,
                cached_embedded_detected=cached_embedded_detected,
                cached_embedded_tracks=cached_tracks,
                coverage_rules=coverage_rules,
            )
            scanned_entry["last_seen_at"] = utc_now_iso()
            cache_index[normalized_video] = scanned_entry
            all_results.append(scanned_entry)
            return True
        except Exception as exc:
            if is_parse_failure_exception(exc):
                fallback_entry = build_unrecognized_fallback_entry(
                    file_path=file_path,
                    fingerprint_size=fingerprint_size,
                    fingerprint_mtime=fingerprint_mtime,
                    error_text=str(exc),
                )
                refresh_cached_entry_path_subtitles(
                    fallback_entry, file_path, detect_subdir_external_subtitles, sidecar_names=sidecar_names,
                )
                fallback_entry["last_seen_at"] = utc_now_iso()
                cache_index[normalized_video] = fallback_entry
                all_results.append(fallback_entry)
                stats["parse_fallback_count"] = int(stats.get("parse_fallback_count", 0) or 0) + 1
                if bool(fallback_entry.get("has_subtitle")):
                    stats["parse_fallback_with_subtitles"] = int(
                        stats.get("parse_fallback_with_subtitles", 0) or 0
                    ) + 1

                normalized_sample_key = normalize_path(file_path)
                if (
                    normalized_sample_key not in parse_fallback_sample_paths
                    and len(stats["parse_fallback_samples"]) < SCAN_ERROR_SAMPLE_LIMIT
                ):
                    parse_fallback_sample_paths.add(normalized_sample_key)
                    stats["parse_fallback_samples"].append(f"{file_path}: {exc}")
                return True

            error_total += 1
            if capture_all_scan_errors or len(errors) < SCAN_ERROR_SAMPLE_LIMIT:
                errors.append(f"{file_path}: {exc}")
            return False

    def path_is_under_scope(file_path: str, scope_path: str) -> bool:
        normalized_file = normalize_path(file_path)
        normalized_scope = normalize_path(scope_path)
        if normalized_file == normalized_scope:
            return True
        try:
            return os.path.commonpath([normalized_file, normalized_scope]) == normalized_scope
        except ValueError:
            return False

    def process_for_scope(file_path: str) -> None:
        before = len(errors)
        succeeded = process_discovered_file(file_path)
        for scope in scope_statuses:
            if not path_is_under_scope(file_path, str(scope.get("path") or "")):
                continue
            if succeeded:
                scope["returned_count"] += 1
            else:
                scope["error_count"] += 1
                if not scope["errors"] and len(errors) > before:
                    scope["errors"].append(errors[-1])
                scope["status"] = "partial"

    if batch_size == 0:
        for scan_path, files in discovered:
            if not files:
                continue
            if is_cancelled(cancel_path):
                write_progress(progress_path, {
                    "job_id": job_id,
                    "stage": "cancelled",
                    "processed": processed,
                    "total": total,
                    "current_path": scan_path,
                    "error": None
                })
                finalize_stats()
                flush_cache()
                return all_results, errors, True, stats
            write_progress(progress_path, {
                "job_id": job_id,
                "stage": "scanning",
                "processed": processed,
                "total": total,
                "current_path": scan_path,
                "error": None
            })
            if os.path.isfile(scan_path):
                process_for_scope(scan_path)
            else:
                for file_path in files:
                    process_for_scope(file_path)
            processed += len(files)
            write_progress(progress_path, {
                "job_id": job_id,
                "stage": "scanning",
                "processed": processed,
                "total": total,
                "current_path": scan_path,
                "error": None
            })
    else:
        all_files = [file_path for _, files in discovered for file_path in files]
        for batch in chunked(all_files, batch_size):
            if not batch:
                continue
            if is_cancelled(cancel_path):
                write_progress(progress_path, {
                    "job_id": job_id,
                    "stage": "cancelled",
                    "processed": processed,
                    "total": total,
                    "current_path": batch[0],
                    "error": None
                })
                finalize_stats()
                flush_cache()
                return all_results, errors, True, stats
            current_path = batch[0]
            write_progress(progress_path, {
                "job_id": job_id,
                "stage": "scanning",
                "processed": processed,
                "total": total,
                "current_path": current_path,
                "error": None
            })
            for file_path in batch:
                if is_cancelled(cancel_path):
                    write_progress(progress_path, {
                        "job_id": job_id,
                        "stage": "cancelled",
                        "processed": processed,
                        "total": total,
                        "current_path": file_path,
                        "error": None
                    })
                    finalize_stats()
                    flush_cache()
                    return all_results, errors, True, stats
                process_for_scope(file_path)
            processed += len(batch)
            write_progress(progress_path, {
                "job_id": job_id,
                "stage": "scanning",
                "processed": processed,
                "total": total,
                "current_path": current_path,
                "error": None
            })

    write_progress(progress_path, {
        "job_id": job_id,
        "stage": "done",
        "processed": processed,
        "total": total,
        "current_path": None,
        "error": None
    })
    finalize_stats()
    flush_cache()
    return all_results, errors, False, stats


def main():
    """Main entry point for the scan_media script."""
    if len(sys.argv) < 2:
        # Default empty output
        print(json.dumps({'success': False, 'error': 'No paths provided'}))
        sys.exit(1)

    if sys.argv[1] in {"-h", "--help"}:
        print("usage: scan_media.py <JSON payload or path>")
        print("Scan media paths and emit the result as JSON.")
        return
    
    # Paths are provided as JSON array or object payload
    try:
        payload = json.loads(sys.argv[1])
    except json.JSONDecodeError:
        payload = [sys.argv[1]]

    if isinstance(payload, dict):
        paths = payload.get('paths') or []
        progress_path = payload.get('progress_path')
        job_id = payload.get('job_id')
        batch_size = payload.get('batch_size')
        cancel_path = payload.get('cancel_path')
        min_size_bytes = payload.get('min_size_bytes')
        ignored_paths = payload.get('ignored_paths') or []
        excluded_paths = payload.get('excluded_paths') or []
        embedded_subtitle_detection_enabled = bool(payload.get('embedded_subtitle_detection_enabled', True))
        embedded_subtitle_parser_mode = normalize_embedded_parser_mode(payload.get('embedded_subtitle_parser_mode', 'AUTO'))
        detect_subdir_external_subtitles = bool(payload.get('detect_subdir_external_subtitles', False))
        copy_subdir_subtitles_next_to_media = bool(payload.get('copy_subdir_subtitles_next_to_media', False))
        if not detect_subdir_external_subtitles:
            copy_subdir_subtitles_next_to_media = False
        desired_languages = [
            token for token in (
                normalize_language_value(lang)
                for lang in (payload.get('desired_languages') or [])
            )
            if token
        ]
        ffprobe_path = payload.get('ffprobe_path')
        scan_metadata_cache_enabled = bool(payload.get('scan_metadata_cache_enabled', True))
        scan_cache_ttl_days = payload.get('scan_cache_ttl_days', 180)
        force_refresh_metadata = bool(payload.get('force_refresh_metadata', False))
        capture_all_scan_errors = bool(payload.get('capture_all_scan_errors', False))
    else:
        paths = payload
        progress_path = None
        job_id = None
        batch_size = None
        cancel_path = None
        min_size_bytes = None
        ignored_paths = []
        excluded_paths = []
        embedded_subtitle_detection_enabled = True
        embedded_subtitle_parser_mode = "AUTO"
        detect_subdir_external_subtitles = False
        copy_subdir_subtitles_next_to_media = False
        desired_languages = []
        ffprobe_path = None
        scan_metadata_cache_enabled = True
        scan_cache_ttl_days = 180
        force_refresh_metadata = False
        capture_all_scan_errors = False

    if not isinstance(paths, list):
        paths = [str(paths)]

    if batch_size is None:
        batch_size = 2

    try:
        batch_size = int(batch_size)
    except (TypeError, ValueError):
        batch_size = 2

    if batch_size < 0:
        batch_size = 2
    if batch_size > 100:
        batch_size = 100
    try:
        scan_cache_ttl_days = int(scan_cache_ttl_days)
    except (TypeError, ValueError):
        scan_cache_ttl_days = 180
    if scan_cache_ttl_days < 0:
        scan_cache_ttl_days = 0
    if scan_cache_ttl_days > 3650:
        scan_cache_ttl_days = 3650

    try:
        results, errors, cancelled, stats = scan_paths(
            paths,
            batch_size,
            progress_path,
            job_id,
            cancel_path,
            min_size_bytes,
            ignored_paths,
            excluded_paths,
            embedded_subtitle_detection_enabled,
            embedded_subtitle_parser_mode,
            detect_subdir_external_subtitles,
            copy_subdir_subtitles_next_to_media,
            desired_languages,
            ffprobe_path,
            scan_metadata_cache_enabled,
            scan_cache_ttl_days,
            force_refresh_metadata,
            capture_all_scan_errors,
            coverage_rules=CoverageRules(**payload.get("coverage_rules", {})) if isinstance(payload, dict) else CoverageRules(),
        )

        error_total = int(stats.get("error_total", len(errors)) or 0)
        error_sample_count = len(errors)
        # Output as compact JSON
        print(json.dumps({
            'success': True,
            'count': len(results),
            'candidate_count': int(stats.get("candidate_count", 0) or 0),
            'files': results,
            'error_count': error_total,
            'errors': errors,
            'error_sample_count': error_sample_count,
            'errors_truncated': bool(stats.get("errors_truncated", error_total > error_sample_count)),
            'scan_scopes': stats.get("scan_scopes", []),
            'completed_scan_paths': stats.get("completed_scan_paths", []),
            'incomplete_scan_paths': stats.get("incomplete_scan_paths", []),
            'parse_fallback_count': int(stats.get("parse_fallback_count", 0) or 0),
            'parse_fallback_with_subtitles': int(stats.get("parse_fallback_with_subtitles", 0) or 0),
            'parse_fallback_samples': stats.get("parse_fallback_samples", []),
            'cancelled': cancelled,
            'cached_reused': stats.get("cached_reused", 0),
            'relinked_count': stats.get("relinked_count", 0),
            'rescanned': stats.get("rescanned", 0),
            'cache_source': stats.get("cache_source", "scan_cache"),
            'cache_purged_count': stats.get("cache_purged_count", 0),
            'cache_entry_count': stats.get("cache_entry_count", 0),
            'embedded_refined': stats.get("embedded_refined", 0),
            'embedded_probe_attempted': stats.get("embedded_probe_attempted", 0),
            'embedded_probe_success': stats.get("embedded_probe_success", 0),
            'embedded_probe_failed': stats.get("embedded_probe_failed", 0),
            'embedded_probe_fallback': stats.get("embedded_probe_fallback", 0),
            'embedded_probe_unavailable': stats.get("embedded_probe_unavailable", 0),
            'embedded_probe_skipped': stats.get("embedded_probe_skipped", 0),
            'enzyme_attempted': stats.get("enzyme_attempted", 0),
            'enzyme_success': stats.get("enzyme_success", 0),
            'enzyme_failed': stats.get("enzyme_failed", 0),
            'enzyme_unavailable': stats.get("enzyme_unavailable", 0),
            'enzyme_skipped': stats.get("enzyme_skipped", 0),
            'ffprobe_attempted': stats.get("ffprobe_attempted", 0),
            'ffprobe_success': stats.get("ffprobe_success", 0),
            'ffprobe_failed': stats.get("ffprobe_failed", 0),
            'ffprobe_unavailable': stats.get("ffprobe_unavailable", 0),
            'ffprobe_skipped': stats.get("ffprobe_skipped", 0),
            'subliminal_attempted': stats.get("subliminal_attempted", 0),
            'subliminal_success': stats.get("subliminal_success", 0),
            'subliminal_failed': stats.get("subliminal_failed", 0),
            'scan_video_seconds': round(float(stats.get("scan_video_seconds", 0.0)), 3),
            'enzyme_seconds': round(float(stats.get("enzyme_seconds", 0.0)), 3),
            'ffprobe_seconds': round(float(stats.get("ffprobe_seconds", 0.0)), 3),
            'subliminal_seconds': round(float(stats.get("subliminal_seconds", 0.0)), 3),
            'embedded_probe_seconds': round(float(stats.get("embedded_probe_seconds", 0.0)), 3),
            'embedded_refine_seconds': round(float(stats.get("embedded_refine_seconds", 0.0)), 3),
            'subdir_detected': stats.get("subdir_detected", 0),
            'subdir_copied': stats.get("subdir_copied", 0),
            'subdir_copy_skipped_existing': stats.get("subdir_copy_skipped_existing", 0),
            'subdir_copy_failed': stats.get("subdir_copy_failed", 0),
            'subdir_copied_paths': stats.get("subdir_copied_paths", []),
        }))
    except Exception as e:
        write_progress(progress_path, {
            "job_id": job_id,
            "stage": "error",
            "processed": 0,
            "total": 0,
            "current_path": None,
            "error": str(e)
        })
        print(json.dumps({'success': False, 'error': str(e)}))
        sys.exit(1)


if __name__ == '__main__':
    main()
