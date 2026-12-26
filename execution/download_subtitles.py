#!/usr/bin/env python3
"""Download subtitles using subliminal with structured diagnostics."""
import uuid
import json
import inspect
import logging
import os
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    from execution.extra_providers import RETIRED_PROVIDERS, register_extra_providers
    from execution.subtitle_quality import content_rejection, evaluate_candidate, subtitle_file_fingerprint
    from execution.video_evidence import refine_for_search, video_fingerprint
    from execution.subtitle_paths import normalize_download_path
    from execution.subtitle_recovery import publish_subtitle, digest
    from execution.subtitle_health import analyze_bytes
except ImportError:  # Running this file directly from the execution directory.
    from extra_providers import RETIRED_PROVIDERS, register_extra_providers
    from subtitle_quality import content_rejection, evaluate_candidate, subtitle_file_fingerprint
    from video_evidence import refine_for_search, video_fingerprint
    from subtitle_paths import normalize_download_path
    from subtitle_recovery import publish_subtitle, digest
    from subtitle_health import analyze_bytes

try:
    from execution.search_metadata import (
        apply_search_metadata_to_video,
        build_parse_failure_video,
        is_recognized_parse_failure,
    )
except ImportError:  # Running this file directly from the execution directory.
    from search_metadata import apply_search_metadata_to_video, build_parse_failure_video, is_recognized_parse_failure

try:
    from babelfish import Language
    from subliminal import download_best_subtitles, save_subtitles, scan_video
    from subliminal.core import get_default_providers, provider_manager
    from subliminal.score import compute_score, get_scores
except ImportError:
    print(json.dumps({'success': False, 'error': 'subliminal library not installed'}))
    sys.exit(1)

try:
    from execution.provider_diagnostics import (
        DiagnosticProviderPool,
        ITEM_EVENT_PREFIX,
        ProviderDiagnosticsRecorder,
        summarize_download_items,
        configure_provider_cache,
        install_redaction_filter,
        redact_text,
    )
except ImportError:  # Running this file directly from the execution directory.
    from provider_diagnostics import (
        DiagnosticProviderPool,
        ITEM_EVENT_PREFIX,
        ProviderDiagnosticsRecorder,
        summarize_download_items,
        configure_provider_cache,
        install_redaction_filter,
        redact_text,
    )

SUBLIMINAL_LOG_FORMAT = '[subliminal] %(levelname)s: %(message)s'
register_extra_providers()

SCRIPT_LOGGER_NAME = 'subtitlemanager.download_diag'
SCRIPT_LOGGER = logging.getLogger(SCRIPT_LOGGER_NAME)


def configure_logging(log_level: str) -> int:
    level_name = str(log_level or 'INFO').strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(stream=sys.stderr, level=level, format=SUBLIMINAL_LOG_FORMAT, force=True)
    SCRIPT_LOGGER.setLevel(level)
    # Keep subliminal internals at WARNING to avoid scoring/match spam in System Logs.
    logging.getLogger('subliminal').setLevel(logging.WARNING)
    logging.getLogger('subliminal.providers').setLevel(logging.WARNING)
    logging.getLogger('enzyme').setLevel(logging.WARNING)
    logging.getLogger('guessit').setLevel(logging.WARNING)
    logging.getLogger('rebulk').setLevel(logging.WARNING)
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    logging.getLogger('urllib3.connectionpool').setLevel(logging.WARNING)
    logging.getLogger('requests').setLevel(logging.WARNING)
    return level


def to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def normalize_min_score_percent(value: Any, default: int = 60) -> int:
    score_percent = to_int(value, default)
    if score_percent < 0:
        return 0
    if score_percent > 100:
        return 100
    return score_percent


normalize_fs_path = normalize_download_path


def _search_metadata_entry(config: Optional[Dict[str, Any]], path: str) -> Optional[Dict[str, Any]]:
    payload = config.get("search_metadata_by_path") if isinstance(config, dict) else None
    if not isinstance(payload, dict):
        return None
    entry = payload.get(path)
    if isinstance(entry, dict):
        return entry
    normalized = normalize_fs_path(path)
    for raw_path, candidate in payload.items():
        if normalize_fs_path(raw_path) == normalized and isinstance(candidate, dict):
            return candidate
    return None


def _search_metadata_envelope(entry: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict) or not bool(entry.get("has_override")):
        return None
    values = entry.get("overrides")
    if not isinstance(values, dict):
        effective = entry.get("effective")
        if isinstance(effective, dict):
            if str(effective.get("type") or "").strip().lower() == "movie":
                values = {
                    "type": "movie", "title": effective.get("title"), "year": effective.get("year"),
                }
            elif str(effective.get("type") or "").strip().lower() == "episode":
                values = {
                    "type": "episode", "series": effective.get("series"), "year": effective.get("year"),
                    "season": effective.get("season"), "episode": effective.get("episode"),
                }
    if not isinstance(values, dict):
        return None
    return {"version": 1, "revision": 1, "values": values, "updated_at": None}


def scan_video_for_search(path: str, config: Optional[Dict[str, Any]] = None) -> Any:
    """Scan once, then apply the server-owned correction before any matching."""
    entry = _search_metadata_entry(config, path)
    envelope = _search_metadata_envelope(entry)
    try:
        video = scan_video(path)
    except Exception as exc:
        if envelope is None or not is_recognized_parse_failure(exc):
            raise
        video = build_parse_failure_video(path, envelope, entry.get("fallback") if isinstance(entry, dict) else None)
        refine_for_search(video, [], config.get("ffprobe_path"), suppress_hash=True)
        return video
    if config:
        providers = config.get("providers")
        refine_for_search(video, get_default_providers() if providers is None else providers, config.get("ffprobe_path"))
    return apply_search_metadata_to_video(video, envelope)


def normalize_overwrite_paths(value: Any) -> Set[str]:
    if not isinstance(value, list):
        return set()
    normalized: Set[str] = set()
    for raw_path in value:
        token = normalize_fs_path(raw_path)
        if token:
            normalized.add(token)
    return normalized


def normalize_existing_provenance_map(value: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    normalized: Dict[str, Dict[str, Any]] = {}
    for raw_path, raw_meta in value.items():
        path_token = normalize_fs_path(raw_path)
        if not path_token or not isinstance(raw_meta, dict):
            continue
        score_raw: Optional[float]
        score_percent: Optional[float]
        try:
            score_raw = float(raw_meta.get("score_raw"))
        except (TypeError, ValueError):
            score_raw = None
        try:
            score_percent = float(raw_meta.get("score_percent"))
        except (TypeError, ValueError):
            score_percent = None
        normalized[path_token] = {
            **raw_meta,
            "score_raw": score_raw,
            "score_percent": score_percent,
            "provider": str(raw_meta.get("provider") or "").strip().lower() or None,
            "downloaded_at": str(raw_meta.get("downloaded_at") or "").strip() or None,
        }
    return normalized


def normalize_languages(raw_languages: Sequence[str], debug_enabled: bool) -> Set[Language]:
    language_set: Set[Language] = set()
    for raw in raw_languages:
        token = str(raw or '').strip()
        if not token:
            continue

        method = 'Language'
        try:
            language = Language(token)
        except ValueError:
            method = 'Language.fromietf'
            try:
                language = Language.fromietf(token)
            except ValueError:
                SCRIPT_LOGGER.error(f"language_invalid input={token}")
                raise ValueError(f"'{token}' is not a valid language")

        language_set.add(language)
        # Keep language normalization logs suppressed by default to reduce DEBUG noise.
        # Re-enable only when adding an explicit troubleshooting mode.

    if not language_set:
        raise ValueError('No valid language codes provided')

    return language_set


def available_provider_names() -> List[str]:
    try:
        names = provider_manager.names()
    except Exception:
        return []

    tokens: List[str] = []
    for name in names:
        token = str(name or '').strip().lower()
        if token and token not in RETIRED_PROVIDERS:
            tokens.append(token)
    return sorted(set(tokens))


def normalize_provider_strategy(value: Any) -> str:
    token = str(value or "balanced").strip().lower()
    return "fast_first" if token == "fast_first" else "balanced"


def resolve_providers(
    raw_providers: Optional[Sequence[str]],
    debug_enabled: bool,
    strict_selection: bool = False,
) -> Tuple[Optional[List[str]], List[str]]:
    available = available_provider_names()
    if raw_providers is None:
        if debug_enabled:
            SCRIPT_LOGGER.debug(
                f"provider_mode mode=all_available provider_count={len(available)}"
            )
        return None, available
    # Retired providers must never turn an explicit selection into a lookup
    # against unrelated providers, even for direct execution callers.
    provider_inputs = [name for name in raw_providers if str(name).strip().lower() not in RETIRED_PROVIDERS]
    if not provider_inputs:
        # An explicitly empty list is a deliberate empty selection.  None
        # remains the compatibility value for all installed providers.
        return [], []

    available_set = set(available)
    valid: List[str] = []
    invalid: List[str] = []
    for raw in provider_inputs:
        token = str(raw or '').strip().lower()
        if not token:
            continue
        if token in available_set:
            valid.append(token)
        else:
            invalid.append(token)

    if invalid:
        SCRIPT_LOGGER.warning(
            f"provider_invalid providers={','.join(invalid)}"
        )

    if not valid:
        if strict_selection or len(provider_inputs) != len(raw_providers):
            SCRIPT_LOGGER.warning("provider_none reason=no_valid_provider")
            return [], []
        SCRIPT_LOGGER.warning('provider_fallback mode=all_available reason=no_valid_provider')
        return None, available

    if debug_enabled:
        SCRIPT_LOGGER.debug(
            f"provider_selected providers={','.join(valid)}"
        )

    return valid, valid


def get_provider_config_keys(provider_name: str) -> Set[str]:
    token = str(provider_name or "").strip().lower()
    if not token:
        return set()
    try:
        plugin = provider_manager[token].plugin
        signature = inspect.signature(plugin.__init__)
    except Exception:
        return set()
    return {
        str(param_name or "").strip().lower()
        for param_name in signature.parameters.keys()
        if str(param_name or "").strip().lower() not in {"", "self"}
    }


def build_provider_configs(
    raw_provider_credentials: Any,
    provider_names: Sequence[str],
    debug_enabled: bool,
) -> Optional[Dict[str, Dict[str, str]]]:
    if not isinstance(raw_provider_credentials, dict):
        return None

    selected = {str(name or "").strip().lower() for name in provider_names if str(name or "").strip()}
    provider_configs: Dict[str, Dict[str, str]] = {}

    for provider_name, raw_credentials in raw_provider_credentials.items():
        provider_token = str(provider_name or "").strip().lower()
        if not provider_token or provider_token not in selected:
            continue
        if not isinstance(raw_credentials, dict):
            continue

        allowed_keys = get_provider_config_keys(provider_token)
        cleaned_credentials: Dict[str, str] = {}
        for raw_key, raw_value in raw_credentials.items():
            key_token = str(raw_key or "").strip().lower()
            if not key_token:
                continue
            value = str(raw_value or "").strip()
            if not value:
                continue
            if allowed_keys and key_token not in allowed_keys:
                continue
            cleaned_credentials[key_token] = value

        if cleaned_credentials:
            provider_configs[provider_token] = cleaned_credentials

    if debug_enabled and provider_configs:
        SCRIPT_LOGGER.debug(
            f"provider_config_applied providers={','.join(sorted(provider_configs.keys()))}"
        )

    return provider_configs or None


def empty_provider_summary(provider_names: Sequence[str]) -> Dict[str, Dict[str, int]]:
    names = [str(name or '').strip().lower() for name in provider_names if str(name or '').strip()]
    if not names:
        return {}

    summary: Dict[str, Dict[str, int]] = {}
    for name in names:
        summary[name] = {
            'attempted': 0,
            'downloaded': 0,
            'failed': 0,
            'no_result': 0,
        }
    return summary


def is_timeout_error(error_text: Any) -> bool:
    token = str(error_text or "").strip().lower()
    if not token:
        return False
    return "timed out" in token or "timeout" in token


def empty_provider_timing_summary(provider_names: Sequence[str]) -> Dict[str, Dict[str, float]]:
    summary: Dict[str, Dict[str, float]] = {}
    for provider in provider_names:
        token = str(provider or "").strip().lower()
        if not token:
            continue
        summary[token] = {
            "attempted": 0,
            "timed_out": 0,
            "total_seconds": 0.0,
            "avg_seconds": 0.0,
        }
    return summary


def track_provider_timing(
    provider_timing_summary: Dict[str, Dict[str, float]],
    provider_names: Sequence[str],
    result: Dict[str, Any],
) -> None:
    if not provider_names:
        return
    elapsed = to_float(result.get("total_seconds", 0.0), 0.0)
    timed_out = 1 if is_timeout_error(result.get("error")) else 0
    for provider in provider_names:
        token = str(provider or "").strip().lower()
        if not token:
            continue
        stats = provider_timing_summary.setdefault(
            token,
            {"attempted": 0, "timed_out": 0, "total_seconds": 0.0, "avg_seconds": 0.0},
        )
        stats["attempted"] += 1
        stats["timed_out"] += timed_out
        stats["total_seconds"] += elapsed


def subtitle_metadata(
    subtitle: Any,
    *,
    video: Any = None,
    max_score_raw: Optional[int] = None,
    include_matches: bool = True,
    precomputed_path: Optional[str] = None,
    precomputed_score_raw: Optional[float] = None,
) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        'language': str(getattr(subtitle, 'language', 'unknown')),
        'provider': str(getattr(subtitle, 'provider_name', 'unknown')),
        'id': str(getattr(subtitle, 'id', None) or getattr(subtitle, 'subtitle_id', 'unknown')),
    }

    subtitle_path = str(precomputed_path or "").strip() or None
    if not subtitle_path and video is not None and hasattr(subtitle, 'get_path'):
        try:
            subtitle_path = subtitle.get_path(video)
        except Exception:
            subtitle_path = None
    if not subtitle_path:
        subtitle_path = getattr(subtitle, 'subtitle_path', None)
    if subtitle_path:
        data['path'] = str(subtitle_path)

    score_raw_value = precomputed_score_raw
    if score_raw_value is None and video is not None:
        try:
            score_raw_value = compute_score(subtitle, video)
        except Exception:
            score_raw_value = None
    if score_raw_value is None:
        score_raw_value = getattr(subtitle, 'score', None)
    if score_raw_value is not None:
        try:
            score_raw = float(score_raw_value)
            data['score_raw'] = score_raw
            if max_score_raw and max_score_raw > 0:
                data['score_percent'] = round((score_raw * 100.0) / float(max_score_raw), 1)
        except Exception:
            pass

    hearing_impaired = getattr(subtitle, 'hearing_impaired', None)
    if hearing_impaired is not None:
        data['hearing_impaired'] = bool(hearing_impaired)

    if include_matches:
        matches = None
        if video is not None and hasattr(subtitle, 'get_matches'):
            try:
                matches = subtitle.get_matches(video)
            except Exception:
                matches = None
        if not matches:
            matches = getattr(subtitle, 'matches', None)
        if matches:
            data['matches'] = sorted(str(match) for match in matches if str(match).strip())[:24]

    return data


def extract_subtitle_bytes(subtitle: Any) -> Optional[bytes]:
    content = getattr(subtitle, "content", None)
    if isinstance(content, bytes):
        return content
    if isinstance(content, str):
        return content.encode("utf-8", errors="replace")

    text_payload = getattr(subtitle, "text", None)
    if isinstance(text_payload, str):
        return text_payload.encode("utf-8", errors="replace")

    return None


def stage_conflict_subtitle(
    *,
    stage_dir: Optional[str],
    conflict_id: str,
    subtitle: Any,
    encoding: Optional[str] = None,
) -> Optional[str]:
    if not stage_dir:
        return None
    payload = subtitle.text.lstrip("\ufeff").encode(encoding) if encoding else extract_subtitle_bytes(subtitle)
    if payload is None:
        return None
    try:
        Path(stage_dir).mkdir(parents=True, exist_ok=True)
        stage_path = Path(stage_dir) / f"{conflict_id}.sub"
        stage_path.write_bytes(payload)
        return str(stage_path)
    except Exception:
        return None


def track_provider_attempt(provider_summary: Dict[str, Dict[str, int]], provider_names: Sequence[str]) -> None:
    for provider in provider_names:
        token = str(provider or '').strip().lower()
        if not token:
            continue
        stats = provider_summary.setdefault(
            token,
            {'attempted': 0, 'downloaded': 0, 'failed': 0, 'no_result': 0},
        )
        stats['attempted'] += 1


def apply_provider_outcome(
    *,
    provider_summary: Dict[str, Dict[str, int]],
    provider_names: Sequence[str],
    status: str,
    provider_download_counts: Dict[str, int],
) -> None:
    for provider in provider_names:
        token = str(provider or '').strip().lower()
        if not token:
            continue
        stats = provider_summary.setdefault(
            token,
            {'attempted': 0, 'downloaded': 0, 'failed': 0, 'no_result': 0},
        )

        downloaded_count = to_int(provider_download_counts.get(token, 0), 0)
        if downloaded_count > 0:
            stats['downloaded'] += downloaded_count

        if status == 'error':
            stats['failed'] += 1
        elif status == 'no_result':
            stats['no_result'] += 1


def _check_marked_target(video, language, target, blocked):
    path = Path(target["path"])
    if path.parent != Path(video).parent or not path.stem.startswith(Path(video).stem + "."):
        raise OSError("Bad Sync target does not belong to this video")
    if target.get("health_digest"):
        if path.is_symlink() or not path.is_file() or digest(path) != target["health_digest"]:
            raise OSError("Health target changed during search")
        return subtitle_file_fingerprint(path, language)
    current = subtitle_file_fingerprint(path, language)
    # Older marks only had a language-scoped rejection history.
    expected = target.get("fingerprint")
    if not current or (current != expected if expected else current not in blocked):
        raise OSError("Bad Sync target changed or is unavailable. Review the mark.")
    return current


def select_subtitles(video, languages, providers, strategy, upgrade_scores=None, **options):
    """Keep global ranking by default, or accept the first valid match per language."""
    policies = options.get("language_policies") or {}
    if any(p.get("provider_priority") or p.get("provider_strategy") for p in policies.values()):
        enabled = list(providers if providers is not None else get_default_providers())
        routes = defaultdict(set)
        for language in sorted(languages, key=str):
            policy = policies.get(str(language), {})
            priority = [name for name in policy.get("provider_priority", []) if name in enabled]
            ordered = tuple(dict.fromkeys(priority + enabled))
            routes[(policy.get("provider_strategy") or strategy, ordered)].add(language)
        selected = []
        for (route_strategy, route), group in routes.items():
            selected.extend(_select_route(video, group, list(route), route_strategy, upgrade_scores, options))
        return selected
    return _select_route(video, languages, providers, strategy, upgrade_scores, options)


def _select_route(video, languages, providers, strategy, upgrade_scores, options):
    if strategy != "fast_first":
        return download_best_subtitles({video}, languages, providers=providers, **options).get(video, []) or []

    remaining = set(languages)
    selected = []
    declined = {}
    for provider in providers if providers is not None else get_default_providers():
        matches = download_best_subtitles({video}, remaining, providers=[provider], **options)
        for subtitle in matches.get(video, []) or []:
            if subtitle.language not in remaining:
                continue
            marked = (options.get("recovery_targets") or {}).get(str(subtitle.language).lower())
            if upgrade_scores and not marked:
                target = subtitle.get_path(video)
                score = upgrade_scores.get(normalize_fs_path(target), {}).get("score_raw")
                if score is not None and os.path.exists(target) and compute_score(subtitle, video) <= score:
                    # Keep the normal conflict result if no later provider improves it.
                    declined.setdefault(subtitle.language, subtitle)
                    continue
            selected.append(subtitle)
            remaining.remove(subtitle.language)
        if not remaining:
            break
    return selected + [sub for lang, sub in declined.items() if lang in remaining]


def download_subtitle(
    video_path: str,
    languages: Sequence[str],
    providers: Optional[Sequence[str]],
    provider_configs: Optional[Dict[str, Dict[str, str]]],
    encoding: Optional[str],
    debug_enabled: bool,
    min_score_percent: int,
    skip_wrong_fps: bool,
    overwrite_existing: bool,
    overwrite_paths: Optional[Set[str]],
    mode: str,
    automation_replace_if_better_score: bool,
    existing_provenance_by_target_path: Optional[Dict[str, Dict[str, Any]]],
    conflict_stage_dir: Optional[str],
    diagnostic_recorder: Optional[ProviderDiagnosticsRecorder] = None,
    search_metadata_by_path: Optional[Dict[str, Dict[str, Any]]] = None,
    provider_strategy: str = "balanced",
    backup_entries: Optional[Dict[str, Dict[str, Any]]] = None,
    ffprobe_path: Optional[str] = None,
    blocked_fingerprints: Optional[Dict[str, List[str]]] = None,
    language_policies: Optional[Dict[str, Dict[str, Any]]] = None,
    selected_candidate=None,
    preview_only=False,
    expected_video_version=None,
    recovery_targets=None,
) -> Dict[str, Any]:
    total_started = time.monotonic()
    scan_video_seconds = 0.0
    download_seconds = 0.0
    save_seconds = 0.0
    requested_languages = sorted({str(lang or '').strip().lower() for lang in languages if str(lang or '').strip()})
    normalized_mode = str(mode or "manual").strip().lower() or "manual"
    overwrite_allowlist = overwrite_paths if isinstance(overwrite_paths, set) else set()
    recovery_targets = recovery_targets or {}
    existing_provenance = existing_provenance_by_target_path if isinstance(existing_provenance_by_target_path, dict) else {}
    normalized_min_score_percent = normalize_min_score_percent(min_score_percent, 60)
    default_score_policy = {
        'min_score_percent': normalized_min_score_percent,
        'min_score_raw': None,
        'max_score_raw': None,
        'skip_wrong_fps': bool(skip_wrong_fps),
    }

    try:
        video_file = Path(video_path)
        if not video_file.exists():
            return {
                'success': False,
                'status': 'error',
                'path': video_path,
                'error': 'File not found',
                'requested_languages': requested_languages,
                'missing_languages': requested_languages,
                'scan_video_seconds': 0.0,
                'download_seconds': 0.0,
                'save_seconds': 0.0,
                'total_seconds': round(time.monotonic() - total_started, 3),
                'provider_download_counts': {},
                'score_policy': default_score_policy,
                'conflict_count': 0,
                'conflicts': [],
                'conflicted_target_paths': [],
            }

        blocked_fingerprints = dict(blocked_fingerprints or {})
        for lang, target in recovery_targets.items():
            blocked = blocked_fingerprints.get(lang) or []
            marked = _check_marked_target(video_path, lang, target, blocked)
            blocked_fingerprints[lang] = [marked, *blocked]

        scan_started = time.monotonic()
        video_version = expected_video_version or video_fingerprint(video_file)

        def recheck_video():
            if video_version != video_fingerprint(video_file):
                raise OSError("Video changed during subtitle search. Search again.")

        if expected_video_version:
            recheck_video()
        video = scan_video_for_search(
            str(video_file),
            {"search_metadata_by_path": search_metadata_by_path or {}, "providers": providers, "ffprobe_path": ffprobe_path},
        )
        scan_video_seconds = round(time.monotonic() - scan_started, 3)
        max_score_raw = to_int((get_scores(video) or {}).get('hash', 0), 0)
        min_score_raw = (max_score_raw * normalized_min_score_percent + 99) // 100 if max_score_raw > 0 else 0
        score_policy = {
            'min_score_percent': normalized_min_score_percent,
            'min_score_raw': min_score_raw,
            'max_score_raw': max_score_raw,
            'skip_wrong_fps': bool(skip_wrong_fps),
        }

        language_set = normalize_languages(languages, debug_enabled)
        requested_languages = sorted({str(lang).strip().lower() for lang in language_set if str(lang).strip()})

        download_started = time.monotonic()
        selected_subtitles = select_subtitles(
            video, language_set, providers, provider_strategy,
            upgrade_scores=existing_provenance if normalized_mode == "auto" and automation_replace_if_better_score else None,
            provider_configs=provider_configs,
            min_score=min_score_raw,
            skip_wrong_fps=bool(skip_wrong_fps),
            pool_class=DiagnosticProviderPool,
            blocked_fingerprints=blocked_fingerprints,
            recovery_targets=recovery_targets,
            language_policies=language_policies,
            selected_candidate=selected_candidate,
            diagnostic_recorder=diagnostic_recorder,
        )
        download_seconds = round(time.monotonic() - download_started, 3)

        if not selected_subtitles:
            return {
                'success': False,
                'status': 'no_result',
                'path': video_path,
                'error': 'No subtitles found',
                'requested_languages': requested_languages,
                'missing_languages': requested_languages,
                'scan_video_seconds': scan_video_seconds,
                'download_seconds': download_seconds,
                'save_seconds': 0.0,
                'total_seconds': round(time.monotonic() - total_started, 3),
                'provider_download_counts': {},
                'score_policy': score_policy,
                'conflict_count': 0,
                'conflicts': [],
                'conflicted_target_paths': [],
            }

        recheck_video()
        if preview_only:
            text = selected_subtitles[0].text
            return {"success": True, "status": "preview", "path": video_path,
                    "target_path": selected_subtitles[0].get_path(video),
                    "preview": "\n".join(text[:4096].splitlines()[:24])}

        conflicts: List[Dict[str, Any]] = []
        subtitles_to_save: List[Any] = []
        candidate_details: List[Dict[str, Any]] = []
        details_by_id: Dict[int, Dict[str, Any]] = {}
        replacements = set()
        staged_names = {}
        for subtitle in selected_subtitles:
            precomputed_path = None
            if video is not None and hasattr(subtitle, "get_path"):
                try:
                    precomputed_path = subtitle.get_path(video)
                except Exception:
                    precomputed_path = None
            precomputed_score_raw: Optional[float]
            try:
                precomputed_score_raw = float(compute_score(subtitle, video))
            except Exception:
                precomputed_score_raw = None

            detail = subtitle_metadata(
                subtitle,
                video=video,
                max_score_raw=max_score_raw,
                include_matches=True,
                precomputed_path=precomputed_path,
                precomputed_score_raw=precomputed_score_raw,
            )
            lang = str(subtitle.language).lower()
            marked = recovery_targets.get(lang)
            staged_names[id(subtitle)] = Path(detail["path"]).name
            if marked:
                target = Path(marked["path"])
                if target.suffix.lower() != Path(detail["path"]).suffix.lower():
                    raise OSError("Replacement format differs from the marked subtitle")
                check = evaluate_candidate(subtitle, video, language_set, min_score=min_score_raw,
                                           skip_wrong_fps=skip_wrong_fps, language_policies=language_policies)
                if (not check.eligible or precomputed_score_raw is None
                        or content_rejection(subtitle, video, blocked_fingerprints)):
                    raise OSError("Replacement failed final validation")
                _check_marked_target(video_path, lang, marked, blocked_fingerprints[lang])
                detail["path"] = str(target)
                if marked.get("health_digest"):
                    detail["health_replacement"] = True
                else:
                    detail["replaced_bad_sync"] = True
            candidate_details.append(detail)
            target_path = str(detail.get("path") or "").strip()
            normalized_target_path = normalize_fs_path(target_path)
            candidate_score_raw = precomputed_score_raw

            should_save = True
            reason = ""
            existing_score_raw: Optional[float] = None
            existing_score_percent: Optional[float] = None
            existing_provider: Optional[str] = None
            if target_path and os.path.exists(target_path):
                replacements.add(id(subtitle))
                existing_meta = existing_provenance.get(normalized_target_path, {})
                if isinstance(existing_meta, dict):
                    existing_score_raw = existing_meta.get("score_raw")
                    existing_score_percent = existing_meta.get("score_percent")
                    existing_provider = existing_meta.get("provider")
                if normalized_mode == "auto":
                    if not bool(automation_replace_if_better_score):
                        should_save = False
                        reason = "automation_replace_disabled"
                    else:
                        if marked:
                            should_save = True
                        elif existing_score_raw is None:
                            should_save = False
                            reason = "existing_score_unknown"
                        elif candidate_score_raw is None:
                            should_save = False
                            reason = "candidate_score_unknown"
                        elif candidate_score_raw > float(existing_score_raw):
                            should_save = True
                        else:
                            should_save = False
                            reason = "candidate_not_better"
                else:
                    manual_allow = bool(overwrite_existing) and (
                        not overwrite_allowlist or normalized_target_path in overwrite_allowlist
                    )
                    if not manual_allow:
                        should_save = False
                        reason = "manual_overwrite_required"

            if should_save:
                # Subliminal writes subtitle.text with the requested codec. Only that
                # codec should add a BOM, even when the provider declared plain UTF-8.
                if encoding and subtitle.text.startswith("\ufeff"):
                    if not subtitle.reencode(text=subtitle.text.lstrip("\ufeff"), encoding="utf-8"):
                        raise ValueError("Cannot normalize subtitle encoding")
                details_by_id[id(subtitle)] = detail
                subtitles_to_save.append(subtitle)
                continue

            conflict_id = uuid.uuid4().hex[:16]
            staged_file = stage_conflict_subtitle(
                stage_dir=conflict_stage_dir,
                conflict_id=conflict_id,
                subtitle=subtitle, encoding=encoding,
            )

            conflicts.append({
                "conflict_id": conflict_id,
                "video_version": video_version,
                "marked_fingerprint": blocked_fingerprints[lang][0] if marked else None,
                "video_path": video_path,
                "target_path": target_path or None,
                "language": str(detail.get("language") or "").strip().lower() or None,
                "provider": str(detail.get("provider") or "").strip().lower() or None,
                "subtitle_id": str(detail.get("id") or "").strip() or None,
                "candidate_score_raw": candidate_score_raw,
                "candidate_score_percent": detail.get("score_percent"),
                "existing_score_raw": existing_score_raw,
                "existing_score_percent": existing_score_percent,
                "existing_provider": existing_provider,
                "staged_file": staged_file,
                "matches": [],
                "hearing_impaired": detail.get("hearing_impaired"),
                "reason": reason or "overwrite_conflict",
                "search_metadata_revision": int(
                    ((_search_metadata_entry(
                        {"search_metadata_by_path": search_metadata_by_path or {}}, video_path
                    ) or {}).get("correction_revision", 0) or 0)
                ),
            })

        if not subtitles_to_save:
            conflict_paths = sorted({
                str(item.get("target_path") or "").strip()
                for item in conflicts
                if str(item.get("target_path") or "").strip()
            })
            return {
                'success': False,
                'status': 'conflict_skip' if conflicts else 'no_result',
                'path': video_path,
                'error': 'No subtitles saved due to overwrite policy' if conflicts else 'No subtitles saved',
                'requested_languages': requested_languages,
                'missing_languages': requested_languages,
                'scan_video_seconds': scan_video_seconds,
                'download_seconds': download_seconds,
                'save_seconds': 0.0,
                'total_seconds': round(time.monotonic() - total_started, 3),
                'provider_download_counts': {},
                'score_policy': score_policy,
                'conflict_count': len(conflicts),
                'conflicts': conflicts,
                'conflicted_target_paths': conflict_paths,
            }

        save_started = time.monotonic()
        details: List[Dict[str, Any]] = []
        # Subliminal writes in place. Keep incomplete output away from the live
        # subtitle, including when a deadline terminates the worker mid-write.
        cache = Path(os.environ.get("CACHE_DIR", "cache"))
        cache.mkdir(parents=True, exist_ok=True)
        publication_error = None
        with tempfile.TemporaryDirectory(prefix="download-", dir=cache) as stage:
            saved = save_subtitles(video, subtitles_to_save, directory=stage, encoding=encoding)
            if not isinstance(saved, list):
                saved = subtitles_to_save[:max(0, to_int(saved, 0))]
            for subtitle in saved:
                detail = dict(details_by_id[id(subtitle)])
                target = Path(detail["path"])
                lang = str(subtitle.language).lower()

                def recheck_target():
                    recheck_video()
                    if lang in recovery_targets:
                        _check_marked_target(video_path, lang, recovery_targets[lang], blocked_fingerprints[lang])

                try:
                    recheck_target()
                    if detail.get("health_replacement"):
                        staged = Path(stage) / staged_names[id(subtitle)]
                        result = analyze_bytes(staged.read_bytes(), target.suffix.lower()[1:], lang,
                                               recovery_targets[lang].get("duration"))
                        if result["status"] != "healthy":
                            raise OSError("Replacement subtitle failed health validation")
                    publish_subtitle(
                        Path(stage) / staged_names[id(subtitle)], target, video_path=video_path,
                        detail=detail, mode=normalized_mode, replace=id(subtitle) in replacements,
                        recheck=recheck_target,
                        backup={
                            "entry": (backup_entries or {}).get(normalize_fs_path(str(target))),
                            "provenance": existing_provenance.get(normalize_fs_path(str(target))),
                        },
                    )
                except OSError as exc:
                    publication_error = exc
                else:
                    details.append(detail)
        if publication_error and not details:
            raise publication_error
        save_seconds = round(time.monotonic() - save_started, 3)
        downloaded_count = len(details)

        if not details:
            conflict_paths = sorted({
                str(item.get("target_path") or "").strip()
                for item in conflicts
                if str(item.get("target_path") or "").strip()
            })
            return {
                'success': False,
                'status': 'no_result',
                'path': video_path,
                'error': 'No subtitles saved',
                'requested_languages': requested_languages,
                'missing_languages': requested_languages,
                'scan_video_seconds': scan_video_seconds,
                'download_seconds': download_seconds,
                'save_seconds': save_seconds,
                'total_seconds': round(time.monotonic() - total_started, 3),
                'provider_download_counts': {},
                'score_policy': score_policy,
                'conflict_count': len(conflicts),
                'conflicts': conflicts,
                'conflicted_target_paths': conflict_paths,
            }

        provider_download_counts: Dict[str, int] = {}
        for detail in details:
            provider_token = str(detail.get('provider', 'unknown')).strip().lower() or 'unknown'
            provider_download_counts[provider_token] = provider_download_counts.get(provider_token, 0) + 1
        if diagnostic_recorder is not None:
            for provider_token, saved_count in provider_download_counts.items():
                diagnostic_recorder.record_saved(provider_token, saved_count)

        downloaded_languages = sorted({
            str(item.get('language', '')).strip().lower()
            for item in details
            if str(item.get('language', '')).strip()
        })
        missing_languages = [lang for lang in requested_languages if lang not in downloaded_languages]
        status = 'partial' if missing_languages else 'success'

        result: Dict[str, Any] = {
            'success': True,
            'status': status,
            'path': video_path,
            'downloaded': downloaded_count,
            'requested_languages': requested_languages,
            'languages': downloaded_languages,
            'missing_languages': missing_languages,
            'details': details,
            'scan_video_seconds': scan_video_seconds,
            'download_seconds': download_seconds,
            'save_seconds': save_seconds,
            'total_seconds': round(time.monotonic() - total_started, 3),
            'provider_download_counts': provider_download_counts,
            'score_policy': score_policy,
            'conflict_count': len(conflicts),
            'conflicts': conflicts,
            'conflicted_target_paths': sorted({
                str(item.get("target_path") or "").strip()
                for item in conflicts
                if str(item.get("target_path") or "").strip()
            }),
        }

        if publication_error:
            result["error"] = redact_text(publication_error, (
                value for fields in (provider_configs or {}).values() for value in fields.values()
            ))
        if debug_enabled:
            result['candidate_details'] = candidate_details[:10]

        return result

    except Exception as exc:
        SCRIPT_LOGGER.exception(f"item_exception path={video_path} error={exc}")
        return {
            'success': False,
            'status': 'error',
            'path': video_path,
            'error': redact_text(exc, (
                value for fields in (provider_configs or {}).values() for value in fields.values()
            )),
            'requested_languages': requested_languages,
            'missing_languages': requested_languages,
            'scan_video_seconds': scan_video_seconds,
            'download_seconds': download_seconds,
            'save_seconds': save_seconds,
            'total_seconds': round(time.monotonic() - total_started, 3),
            'provider_download_counts': {},
            'score_policy': default_score_policy,
            'conflict_count': 0,
            'conflicts': [],
            'conflicted_target_paths': [],
        }


def search_only_batch(config: Dict[str, Any]) -> Dict[str, Any]:
    """Search one media item without downloading or mutating subtitle state."""
    started = time.monotonic()
    paths = list(config.get("paths") or [])
    path = str(paths[0] if paths else "").strip()
    requested_languages = list(config.get("languages") or ["en"])
    requested_tokens = sorted({str(value or "").strip().lower() for value in requested_languages if str(value or "").strip()})
    providers = config.get("providers")
    strict_selection = True
    provider_names: List[str] = []
    credential_values: List[str] = [
        str(value)
        for credentials in (config.get("provider_credentials") or {}).values()
        if isinstance(credentials, dict)
        for value in credentials.values()
        if str(value or "").strip()
    ] if isinstance(config.get("provider_credentials"), dict) else []
    recorder: Optional[ProviderDiagnosticsRecorder] = None
    result: Dict[str, Any] = {
        "success": False,
        "search_only": True,
        "diagnostics_version": 2,
        "provider": None,
        "path": path,
        "requested_languages": requested_tokens,
        "supported_languages": [],
        "unsupported_languages": requested_tokens,
        "outcome": "error",
        "candidate_count": 0,
        "candidates_by_language": {language: 0 for language in requested_tokens},
        "elapsed_seconds": 0.0,
        "cooldown_remaining_seconds": 0,
        "diagnostics": {},
        "provider_events": [],
        "error": None,
    }
    try:
        configure_logging(str(config.get("log_level") or "INFO"))
        debug_enabled = str(config.get("log_level") or "INFO").strip().upper() == "DEBUG"
        valid_providers, provider_names = resolve_providers(providers, debug_enabled, strict_selection=strict_selection)
        provider_configs = build_provider_configs(config.get("provider_credentials"), provider_names, debug_enabled)
        configure_provider_cache()
        credential_values.extend(
            str(value)
            for credentials in (provider_configs or {}).values()
            for value in (credentials or {}).values()
            if str(value or "").strip()
        )
        credential_values = list(dict.fromkeys(credential_values))
        log_filter = install_redaction_filter(credential_values, debug=debug_enabled)
        recorder = ProviderDiagnosticsRecorder(
            provider_names,
            cooldown_seconds=max(0, to_int(config.get("provider_cooldown_minutes", 0), 0)) * 60,
            secrets=credential_values,
        )
        result["provider"] = provider_names[0] if len(provider_names) == 1 else None
        for name, until in (config.get("provider_cooldowns") or {}).items():
            recorder.set_cooldown_until(name, until)
        if not path or not Path(path).exists():
            result["error"] = "File not found"
            return result
        language_set = normalize_languages(requested_languages, debug_enabled)
        result["requested_languages"] = sorted(str(language).strip().lower() for language in language_set)
        declared_supported = set()
        for provider_name in provider_names:
            try:
                declared_supported.update(
                    provider_manager[provider_name].plugin.check_languages(language_set) or set()
                )
            except Exception:
                continue
        result["supported_languages"] = sorted(str(language).strip().lower() for language in declared_supported)
        result["unsupported_languages"] = sorted(
            language for language in result["requested_languages"]
            if language not in result["supported_languages"]
        )
        video = scan_video_for_search(path, config)
        with DiagnosticProviderPool(
            providers=list(valid_providers or []),
            provider_configs=provider_configs,
            diagnostic_recorder=recorder,
        ) as pool:
            subtitles = pool.list_subtitles(video, language_set)
            max_score_raw = to_int((get_scores(video) or {}).get("hash", 0), 0)
            min_score_percent = normalize_min_score_percent(config.get("download_min_score_percent", 60), 60)
            min_score_raw = (max_score_raw * min_score_percent + 99) // 100 if max_score_raw > 0 else 0
            skip_wrong_fps = bool(config.get("download_skip_wrong_fps", True))
            result["video_evidence"] = {
                "fps": getattr(video, "frame_rate", None),
                "duration": getattr(video, "duration", None),
                "hash_providers": sorted(getattr(video, "hashes", {}) or {}),
            }
            rejection_counts = defaultdict(lambda: defaultdict(int))
            eligible = dict.fromkeys(result["requested_languages"], 0)
            choices = defaultdict(list)
            for subtitle in subtitles or []:
                provider = str(getattr(subtitle, "provider_name", "") or "").strip().lower() or "unknown"
                language = str(getattr(subtitle, "language", "")).lower()
                evaluation = evaluate_candidate(
                    subtitle, video, language_set, min_score=min_score_raw, skip_wrong_fps=skip_wrong_fps,
                    language_policies=config.get("language_policies"), compute_score=compute_score,
                )
                if evaluation.reason:
                    rejection_counts[provider][evaluation.reason] += 1
                else:
                    eligible[language] += 1
                    if config.get("include_candidates") and getattr(subtitle, "id", None) is not None:
                        release = next((str(getattr(subtitle, field)) for field in
                                        ("release", "movie_release_name", "file_name", "filename")
                                        if getattr(subtitle, field, None)), "")
                        choices[language].append({
                            "provider": provider, "language": language,
                            "identifier": str(subtitle.id), "score": evaluation.score_raw,
                            "percent": round(100 * evaluation.score_raw / max_score_raw, 1) if max_score_raw else None,
                            "matches": evaluation.matches, "preference": evaluation.preference,
                            "release": redact_text(release[:180], credential_values) if "://" not in release else "",
                            "fps": str(getattr(subtitle, "fps", None) or "")[:12],
                            "hearing_impaired": getattr(subtitle, "hearing_impaired", None) is True,
                            "machine_translated": getattr(subtitle, "machine_translated", None) is True,
                        })
            if config.get("include_candidates"):
                result["candidates"] = []
                for language in sorted(choices):
                    priority = ((config.get("language_policies") or {}).get(language) or {}).get("provider_priority", [])
                    order = list(dict.fromkeys([*priority, *provider_names]))
                    ranked = sorted(choices[language], key=lambda row: (
                        -row["score"], -row["preference"], order.index(row["provider"])
                    ))
                    result["candidates"].extend(ranked[:30])
            result["eligible_by_language"] = eligible
            result["eligible_count"] = sum(eligible.values())
            recorder.record_rejections(rejection_counts)
        candidates_by_language = {language: 0 for language in result["requested_languages"]}
        for subtitle in subtitles or []:
            language = str(getattr(subtitle, "language", "") or "").strip().lower()
            if language in candidates_by_language:
                candidates_by_language[language] += 1
        result["candidate_count"] = sum(candidates_by_language.values())
        result["candidates_by_language"] = candidates_by_language
        summary = recorder.summary()
        log_filter.log_repeats(SCRIPT_LOGGER)
        diagnostics = summary["provider_diagnostics"]
        result.update(summary)
        result["diagnostics"] = diagnostics.get(provider_names[0], {}) if provider_names else {}
        result["provider_events"] = summary["provider_events"]
        unsupported_media = any(
            int(item.get("unsupported_media", 0) or 0) > 0
            for item in diagnostics.values()
        )
        if (unsupported_media and not result["candidate_count"]) or not result["supported_languages"]:
            result["outcome"] = "unsupported"
        elif result["candidate_count"] > 0:
            result["outcome"] = "matches" if result["eligible_count"] else "rejected"
        elif any(int(item.get("skipped_cooldown", 0) or 0) > 0 for item in diagnostics.values()):
            result["outcome"] = "cooldown"
        elif any(int(item.get("search_failures", 0) or 0) or int(item.get("initialize_failures", 0) or 0) for item in diagnostics.values()):
            result["outcome"] = "error"
        else:
            result["outcome"] = "no_matches"
        result["success"] = result["outcome"] in {"matches", "rejected", "no_matches", "unsupported", "cooldown"}
        cooldown_values = [
            float(item.get("cooldown_until", 0.0) or 0.0)
            for item in diagnostics.values()
            if float(item.get("cooldown_until", 0.0) or 0.0) > time.time()
        ]
        result["cooldown_remaining_seconds"] = int(max(cooldown_values) - time.time()) if cooldown_values else 0
        error_values = [str(item.get("last_error") or "").strip() for item in diagnostics.values() if str(item.get("last_error") or "").strip()]
        if error_values:
            result["error"] = error_values[-1]
    except Exception as exc:
        summary = recorder.summary() if recorder is not None else {"provider_diagnostics": {}, "provider_events": []}
        diagnostics = summary["provider_diagnostics"]
        result["diagnostics"] = diagnostics.get(provider_names[0], {}) if provider_names else {}
        result["provider_events"] = summary["provider_events"]
        result["error"] = redact_text(exc, credential_values)
        result["outcome"] = "error"
        result["success"] = False
    finally:
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def download_batch(config: Dict[str, Any]) -> Dict[str, Any]:
    if str(config.get("action") or "").strip().lower() == "search_only" or bool(config.get("search_only")):
        return search_only_batch(config)
    video_paths = list(config.get('paths', []) or [])
    languages = list(config.get('languages', ['en']) or ['en'])
    max_items = config.get('max_items')
    delay_seconds = to_float(config.get('delay_seconds', 1.0), 1.0)
    requested_providers = config.get('providers')
    provider_credentials = config.get('provider_credentials')
    provider_strategy = normalize_provider_strategy(config.get("provider_strategy"))
    strict_provider_selection = bool(config.get("strict_provider_selection"))
    provider_skipped_cooldown_count = to_int(config.get("provider_skipped_cooldown_count", 0), 0)
    encoding = config.get('encoding', 'utf-8-sig')
    download_min_score_percent = normalize_min_score_percent(config.get('download_min_score_percent', 60), 60)
    download_skip_wrong_fps = bool(config.get('download_skip_wrong_fps', True))
    overwrite_existing = bool(config.get('overwrite_existing', False))
    overwrite_paths = normalize_overwrite_paths(config.get('overwrite_paths'))
    automation_replace_if_better_score = bool(config.get('automation_replace_if_better_score', True))
    existing_provenance_by_target_path = normalize_existing_provenance_map(
        config.get('existing_provenance_by_target_path')
    )
    conflict_stage_dir = str(config.get('conflict_stage_dir') or "").strip() or None
    batch_id = str(config.get('batch_id') or '') or f"batch-{int(time.time())}"
    mode = str(config.get('mode') or 'manual').strip().lower()
    log_level = str(config.get('log_level') or 'INFO').strip().upper()
    debug_enabled = log_level == 'DEBUG'

    configure_logging(log_level)

    valid_providers, provider_names = resolve_providers(
        requested_providers,
        debug_enabled,
        strict_selection=strict_provider_selection,
    )
    provider_configs = build_provider_configs(provider_credentials, provider_names, debug_enabled)
    configure_provider_cache()
    credential_values = [
        str(value)
        for credentials in (provider_configs or {}).values()
        for value in (credentials or {}).values()
        if str(value or "").strip()
    ]
    log_filter = install_redaction_filter(credential_values, debug=debug_enabled)
    diagnostic_recorder = ProviderDiagnosticsRecorder(
        provider_names,
        cooldown_seconds=max(0, to_int(config.get("provider_cooldown_minutes", 0), 0)) * 60,
        secrets=credential_values,
    )
    for name, until in (config.get("provider_cooldowns") or {}).items():
        diagnostic_recorder.set_cooldown_until(name, until)

    paths_to_process = video_paths[:max_items] if max_items else video_paths
    total_items = len(paths_to_process)

    SCRIPT_LOGGER.debug(
        f"batch_summary event=start batch_id={batch_id} mode={mode} "
        f"path_count={total_items} requested_languages={','.join(str(lang) for lang in languages)} "
        f"providers={','.join(provider_names) or 'all'} strategy={provider_strategy}"
    )

    batch_started = time.monotonic()
    results: List[Dict[str, Any]] = []

    no_providers = not provider_names
    resume_from = int(config.get("resume_from") or 0)
    for idx, video_path in enumerate(paths_to_process[resume_from:], start=resume_from + 1):
        if not no_providers and idx > 1 and delay_seconds > 0:
            time.sleep(delay_seconds)

        SCRIPT_LOGGER.debug(
            f"item_summary event=start batch_id={batch_id} item_index={idx} total_items={total_items} "
            f"path={video_path} requested_languages={','.join(str(lang) for lang in languages)}"
        )

        diagnostic_recorder.start_item()
        if config.get("stream_items"):
            print(ITEM_EVENT_PREFIX + json.dumps([idx - 1, None]), flush=True)
        if no_providers:
            requested_tokens = sorted({
                str(lang or "").strip().lower()
                for lang in languages
                if str(lang or "").strip()
            })
            result = {
                "success": False,
                "status": "no_result",
                "path": video_path,
                "error": ("No eligible providers available (cooldown active)" if provider_skipped_cooldown_count
                          else "No active providers available. Check Settings."),
                "requested_languages": requested_tokens,
                "missing_languages": requested_tokens,
                "scan_video_seconds": 0.0,
                "download_seconds": 0.0,
                "save_seconds": 0.0,
                "total_seconds": 0.0,
                "provider_download_counts": {},
                "score_policy": {
                    "min_score_percent": download_min_score_percent,
                    "min_score_raw": None,
                    "max_score_raw": None,
                    "skip_wrong_fps": download_skip_wrong_fps,
                },
                "conflict_count": 0,
                "conflicts": [],
                "conflicted_target_paths": [],
            }
        else:
            result = download_subtitle(
                video_path=video_path,
                languages=languages,
                providers=valid_providers,
                provider_strategy=provider_strategy,
                backup_entries=config.get("backup_entries"),
                recovery_targets=(config.get("recovery_targets") or {}).get(video_path),
                ffprobe_path=config.get('ffprobe_path'),
                language_policies=config.get("language_policies"),
                selected_candidate=config.get("selected_candidate"),
                preview_only=bool(config.get("preview_only")),
                expected_video_version=config.get("expected_video_version"),
                blocked_fingerprints=(config.get("blocked_fingerprints_by_path") or {}).get(video_path),
                provider_configs=provider_configs,
                encoding=encoding,
                debug_enabled=debug_enabled,
                min_score_percent=download_min_score_percent,
                skip_wrong_fps=download_skip_wrong_fps,
                overwrite_existing=overwrite_existing,
                overwrite_paths=overwrite_paths,
                mode=mode,
                automation_replace_if_better_score=automation_replace_if_better_score,
                existing_provenance_by_target_path=existing_provenance_by_target_path,
                conflict_stage_dir=conflict_stage_dir,
                diagnostic_recorder=diagnostic_recorder,
                search_metadata_by_path=config.get("search_metadata_by_path") if isinstance(config.get("search_metadata_by_path"), dict) else None,
            )
        if (not no_providers and not provider_skipped_cooldown_count
                and (result.get("error") == "No subtitles found" or result.get("status") == "partial")
                and not result.get("conflicts")):
            result["exhausted_languages"] = diagnostic_recorder.exhausted_languages(
                result.get("missing_languages") or [])
        results.append(result)
        if config.get("stream_items"):
            print(ITEM_EVENT_PREFIX + json.dumps([idx - 1, result], separators=(",", ":")), flush=True)

        status = str(result.get('status', 'error'))

        SCRIPT_LOGGER.debug(
            f"item_summary event=end batch_id={batch_id} item_index={idx} total_items={total_items} "
            f"status={status} downloaded={to_int(result.get('downloaded', 0), 0)} "
            f"requested_languages={','.join(str(lang) for lang in (result.get('requested_languages') or [])) or 'none'} "
            f"downloaded_languages={','.join(str(lang) for lang in (result.get('languages') or [])) or 'none'} "
            f"missing_languages={','.join(str(lang) for lang in (result.get('missing_languages') or [])) or 'none'} "
            f"scan_video_seconds={to_float(result.get('scan_video_seconds', 0.0), 0.0):.3f} "
            f"download_seconds={to_float(result.get('download_seconds', 0.0), 0.0):.3f} "
            f"save_seconds={to_float(result.get('save_seconds', 0.0), 0.0):.3f} "
            f"total_seconds={to_float(result.get('total_seconds', 0.0), 0.0):.3f} "
            f"path={video_path}"
        )

    counts = summarize_download_items(results)
    elapsed_seconds = round(time.monotonic() - batch_started, 3)

    log_filter.log_repeats(SCRIPT_LOGGER)
    SCRIPT_LOGGER.debug(
        f"batch_summary event=end batch_id={batch_id} mode={mode} "
        f"processed={counts['processed']} successful={counts['successful']} "
        f"partial={counts['partial']} failed={counts['failed']} skipped_embedded=0 "
        f"elapsed_seconds={elapsed_seconds:.3f} providers={','.join(provider_names) or 'all'} "
        f"requested_languages={','.join(str(lang) for lang in languages)}"
    )

    diagnostics = diagnostic_recorder.summary()
    provider_summary = diagnostics["provider_summary"]
    provider_timing_summary = diagnostics["provider_timing_summary"]
    timed_out_count = sum(
        to_int(counters.get("timed_out", 0), 0)
        for counters in provider_timing_summary.values()
        if isinstance(counters, dict)
    )

    return {
        'success': True,
        'batch_id': batch_id,
        'mode': mode,
        **counts,
        'provider_summary': provider_summary,
        'provider_timing_summary': provider_timing_summary,
        'provider_diagnostics': diagnostics["provider_diagnostics"],
        'provider_events': diagnostics["provider_events"],
        'diagnostics_version': diagnostics["diagnostics_version"],
        'timed_out_count': int(timed_out_count),
        'provider_skipped_cooldown_count': provider_skipped_cooldown_count,
        'strategy_used': provider_strategy,
        'elapsed_seconds': elapsed_seconds,
        'skipped_embedded': 0,
        'requires_overwrite_confirmation': False,
        'timestamp': datetime.now().isoformat(),
    }


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({'success': False, 'error': 'No configuration provided'}))
        sys.exit(1)

    try:
        config = json.load(sys.stdin) if sys.argv[1] == '-' else json.loads(sys.argv[1])
    except json.JSONDecodeError as exc:
        print(json.dumps({'success': False, 'error': f'Invalid JSON: {exc}'}))
        sys.exit(1)

    if not config.get('paths'):
        print(json.dumps({'success': False, 'error': 'No video paths provided'}))
        sys.exit(1)

    result = download_batch(config)
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    main()
