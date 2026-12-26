"""
SubtitleManager FastAPI Backend
Provides API endpoints for media scanning and subtitle downloading.
"""
import json
import asyncio
import copy
import inspect
import subprocess
import sys
import os
import re
import shutil
import stat
import threading
import time
import uuid
import posixpath
import mimetypes
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Callable, List, Dict, Any, Optional, Sequence, Set, Tuple, Iterator, Mapping, Literal, Union
from datetime import datetime, timedelta, timezone

try:
    from subliminal.core import search_external_subtitles
    from subliminal.subtitle import SUBTITLE_EXTENSIONS
    from subliminal.core import provider_manager
except ImportError:
    search_external_subtitles = None
    SUBTITLE_EXTENSIONS = (".srt", ".ass", ".ssa", ".sub", ".vtt", ".mpl", ".txt", ".smi")
    provider_manager = None

from zipfile import BadZipFile

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request, Query
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, StreamingResponse, Response, JSONResponse
from pydantic import BaseModel, Field, ConfigDict, StrictInt, StrictStr, field_validator
from apscheduler.schedulers.background import BackgroundScheduler

from backend.settings import (
    SettingsManager,
    AppSettings,
    CopyPathMapping,
    ScanPathEntry,
    SettingsUpdate,
    collect_path_warnings,
    extract_paths,
    is_unc_path,
    is_windows_drive_path,
    normalize_embedded_parser_mode,
    normalize_input_path,
    normalize_media_root,
    normalize_scan_path_entries,
    normalize_settings_update,
    path_is_under_media_root,
    sanitize_copy_path_mappings,
    sanitize_scan_path_entries,
    validate_path_for_mode,
    validate_paths_for_mode,
)
from execution.extra_providers import RETIRED_PROVIDERS, register_extra_providers
from execution.video_evidence import video_fingerprint
from execution.subtitle_quality import subtitle_file_fingerprint
from execution.subtitle_paths import normalize_fs_path
from backend.health import HealthStore
from backend.sync import SyncStore
from execution import subtitle_sync
from execution import health_checks, subtitle_health, subtitle_edits, subtitle_timing
from execution import subtitle_recovery, subtitle_backups, provider_statistics
from backend import scan_health
from backend.logger import logger
from backend.version import get_version_info
from backend.library import LibraryManager
from backend.ignored import IgnoredManager
from backend.storage import (
    StorageUnavailableError,
    atomic_write_json,
    read_json_file,
)
from execution.subtitle_language import (
    build_renamed_subtitle_path,
    get_supported_languages,
    is_unresolved_language,
    normalize_language_code_for_template,
    resolve_language_input,
    sanitize_language_label,
)
from backend.automation import (
    AutomationRetryCoordinator,
    AutomationRetryStore,
    AutomationScheduler,
    AutomationRuntime,
    build_automation_schedule_signature as build_policy_schedule_signature,
    build_settings_automation_signatures as build_policy_settings_automation_signatures,
    canonical_schedule_entry as canonical_policy_schedule_entry,
    clear_retry_retirement as clear_policy_retry_retirement,
    get_backoff_delay_hours as get_policy_backoff_delay_hours,
    get_item_known_age_days as get_policy_item_known_age_days,
    get_next_release_age_transition_at as get_policy_next_release_age_transition_at,
    get_next_retry_retirement_at as get_policy_next_retry_retirement_at,
    iso_to_unix_timestamp as policy_iso_to_unix_timestamp,
    maybe_retire_retry_language as maybe_policy_retire_retry_language,
    normalize_retry_language_entry as normalize_policy_retry_language_entry,
    normalize_schedule_text as normalize_policy_schedule_text,
    parse_schedule_string as parse_policy_schedule_string,
    select_download_batch as select_policy_download_batch,
    should_retire_retry_language as should_policy_retire_retry_language,
    evaluate_retry_eligibility as evaluate_policy_retry_eligibility,
)
from backend.process_runner import ProcessRunner
from backend.runtime import RuntimeProxy
from backend.dashboard import DashboardSummaryCache
from execution.provider_diagnostics import (
    DIAGNOSTICS_VERSION,
    diagnostics_from_events,
    parse_diagnostic_event,
    redact_text,
    run_download_with_progress,
)
from execution.log_archive import stream_log_zip
from execution.log_redaction import LogRedactor, shown_log_lines, sign_log_entries
from execution.media_index import MediaIndex
from execution.dashboard_summary import aggregate_automation_queue, aggregate_library_coverage
from execution.subtitle_coverage import (
    CoverageRules, coverage_status, embedded_coverage, evaluate_coverage, external_coverage,
    bad_sync_targets, has_language, language_key, present_languages,
)
from execution.subtitle_worklist import (
    WORKLIST_MEDIA_TYPES,
    WORKLIST_STATUSES,
    query_worklist_rows,
    validate_worklist_selection,
    worklist_target_id,
)
from execution.search_metadata import (
    SearchMetadataValidationError,
    build_search_metadata,
    canonicalize_override_values,
    normalize_search_override_envelope,
    project_effective_media,
)
from execution.inventory_repair import (
    build_media_index,
    build_subtitle_index,
    candidate_matches,
    candidate_is_high_confidence,
    classify_status,
    deterministic_candidate_id,
    file_fingerprint,
    is_within,
    merge_missing_fields,
    merge_provenance,
    merge_retry_items,
    normalize_path as normalize_repair_path,
    safe_realpath,
    scan_evidence_is_complete,
)
from backend.subtitle_files import (
    SubtitleFileOperations,
    build_bad_sync_map_from_subtitles as build_subtitle_bad_sync_map,
    build_webvtt_payload as build_subtitle_webvtt_payload,
    convert_srt_to_webvtt as convert_subtitle_srt_to_webvtt,
    find_subtitle_for_media as find_subtitle_in_media,
    iter_file_chunk_range as iter_subtitle_file_chunk_range,
    is_external_subtitle_source as is_external_subtitle_file_source,
    merge_bad_sync_flags_into_media_entry as merge_subtitle_bad_sync_flags,
    parse_single_byte_range as parse_subtitle_byte_range,
    read_text_with_fallback_encodings as read_subtitle_text_with_fallback,
    sanitize_rename_flags as sanitize_subtitle_rename_flags,
    validate_subtitle_extension as validate_subtitle_extension_file,
    validate_subtitle_for_video as validate_subtitle_for_video_file,
)

DEFAULT_SERVER_HOST = "localhost"
DEFAULT_SERVER_PORT = 8000


def get_server_host() -> str:
    """Return the listener host, preserving localhost for native development."""
    host = os.environ.get("HOST", DEFAULT_SERVER_HOST).strip()
    if not host or any(character.isspace() for character in host):
        raise ValueError("HOST must be a non-empty hostname or IP address")
    return host


def get_server_port() -> int:
    """Return a validated TCP port for the Uvicorn listener."""
    raw_port = os.environ.get("PORT", str(DEFAULT_SERVER_PORT)).strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError("PORT must be an integer from 1 to 65535") from exc
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be an integer from 1 to 65535")
    return port


app = FastAPI(title="SubtitleManager API")


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI includes the rejected input, sometimes the entire settings body.
    if request.scope.get("endpoint") is update_settings:
        return JSONResponse(status_code=422, content={"detail": "Invalid settings. Check the submitted fields."})
    return await request_validation_exception_handler(request, exc)


@app.exception_handler(StorageUnavailableError)
async def handle_storage_unavailable(request: Request, exc: StorageUnavailableError) -> JSONResponse:
    """Keep storage failures actionable without leaking paths or persisted data."""
    if exc.is_write_failure:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Persistent storage could not be saved; the last durable state was preserved. Retry the operation."
            },
        )
    return JSONResponse(
        status_code=503,
        content={
            "detail": (
                f"{exc.store_name.capitalize()} data is unavailable: {exc.reason}. "
                "Repair the persisted JSON file and restart SubtitleManager."
            )
        },
    )


dashboard_summary_cache = DashboardSummaryCache()

def _dashboard_source_changed(domain: str, revision: int) -> None:
    dashboard_summary_cache.mark_dirty(domain, revision)


settings_manager = RuntimeProxy(
    lambda: SettingsManager(on_change=lambda revision: _dashboard_source_changed("settings", revision))
)
library_manager = RuntimeProxy(
    lambda: LibraryManager(on_change=lambda revision: _dashboard_source_changed("library", revision))
)
ignored_manager = RuntimeProxy(
    lambda: IgnoredManager(on_change=lambda revision: _dashboard_source_changed("ignored", revision))
)
scheduler = RuntimeProxy(BackgroundScheduler)
automation_runtime = AutomationRuntime()
automation_scheduler = AutomationScheduler(scheduler)
sync_store = SyncStore(Path(os.environ.get("CONFIG_DIR", "config")) / "subtitle_sync.json")
health_store = HealthStore(Path(os.environ.get("CONFIG_DIR", "config")) / "subtitle_health.json")
log_app = logger.for_domain("app")
log_api = logger.for_domain("api")
log_scan = logger.for_domain("scan")
log_download = logger.for_domain("download")
log_subliminal = logger.for_domain("subliminal")
log_scheduler = logger.for_domain("scheduler")
log_storage = logger.for_domain("storage")

# Track split automation task status.
automation_scan_status = automation_runtime.scan_status
automation_download_status = automation_runtime.download_status
automation_runtime_state = automation_runtime.automation_state
automation_runtime_lock = automation_runtime.automation_lock
manual_download_runtime_state = automation_runtime.manual_download_state
manual_download_runtime_lock = automation_runtime.manual_download_lock

# Track scan job status/progress
scan_status = {
    'running': False,
    'job_id': None,
    'stage': None,
    'processed': 0,
    'total': 0,
    'found_count': 0,
    'error_count': 0,
    'current_path': None,
    'error': None,
    'last_run': None,
    'cached_reused': 0,
    'rescanned': 0,
    'embedded_refined': 0,
    'embedded_probe_attempted': 0,
    'embedded_probe_success': 0,
    'embedded_probe_failed': 0,
    'embedded_probe_fallback': 0,
    'embedded_probe_unavailable': 0,
    'embedded_probe_skipped': 0,
    'scan_video_seconds': 0.0,
    'embedded_probe_seconds': 0.0,
    'embedded_refine_seconds': 0.0,
    'parse_fallback_count': 0,
    'parse_fallback_with_subtitles': 0,
    'parse_fallback_samples': [],
    'scan_error_samples': [],
    'last_summary': None
}


# Request/Response Models
class ScanRequest(BaseModel):
    paths: Optional[List[str]] = None  # If None, use settings paths
    force_refresh_metadata: bool = False


class DownloadRequest(BaseModel):
    paths: List[str]
    missing_only: bool = False
    languages: Optional[List[str]] = None  # If None, use settings languages
    max_items: Optional[int] = None
    overwrite_existing: Optional[bool] = False
    overwrite_paths: Optional[List[str]] = None


class MediaPageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["all", "movie", "episode", "video"] = "all"
    status: Literal["all", "missing", "partial", "has"] = "all"
    sort: Literal["name-asc", "name-desc", "date-new", "date-old"] = "name-asc"
    query: str = ""
    mobile: bool = False
    age_hours: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    selected_paths: List[str] = Field(default_factory=list)


class MediaPathsRequest(MediaPageRequest):
    purpose: Literal["filtered", "missing", "provider"]


class WorklistSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_ids: List[str]


class ProviderTestRequest(BaseModel):
    path: str
    provider: str
    languages: Optional[List[str]] = None


class MovieSearchMetadataValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["movie"]
    title: StrictStr
    year: Optional[StrictInt]

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return canonicalize_override_values({"type": "movie", "title": value, "year": None})["title"]

    @field_validator("year")
    @classmethod
    def validate_year(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and not 1800 <= value <= 2199:
            raise ValueError("year must be between 1800 and 2199")
        return value


class EpisodeSearchMetadataValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["episode"]
    series: StrictStr
    year: Optional[StrictInt]
    season: StrictInt
    episode: StrictInt

    @field_validator("series")
    @classmethod
    def validate_series(cls, value: str) -> str:
        return canonicalize_override_values({"type": "episode", "series": value, "year": None, "season": 0, "episode": 1})["series"]

    @field_validator("year")
    @classmethod
    def validate_year(cls, value: Optional[int]) -> Optional[int]:
        if value is not None and not 1800 <= value <= 2199:
            raise ValueError("year must be between 1800 and 2199")
        return value

    @field_validator("season")
    @classmethod
    def validate_season(cls, value: int) -> int:
        if not 0 <= value <= 999:
            raise ValueError("season must be between 0 and 999")
        return value

    @field_validator("episode")
    @classmethod
    def validate_episode(cls, value: int) -> int:
        if not 1 <= value <= 9999:
            raise ValueError("episode must be between 1 and 9999")
        return value


SearchMetadataValues = Annotated[
    Union[MovieSearchMetadataValues, EpisodeSearchMetadataValues],
    Field(discriminator="type"),
]


class SearchMetadataMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: StrictStr
    expected_revision: StrictStr
    overrides: SearchMetadataValues

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 4096:
            raise ValueError("path must be a non-empty string of at most 4096 characters")
        return value

    @field_validator("expected_revision")
    @classmethod
    def validate_revision(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("expected_revision must be a 64-character SHA-256 token")
        return value


class SearchMetadataResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: StrictStr
    expected_revision: StrictStr

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 4096:
            raise ValueError("path must be a non-empty string of at most 4096 characters")
        return value

    @field_validator("expected_revision")
    @classmethod
    def validate_revision(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("expected_revision must be a 64-character SHA-256 token")
        return value


class RestoreBackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


class ConflictPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(pattern=r"^[a-f0-9]{16}$")
    conflict_id: str = Field(pattern=r"^[a-f0-9]{16}$")


class ResolveDownloadConflictsRequest(BaseModel):
    session_id: str
    accepted_conflict_ids: Optional[List[str]] = None


class DeleteSubtitleRequest(BaseModel):
    video_path: str
    language: str
    subtitle_path: str


class CopySubdirSubtitleRequest(BaseModel):
    video_path: str
    subtitle_path: str
    language: Optional[str] = None


class RenameNormalizedSubtitleRequest(BaseModel):
    video_path: str
    subtitle_path: str
    normalized_lang: str
    normalized_language_name: Optional[str] = None
    normalized_flags: Optional[List[str]] = None


class RenameLanguageSubtitleRequest(BaseModel):
    video_path: str
    subtitle_path: str
    language_input: str


class SubtitlePreviewRequest(BaseModel):
    subtitle_path: str
    max_lines: int = Field(default=200, ge=1, le=500)


class SubtitleSyncIntentRequest(BaseModel):
    video_path: str
    subtitle_path: str


class ClearRejectionsRequest(BaseModel):
    video_path: str
    language: str


class SubtitleBadSyncRequest(BaseModel):
    video_path: str
    subtitle_path: str
    bad_sync: bool


class InventoryRepairPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_ids: Optional[List[str]] = None


class InventoryRepairSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_id: str
    candidate_id: str


class InventoryRepairApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_id: str
    selections: List[InventoryRepairSelection] = Field(min_length=1, max_length=200)


class IgnoreRequest(BaseModel):
    path: str


class IgnoredTextUpdate(BaseModel):
    text: str


SUBTITLE_PREVIEW_ENCODINGS = ("utf-8-sig", "utf-8", "cp1250", "latin-1")
DOC_FILES = {
    "changelog": Path(__file__).resolve().parent.parent / "CHANGELOG.md",
    "about": Path(__file__).resolve().parent.parent / "docs" / "ABOUT.md",
}
PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXTERNAL_DIR = PROJECT_ROOT / "external"
ACTIVITY_ITEM_LOG_CAP = 20
AUTOMATION_STATE_VERSION = 1
AUTOMATION_STATE_PATH = Path(os.environ.get("CONFIG_DIR", "config")) / "automation_state.json"
AUTOMATION_RETRY_STATE_VERSION = 4
AUTOMATION_RETRY_STATE_PATH = Path(os.environ.get("CONFIG_DIR", "config")) / "automation_retry_state.json"
AUTO_DOWNLOAD_BACKOFF_LADDER_HOURS = [0, 6, 24, 72, 168, 336, 720]
PROVIDER_CREDENTIAL_FIELDS = {
    "username",
    "password",
    "apikey",
    "api_key",
    "token",
    "email",
    "user_agent",
}
PROVIDER_STATUS_RATE_LIMIT_SECONDS = 60
PROVIDER_RUNTIME_STATE_VERSION = 2
PROVIDER_RUNTIME_STATE_PATH = Path(os.environ.get("CONFIG_DIR", "config")) / "provider_runtime_stats.json"
MANUAL_CONFLICT_STATE_VERSION = 1
MANUAL_CONFLICT_CACHE_PATH = Path(os.environ.get("CACHE_DIR", "cache")) / "manual_conflicts"
MANUAL_CONFLICT_TTL_SECONDS = 1800
DOWNLOADED_SUBTITLE_INVENTORY_DEFAULT_LIMIT = 50
DOWNLOADED_SUBTITLE_INVENTORY_MAX_LIMIT = 200
DOWNLOADED_SUBTITLE_INVENTORY_SORTS = {
    "downloaded_new",
    "downloaded_old",
    "score_desc",
    "score_asc",
    "media_name_asc",
    "media_name_desc",
}
DOWNLOADED_SUBTITLE_INVENTORY_MEDIA_TYPES = {"all", "movie", "episode", "video"}

provider_runtime_lock = threading.Lock()
provider_runtime_state: Dict[str, Any] = {
    "version": PROVIDER_RUNTIME_STATE_VERSION,
    "window_started_at": datetime.now().isoformat(),
    "strategy_used": "balanced",
    "legacy": None,
    "providers": {},
}
provider_runtime_durable_snapshot: Dict[str, Any] = copy.deepcopy(provider_runtime_state)
automation_state_storage_error: Optional[StorageUnavailableError] = None
automation_state_durable_snapshot: Dict[str, Any] = {
    "version": AUTOMATION_STATE_VERSION,
    "download_cursor": 0,
    "priority_paths": [],
    "updated_at": None,
}
automation_retry_storage_error: Optional[StorageUnavailableError] = None
provider_runtime_storage_error: Optional[StorageUnavailableError] = None
storage_diagnostics_initialized = False
automation_retry_durable_snapshot: Dict[str, Any] = {
    "version": AUTOMATION_RETRY_STATE_VERSION,
    "items": {},
    "retained_inventory": {},
    "pending_library_repairs": {},
    "updated_at": None,
}
automation_retry_lock = threading.Lock()
automation_retry_revision = 0
automation_retry_state: Dict[str, Any] = {
    "version": AUTOMATION_RETRY_STATE_VERSION,
    "items": {},
    "retained_inventory": {},
    "pending_library_repairs": {},
    "updated_at": None,
}
automation_retry_coordinator = AutomationRetryCoordinator(automation_retry_state, automation_retry_lock)
inventory_mutation_lock = threading.RLock()
# One short-lived, process-local reservation covers every operation that can
# mutate library/retry/provider state or invoke a worker.  The lock is held
# only while claiming/releasing the reservation; worker calls keep the claim
# without holding this lock.
runtime_admission_state: Dict[str, Any] = {"owner": None, "reason": None}
inventory_preview_lock = threading.RLock()
inventory_previews: Dict[str, Dict[str, Any]] = {}
INVENTORY_PREVIEW_TTL_SECONDS = 600
INVENTORY_PREVIEW_MAX = 8


# Helper Functions
def _storage_error_entry(store: str, error: Optional[StorageUnavailableError]) -> Optional[Dict[str, str]]:
    if error is None or error.is_write_failure:
        return None
    return {"store": store, "error": error.reason}


subtitle_recovery_failed = False


def collect_storage_diagnostics() -> List[Dict[str, str]]:
    """Return safe, additive diagnostics without exposing credentials or paths."""
    global storage_diagnostics_initialized
    if not storage_diagnostics_initialized:
        # Probe each authoritative file once. Subsequent status and guard calls
        # report the latched result until the documented repair-and-restart path.
        try:
            settings_manager.load()
        except Exception:
            pass
        for loader in (load_automation_state, load_provider_runtime_state_from_disk, load_automation_retry_state):
            try:
                loader()
            except Exception:
                pass
        storage_diagnostics_initialized = True
    entries: List[Dict[str, str]] = []
    for manager in (settings_manager, library_manager, ignored_manager):
        status = manager.storage_status()
        if not status.get("available"):
            entries.append({"store": str(status.get("store") or "storage"), "error": str(status.get("error") or "unavailable")})
    if subtitle_recovery_failed:
        entries.append({"store": "pending_subtitles", "error": "Check pending subtitle operations and restart"})
    for store, error in (
        ("automation", automation_state_storage_error),
        ("automation_retry", automation_retry_storage_error),
        ("provider_runtime", provider_runtime_storage_error),
    ):
        entry = _storage_error_entry(store, error)
        if entry:
            entries.append(entry)
    return entries


def collect_storage_write_diagnostics() -> List[Dict[str, str]]:
    """Return retryable save failures while keeping the last-good state usable."""
    entries: List[Dict[str, str]] = []
    for manager in (settings_manager, library_manager, ignored_manager):
        status = manager.storage_status()
        if status.get("last_save_error"):
            entries.append({"store": str(status.get("store") or "storage"), "error": str(status["last_save_error"])})
    for store, error in (
        ("automation", automation_state_storage_error),
        ("automation_retry", automation_retry_storage_error),
        ("provider_runtime", provider_runtime_storage_error),
    ):
        if error is not None and error.is_write_failure:
            entries.append({"store": store, "error": error.reason})
    return entries


def require_storage_ready(*required: str) -> None:
    """Reject operations before they can touch media when a dependency is unavailable."""
    names = set(required or ("settings", "library", "ignored"))
    diagnostics = collect_storage_diagnostics()
    selected = [entry for entry in diagnostics if entry.get("store") in names]
    if selected:
        detail = "; ".join(f"{item['store']}: {item['error']}" for item in selected)
        raise HTTPException(
            status_code=503,
            detail=f"Persistent storage is unavailable ({detail}). Repair the JSON file and restart SubtitleManager.",
        )


def ensure_storage_ready(*required: str) -> None:
    """Worker-facing form of ``require_storage_ready``."""
    names = set(required or ("settings", "library", "ignored"))
    diagnostics = collect_storage_diagnostics()
    selected = [entry for entry in diagnostics if entry.get("store") in names]
    if selected:
        detail = "; ".join(f"{item['store']}: {item['error']}" for item in selected)
        raise StorageUnavailableError("persistent storage", detail)


def get_scan_progress_path() -> Path:
    cache_dir = os.environ.get("CACHE_DIR", "cache")
    path = Path(cache_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path / "scan_progress.json"

def get_scan_cancel_path() -> Path:
    cache_dir = os.environ.get("CACHE_DIR", "cache")
    path = Path(cache_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path / "scan_cancel.flag"


def clear_scan_cancel_flag() -> None:
    try:
        get_scan_cancel_path().unlink(missing_ok=True)
    except Exception:
        pass


def read_scan_progress(progress_path: Path) -> Dict[str, Any]:
    if not progress_path.exists():
        return {}
    try:
        return json.loads(progress_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_scan_progress(progress_path: Path, data: Dict[str, Any]) -> None:
    try:
        tmp_path = progress_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(data), encoding="utf-8")
        tmp_path.replace(progress_path)
    except Exception:
        pass


def normalize_path_list(values: Any) -> List[str]:
    if not isinstance(values, list):
        return []
    normalized: List[str] = []
    seen: Set[str] = set()
    for value in values:
        token = normalize_fs_path(str(value or "").strip())
        if not token or token in seen:
            continue
        seen.add(token)
        normalized.append(token)
    return normalized


def normalize_conflict_score_value(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def ensure_manual_conflict_cache_dir() -> Path:
    MANUAL_CONFLICT_CACHE_PATH.mkdir(parents=True, exist_ok=True)
    return MANUAL_CONFLICT_CACHE_PATH


def cleanup_expired_manual_conflict_sessions() -> int:
    root = ensure_manual_conflict_cache_dir()
    now_ts = time.time()
    removed = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        manifest_path = child / "manifest.json"
        expires_at_ts: Optional[float] = None
        if manifest_path.exists():
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                payload = {}
            expires_at_ts = to_unix_ts_from_iso(payload.get("expires_at")) if isinstance(payload, dict) else None
        if expires_at_ts is None:
            try:
                expires_at_ts = child.stat().st_mtime + MANUAL_CONFLICT_TTL_SECONDS
            except Exception:
                expires_at_ts = now_ts
        if expires_at_ts is not None and expires_at_ts > now_ts:
            continue
        try:
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
        except Exception:
            continue
    return removed


def collect_manual_conflicts_from_group_results(group_results: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    collected: List[Dict[str, Any]] = []
    for group_result in group_results:
        for result_item in (group_result.get("results") or []):
            if not isinstance(result_item, dict):
                continue
            video_path = str(result_item.get("path") or "").strip()
            for conflict in (result_item.get("conflicts") or []):
                if not isinstance(conflict, dict):
                    continue
                conflict_id = str(conflict.get("conflict_id") or "").strip()
                target_path = str(conflict.get("target_path") or "").strip()
                staged_file = str(conflict.get("staged_file") or "").strip()
                if not conflict_id or not target_path:
                    continue
                collected.append({
                    "conflict_id": conflict_id,
                    "video_path": video_path or str(conflict.get("video_path") or "").strip() or None,
                    "target_path": target_path,
                    "language": canonical_language(conflict.get("language")) or str(conflict.get("language") or "").strip().lower() or None,
                    "provider": str(conflict.get("provider") or "").strip().lower() or None,
                    "subtitle_id": str(conflict.get("subtitle_id") or "").strip() or None,
                    "candidate_score_raw": normalize_conflict_score_value(conflict.get("candidate_score_raw")),
                    "candidate_score_percent": normalize_conflict_score_value(conflict.get("candidate_score_percent")),
                    "existing_score_raw": normalize_conflict_score_value(conflict.get("existing_score_raw")),
                    "existing_score_percent": normalize_conflict_score_value(conflict.get("existing_score_percent")),
                    "existing_provider": str(conflict.get("existing_provider") or "").strip().lower() or None,
                    "matches": [
                        str(item).strip()
                        for item in (conflict.get("matches") or [])
                        if str(item).strip()
                    ],
                    "hearing_impaired": bool(conflict.get("hearing_impaired")) if conflict.get("hearing_impaired") is not None else None,
                    "reason": str(conflict.get("reason") or "overwrite_conflict").strip().lower(),
                    "search_metadata_revision": int(conflict.get("search_metadata_revision", 0) or 0),
                    "video_version": conflict.get("video_version"),
                    "marked_fingerprint": conflict.get("marked_fingerprint"),
                    "staged_file": staged_file or None,
                })
    return collected


def _conflict_file_version(path: str) -> Optional[List[int]]:
    try:
        info = os.stat(path, follow_symlinks=False)
        return [info.st_ino, info.st_size, info.st_mtime_ns]
    except OSError:
        return None


def create_manual_conflict_session(
    conflicts: Sequence[Dict[str, Any]],
    *,
    batch_id: str,
    session_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    conflict_items = [dict(item) for item in conflicts if isinstance(item, dict)]
    if not conflict_items:
        return None
    session_token = str(session_id or "").strip() or uuid.uuid4().hex[:16]
    created_at = datetime.now().isoformat()
    expires_at = to_iso_from_unix_ts(time.time() + MANUAL_CONFLICT_TTL_SECONDS)
    session_dir = ensure_manual_conflict_cache_dir() / session_token
    session_dir.mkdir(parents=True, exist_ok=True)

    normalized_conflicts: List[Dict[str, Any]] = []
    for item in conflict_items:
        conflict_id = str(item.get("conflict_id") or "").strip()
        target_path = str(item.get("target_path") or "").strip()
        staged_file = str(item.get("staged_file") or "").strip()
        if not conflict_id or not target_path:
            continue
        normalized_conflicts.append({
            "conflict_id": conflict_id,
            "video_path": str(item.get("video_path") or "").strip() or None,
            "target_path": target_path,
            "language": canonical_language(item.get("language")) or str(item.get("language") or "").strip().lower() or None,
            "provider": str(item.get("provider") or "").strip().lower() or None,
            "subtitle_id": str(item.get("subtitle_id") or "").strip() or None,
            "candidate_score_raw": normalize_conflict_score_value(item.get("candidate_score_raw")),
            "candidate_score_percent": normalize_conflict_score_value(item.get("candidate_score_percent")),
            "existing_score_raw": normalize_conflict_score_value(item.get("existing_score_raw")),
            "existing_score_percent": normalize_conflict_score_value(item.get("existing_score_percent")),
            "existing_provider": str(item.get("existing_provider") or "").strip().lower() or None,
            "matches": [
                str(match).strip()
                for match in (item.get("matches") or [])
                if str(match).strip()
            ],
            "hearing_impaired": bool(item.get("hearing_impaired")) if item.get("hearing_impaired") is not None else None,
            "reason": str(item.get("reason") or "overwrite_conflict").strip().lower(),
            "search_metadata_revision": int(item.get("search_metadata_revision", 0) or 0),
            "staged_file": staged_file or None,
            "video_version": item.get("video_version") or video_fingerprint(item["video_path"]),
            "marked_fingerprint": item.get("marked_fingerprint"),
            "current_version": _conflict_file_version(target_path),
            "candidate_version": _conflict_file_version(staged_file),
            "batch_id": str(batch_id or "").strip() or None,
            "created_at": created_at,
        })

    if not normalized_conflicts:
        shutil.rmtree(session_dir, ignore_errors=True)
        return None

    manifest = {
        "version": MANUAL_CONFLICT_STATE_VERSION,
        "session_id": session_token,
        "batch_id": str(batch_id or "").strip() or None,
        "created_at": created_at,
        "expires_at": expires_at,
        "conflicts": normalized_conflicts,
    }
    manifest_path = session_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def load_manual_conflict_session(session_id: str) -> Optional[Dict[str, Any]]:
    token = str(session_id or "").strip()
    if not re.fullmatch(r"[a-f0-9]{16}", token):
        return None
    session_dir = ensure_manual_conflict_cache_dir() / token
    manifest_path = session_dir / "manifest.json"
    if session_dir.is_symlink() or manifest_path.is_symlink():
        return None
    if not manifest_path.exists():
        return None
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    expires_at_ts = to_unix_ts_from_iso(payload.get("expires_at"))
    if expires_at_ts is None or payload.get("session_id") != token:
        return None
    if expires_at_ts < time.time():
        try:
            shutil.rmtree(session_dir, ignore_errors=True)
        except Exception:
            pass
        return None
    payload["_session_dir"] = str(session_dir)
    return payload


def delete_manual_conflict_session(session_id: str) -> None:
    token = str(session_id or "").strip()
    if not token:
        return
    session_dir = ensure_manual_conflict_cache_dir() / token
    shutil.rmtree(session_dir, ignore_errors=True)


def canonical_language(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    token = str(value).strip()
    if not token:
        return None
    resolved, _ = resolve_language_input(token)
    normalized = normalize_language_code_for_template(resolved or token)
    if normalized:
        return normalized.lower()
    lowered = token.lower()
    if is_unresolved_language(lowered):
        return None
    return lowered


def canonicalize_languages(values: Sequence[str]) -> List[str]:
    result: List[str] = []
    seen: Set[str] = set()
    for value in values:
        normalized = canonical_language(value)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def normalize_requested_languages(requested_languages: Sequence[str]) -> List[str]:
    normalized = canonicalize_languages(requested_languages)
    if normalized:
        return normalized
    return [str(lang).strip().lower() for lang in requested_languages if str(lang).strip()]


def humanize_media_label(path: Optional[str], fallback: Optional[str] = None) -> str:
    for candidate in (fallback, path):
        token = str(candidate or "").strip()
        if not token:
            continue
        if candidate is not fallback:
            token = Path(token).stem
        token = re.sub(r"[._]+", " ", token)
        token = re.sub(r"\s+", " ", token).strip()
        if token:
            return token
    return "Unknown media item"


def media_label_from_file_entry(file_data: Dict[str, Any]) -> str:
    display_name = str(file_data.get("display_name") or "").strip()
    if display_name:
        return humanize_media_label(None, display_name)
    title = str(file_data.get("title") or "").strip()
    if title:
        year = str(file_data.get("year") or "").strip()
        return humanize_media_label(None, f"{title} ({year})" if year else title)
    return humanize_media_label(file_data.get("path"), file_data.get("name"))


def summarize_path_scope(paths: Sequence[str]) -> str:
    entries = [str(path).strip() for path in paths if str(path).strip()]
    if not entries:
        return "selected paths"
    first_label = humanize_media_label(entries[0])
    remaining = len(entries) - 1
    if remaining > 0:
        return f"{first_label} (+{remaining} more)"
    return first_label


def format_language_tokens(values: Sequence[str]) -> str:
    tokens = [str(value).strip().upper() for value in values if str(value).strip()]
    return ", ".join(tokens) if tokens else "none"


def log_activity_media_lines(
    logger_proxy: Any,
    *,
    prefix: str,
    labels: Sequence[str],
    cap: int = ACTIVITY_ITEM_LOG_CAP,
) -> None:
    clean_labels = [str(label).strip() for label in labels if str(label).strip()]
    if not clean_labels:
        return
    for label in clean_labels[:cap]:
        logger_proxy.activity(f"{prefix} {label}.")
    if len(clean_labels) > cap:
        logger_proxy.activity(f"{prefix} ...and {len(clean_labels) - cap} more.")


def extract_next_run_times(job_id_prefix: str, limit: int = 8) -> List[str]:
    next_runs: List[str] = []
    for job in scheduler.get_jobs():
        if not str(job.id).startswith(job_id_prefix):
            continue
        if job.next_run_time is None:
            continue
        try:
            next_runs.append(job.next_run_time.isoformat())
        except Exception:
            continue
    next_runs.sort()
    return next_runs[: max(1, int(limit or 1))]


def next_scheduled_run_text(job_id_prefix: str) -> str:
    next_runs = extract_next_run_times(job_id_prefix, limit=1)
    if not next_runs:
        return "none"
    raw = str(next_runs[0]).strip()
    try:
        dt = datetime.fromisoformat(raw)
        time_mode = str(getattr(settings_manager.get(), "time_display_format", "locale") or "locale").strip().lower()
        if time_mode == "12h":
            return dt.strftime("%Y-%m-%d %I:%M %p")
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return raw


def default_automation_state() -> Dict[str, Any]:
    return {
        "version": AUTOMATION_STATE_VERSION,
        "download_cursor": 0,
        "priority_paths": [],
        "updated_at": None,
    }


def load_automation_state() -> Dict[str, Any]:
    global automation_state_storage_error, automation_state_durable_snapshot
    state = default_automation_state()
    if automation_state_storage_error is not None:
        if automation_state_storage_error.is_write_failure:
            return copy.deepcopy(automation_state_durable_snapshot)
        return state
    AUTOMATION_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not AUTOMATION_STATE_PATH.exists():
        automation_state_storage_error = None
        automation_state_durable_snapshot = copy.deepcopy(state)
        return state
    try:
        payload = read_json_file(AUTOMATION_STATE_PATH, store_name="automation")
        if not isinstance(payload, dict):
            raise StorageUnavailableError("automation", "the persisted JSON has an invalid schema", AUTOMATION_STATE_PATH)
    except StorageUnavailableError as exc:
        automation_state_storage_error = exc
        return state
    try:
        if "priority_paths" in payload and not isinstance(payload.get("priority_paths"), list):
            raise ValueError("priority_paths must be a list")
        state["download_cursor"] = max(0, int(payload.get("download_cursor", 0) or 0))
        state["priority_paths"] = [
            str(path).strip()
            for path in (payload.get("priority_paths") or [])
            if str(path).strip()
        ]
        state["updated_at"] = payload.get("updated_at")
    except (TypeError, ValueError) as exc:
        automation_state_storage_error = StorageUnavailableError(
            "automation", "the persisted JSON has an invalid schema", AUTOMATION_STATE_PATH
        )
        automation_state_storage_error.__cause__ = exc
        return default_automation_state()
    automation_state_storage_error = None
    automation_state_durable_snapshot = copy.deepcopy(state)
    return state


def save_automation_state(state: Dict[str, Any]) -> None:
    global automation_state_storage_error, automation_state_durable_snapshot
    if automation_state_storage_error is not None and not automation_state_storage_error.is_write_failure:
        raise automation_state_storage_error
    payload = default_automation_state()
    payload["download_cursor"] = max(0, int(state.get("download_cursor", 0) or 0))
    payload["priority_paths"] = [
        str(path).strip()
        for path in (state.get("priority_paths") or [])
        if str(path).strip()
    ]
    payload["updated_at"] = datetime.now().isoformat()
    try:
        atomic_write_json(AUTOMATION_STATE_PATH, payload, store_name="automation")
        automation_state_storage_error = None
        automation_state_durable_snapshot = copy.deepcopy(payload)
    except StorageUnavailableError as exc:
        automation_state_storage_error = exc
        raise


def default_automation_retry_state() -> Dict[str, Any]:
    return {
        "version": AUTOMATION_RETRY_STATE_VERSION,
        "items": {},
        "retained_inventory": {},
        "pending_library_repairs": {},
        "updated_at": None,
    }


def normalize_retry_language_entry(value: Any) -> Dict[str, Any]:
    return normalize_policy_retry_language_entry(value)


def build_legacy_inventory_record_id(
    media_path: str,
    subtitle_path: str,
    downloaded_at: Optional[str],
    subtitle_id: Optional[str],
) -> str:
    seed = "||".join([
        normalize_fs_path(media_path),
        normalize_fs_path(subtitle_path),
        str(downloaded_at or ""),
        str(subtitle_id or ""),
    ])
    return uuid.uuid5(uuid.NAMESPACE_URL, seed).hex


def normalize_subtitle_provenance_entry(
    value: Any,
    *,
    media_path: str = "",
    subtitle_path: str = "",
    legacy_import: bool = True,
) -> Dict[str, Any]:
    raw = copy.deepcopy(dict(value)) if isinstance(value, dict) else {}
    provider = str(raw.get("provider") or "").strip().lower() or None
    subtitle_id = str(raw.get("subtitle_id") or raw.get("id") or "").strip() or None
    language = canonical_language(raw.get("language"))
    downloaded_at = str(raw.get("downloaded_at") or "").strip() or None
    batch_id = str(raw.get("batch_id") or "").strip() or None
    mode = str(raw.get("mode") or "").strip().lower() or None

    score_raw: Optional[float]
    score_percent: Optional[float]
    try:
        score_raw = float(raw.get("score_raw"))
    except (TypeError, ValueError):
        score_raw = None
    try:
        score_percent = float(raw.get("score_percent"))
    except (TypeError, ValueError):
        score_percent = None

    hearing_impaired_raw = raw.get("hearing_impaired")
    hearing_impaired = bool(hearing_impaired_raw) if hearing_impaired_raw is not None else None

    matches_payload = raw.get("matches")
    matches: List[str] = []
    if isinstance(matches_payload, list):
        for match in matches_payload:
            token = str(match or "").strip()
            if token:
                matches.append(token)
    matches = sorted(set(matches))

    record_id = str(raw.get("record_id") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{32}", record_id):
        record_id = build_legacy_inventory_record_id(
            str(raw.get("original_media_path") or media_path),
            str(raw.get("original_subtitle_path") or subtitle_path),
            downloaded_at,
            subtitle_id,
        )

    identity_payload = raw.get("media_identity")
    identity = dict(identity_payload) if isinstance(identity_payload, dict) else {}
    filename = str(identity.get("filename") or Path(media_path).name or "").strip()
    try:
        media_size = int(identity.get("size")) if identity.get("size") is not None else None
    except (TypeError, ValueError):
        media_size = None
    if media_size is not None and media_size <= 0:
        media_size = None

    original_media_path = str(raw.get("original_media_path") or media_path or "").strip()
    original_subtitle_path = str(raw.get("original_subtitle_path") or subtitle_path or "").strip()
    snapshot_payload = raw.get("media_snapshot")
    media_snapshot = copy.deepcopy(snapshot_payload) if isinstance(snapshot_payload, dict) else {}
    for key in ("display_name", "type", "modified_time"):
        if key not in media_snapshot:
            media_snapshot[key] = None
    overrides = raw.get("search_overrides")
    if "search_overrides" not in media_snapshot and overrides is not None:
        media_snapshot["search_overrides"] = copy.deepcopy(overrides)

    normalized = copy.deepcopy(raw)
    normalized.update({
        "provider": provider,
        "score_raw": score_raw,
        "score_percent": score_percent,
        "matches": matches,
        "subtitle_id": subtitle_id,
        "language": language,
        "hearing_impaired": hearing_impaired,
        "downloaded_at": downloaded_at,
        "batch_id": batch_id,
        "mode": mode,
        "record_id": record_id,
        "original_media_path": original_media_path,
        "original_subtitle_path": original_subtitle_path,
        "original_location_inferred": bool(raw.get("original_location_inferred", legacy_import)),
        "media_identity": {"filename": filename, "size": media_size},
        "media_snapshot": media_snapshot,
        "bad_sync": bool(raw.get("bad_sync", False)),
        "relinked_at": str(raw.get("relinked_at") or "").strip() or None,
    })
    return normalized


def collect_existing_provenance_by_target_path(
    media_paths: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    normalized_media_paths = {
        normalize_fs_path(str(path or "").strip())
        for path in media_paths
        if str(path or "").strip()
    }
    if not normalized_media_paths:
        return {}

    collected: Dict[str, Dict[str, Any]] = {}
    with automation_retry_lock:
        items_payload = automation_retry_state.get("items") or {}
        for media_path in normalized_media_paths:
            item = items_payload.get(media_path)
            if not isinstance(item, dict):
                continue
            subtitle_provenance = item.get("subtitle_provenance")
            if not isinstance(subtitle_provenance, dict):
                continue
            for subtitle_path, raw_provenance in subtitle_provenance.items():
                normalized_subtitle_path = normalize_fs_path(str(subtitle_path or ""))
                if not normalized_subtitle_path:
                    continue
                normalized_provenance = normalize_subtitle_provenance_entry(raw_provenance)
                score_raw = normalized_provenance.get("score_raw")
                try:
                    numeric_score = float(score_raw) if score_raw is not None else None
                except (TypeError, ValueError):
                    numeric_score = None
                normalized_provenance["score_raw"] = numeric_score
                collected[normalized_subtitle_path] = normalized_provenance
    return collected


def normalize_lifecycle_identity_part(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


def build_media_lifecycle_identity(media: Optional[Dict[str, Any]], path_value: Optional[str] = None) -> str:
    media_payload = media if isinstance(media, dict) else {}
    raw_path = str(path_value or media_payload.get("path") or "").strip()
    stem = normalize_lifecycle_identity_part(Path(raw_path).stem) if raw_path else ""
    try:
        size = int(media_payload.get("size") or media_payload.get("_scan_fingerprint_size") or 0)
    except (TypeError, ValueError):
        size = 0

    media_type = str(media_payload.get("type") or "").strip().lower()
    if media_type == "episode":
        series = normalize_lifecycle_identity_part(
            media_payload.get("series") or media_payload.get("title") or media_payload.get("display_name")
        )
        try:
            season = int(media_payload.get("season"))
        except (TypeError, ValueError):
            season = -1
        try:
            episode = int(media_payload.get("episode"))
        except (TypeError, ValueError):
            episode = -1
        base = f"episode:{series}:s{season}:e{episode}"
    elif media_type == "movie":
        title = normalize_lifecycle_identity_part(
            media_payload.get("title") or media_payload.get("name") or media_payload.get("display_name")
        )
        try:
            year = int(media_payload.get("year"))
        except (TypeError, ValueError):
            year = 0
        base = f"movie:{title}:{year}"
    else:
        display = normalize_lifecycle_identity_part(
            media_payload.get("display_name") or media_payload.get("name") or stem
        )
        base = f"video:{display}"

    if not stem or size <= 0:
        fallback = normalize_fs_path(raw_path) if raw_path else ""
        return f"path:{fallback}" if fallback else ""
    return f"{base}:release:{stem}:size:{size}"


def iso_to_unix_timestamp(value: Any) -> Optional[float]:
    return policy_iso_to_unix_timestamp(value)


def normalize_retry_item_entry(value: Any, fallback_path: str = "") -> Dict[str, Any]:
    raw = copy.deepcopy(dict(value)) if isinstance(value, dict) else {}
    path_value = str(raw.get("path") or fallback_path or "").strip()
    identity_key = str(raw.get("identity_key") or "").strip()
    first_seen_at = str(raw.get("first_seen_at") or "").strip() or None
    last_seen_at = str(raw.get("last_seen_at") or "").strip() or None
    languages_payload = raw.get("languages")
    languages: Dict[str, Dict[str, Any]] = {}
    if isinstance(languages_payload, dict):
        for lang_token, lang_state in languages_payload.items():
            token = canonical_language(lang_token)
            if not token:
                continue
            languages[token] = normalize_retry_language_entry(lang_state)
    last_download_payload = raw.get("last_download")
    last_download = dict(last_download_payload) if isinstance(last_download_payload, dict) else None
    subtitle_provenance_payload = raw.get("subtitle_provenance")
    subtitle_provenance: Dict[str, Dict[str, Any]] = {}
    if isinstance(subtitle_provenance_payload, dict):
        for subtitle_path, provenance in subtitle_provenance_payload.items():
            normalized_subtitle_path = normalize_fs_path(str(subtitle_path or ""))
            if not normalized_subtitle_path:
                continue
            subtitle_provenance[normalized_subtitle_path] = normalize_subtitle_provenance_entry(
                provenance,
                media_path=path_value,
                subtitle_path=str(subtitle_path or ""),
                legacy_import=True,
            )
    search_overrides = (
        normalize_search_override_envelope(raw.get("search_overrides"), allow_none=False)
        if "search_overrides" in raw else None
    )
    normalized = copy.deepcopy(raw)
    normalized.update({
        "path": path_value,
        "identity_key": identity_key,
        "first_seen_at": first_seen_at,
        "last_seen_at": last_seen_at,
        "languages": languages,
        "last_download": last_download,
        "subtitle_provenance": subtitle_provenance,
    })
    if "search_overrides" in raw:
        normalized["search_overrides"] = search_overrides
    return normalized


def validate_retry_item_payload(value: Any) -> None:
    """Reject malformed nested persisted values before compatibility normalization."""
    if not isinstance(value, dict):
        raise ValueError("retry item must be an object")
    history = value.get("rejected_subtitles", {})
    if not isinstance(history, dict) or any(
        not isinstance(rows, list) or len(rows) > 20 or
        any(not isinstance(digest, str) or not re.fullmatch(r"v1:[a-f0-9]{64}", digest) for digest in rows)
        for rows in history.values()
    ):
        raise ValueError("Invalid subtitle rejection history")
    for field_name in ("languages", "subtitle_provenance"):
        if field_name in value and value[field_name] is not None and not isinstance(value[field_name], dict):
            raise ValueError(f"retry {field_name} must be an object")
    if "last_download" in value and value["last_download"] is not None and not isinstance(value["last_download"], dict):
        raise ValueError("retry last_download must be an object")
    if "search_overrides" in value:
        try:
            normalize_search_override_envelope(value.get("search_overrides"), allow_none=False)
        except SearchMetadataValidationError as exc:
            raise ValueError(str(exc)) from exc
    languages_payload = value.get("languages")
    if isinstance(languages_payload, dict):
        for token, language_state in languages_payload.items():
            if not str(token or "").strip() or not isinstance(language_state, dict):
                raise ValueError("retry language state must be an object")
    provenance_payload = value.get("subtitle_provenance")
    if isinstance(provenance_payload, dict):
        for subtitle_path, provenance in provenance_payload.items():
            if not str(subtitle_path or "").strip() or not isinstance(provenance, dict):
                raise ValueError("retry subtitle provenance must be an object")
            if "record_id" in provenance and (
                not isinstance(provenance["record_id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", provenance["record_id"].strip().lower())
            ):
                raise ValueError("retry provenance record_id must be a lowercase UUID hex string")
            for field_name in ("original_media_path", "original_subtitle_path"):
                if field_name in provenance and provenance[field_name] is not None and not isinstance(provenance[field_name], str):
                    raise ValueError(f"retry provenance {field_name} must be a string")
            if "media_identity" in provenance:
                identity = provenance["media_identity"]
                if not isinstance(identity, dict) or not isinstance(identity.get("filename"), str):
                    raise ValueError("retry provenance media_identity is invalid")
                if identity.get("size") is not None and (
                    not isinstance(identity.get("size"), int) or identity.get("size") <= 0
                ):
                    raise ValueError("retry provenance media_identity size is invalid")


def validate_retry_state_auxiliary_payload(value: Any) -> None:
    """Validate v3 retained/projection maps without interpreting opaque fields."""
    if not isinstance(value, dict):
        raise ValueError("retry auxiliary payload must be an object")
    retained = value.get("retained_inventory", {})
    if retained is not None and not isinstance(retained, dict):
        raise ValueError("retry retained_inventory must be an object")
    active_ids: Set[str] = set()
    for retry_item in (value.get("items") or {}).values():
        if not isinstance(retry_item, dict):
            continue
        provenance_map = retry_item.get("subtitle_provenance") if isinstance(retry_item.get("subtitle_provenance"), dict) else {}
        for provenance in provenance_map.values():
            if isinstance(provenance, dict) and re.fullmatch(r"[0-9a-f]{32}", str(provenance.get("record_id") or "").lower()):
                active_ids.add(str(provenance.get("record_id")).lower())
    retained_ids: Set[str] = set()
    for retained_id, retained_item in (retained or {}).items():
        if not re.fullmatch(r"[0-9a-f]{32}", str(retained_id or "").lower()):
            raise ValueError("retry retained inventory ID is invalid")
        if not isinstance(retained_item, dict):
            raise ValueError("retry retained inventory entry must be an object")
        if not isinstance(retained_item.get("provenance"), dict):
            raise ValueError("retry retained inventory provenance must be an object")
        provenance_id = str(retained_item["provenance"].get("record_id") or "").lower()
        if provenance_id and provenance_id != str(retained_id).lower():
            raise ValueError("retry retained inventory ID does not match provenance")
        retained_ids.add(str(retained_id).lower())
    if active_ids.intersection(retained_ids):
        raise ValueError("retry inventory record_id is duplicated")
    pending = value.get("pending_library_repairs", {})
    if pending is not None and not isinstance(pending, dict):
        raise ValueError("retry pending_library_repairs must be an object")


def ensure_retry_item_for_media_locked(
    media: Dict[str, Any],
    *,
    touch_seen: bool = False,
    persist: bool = True,
    on_change: Optional[Callable[[], None]] = None,
) -> Dict[str, Any]:
    """Compatibility seam delegating lifecycle identity reconciliation."""
    return automation_retry_coordinator.reconcile_media(
        media,
        normalize_path=normalize_fs_path,
        build_identity=build_media_lifecycle_identity,
        ensure_empty_item=ensure_retry_item_locked,
        save_state=on_change or save_automation_retry_state_locked,
        touch_seen=touch_seen,
        persist=persist,
    )


def _get_retry_item_for_media_readonly(media: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Return retry state for media without reconciling or changing lifecycle state."""
    media_payload = media if isinstance(media, dict) else {}
    path_value = str(media_payload.get("path") or "").strip()
    normalized_path = normalize_fs_path(path_value)
    if not normalized_path:
        return None

    with automation_retry_lock:
        items = automation_retry_state.get("items") or {}
        item = items.get(normalized_path)
        return copy.deepcopy(item) if isinstance(item, dict) else None


def _get_retry_item_for_path_readonly(path_value: str) -> Optional[Dict[str, Any]]:
    """Return retry state for a path without creating a lifecycle entry."""
    normalized_path = normalize_fs_path(path_value)
    if not normalized_path:
        return None
    with automation_retry_lock:
        item = (automation_retry_state.get("items") or {}).get(normalized_path)
        return copy.deepcopy(item) if isinstance(item, dict) else None


def get_search_override_for_path_readonly(path_value: str) -> Optional[Dict[str, Any]]:
    """Read the authoritative correction without creating lifecycle state."""
    normalized_path = normalize_fs_path(path_value)
    if not normalized_path:
        return None
    with automation_retry_lock:
        item = (automation_retry_state.get("items") or {}).get(normalized_path)
        if not isinstance(item, dict) or "search_overrides" not in item:
            return None
        return normalize_search_override_envelope(item.get("search_overrides"))


def build_media_search_metadata(media: Dict[str, Any]) -> Dict[str, Any]:
    envelope = get_search_override_for_path_readonly(str(media.get("path") or ""))
    return build_search_metadata(media, envelope)


def project_media_with_search_metadata(media: Dict[str, Any]) -> Dict[str, Any]:
    """Return an effective display row while leaving the scanner row untouched."""
    envelope = get_search_override_for_path_readonly(str(media.get("path") or ""))
    projected = project_effective_media(media, envelope)
    projected["search_metadata"] = build_search_metadata(media, envelope)
    return projected


def _clear_retry_languages_locked(item: Dict[str, Any]) -> Tuple[List[str], int]:
    changed_languages: List[str] = []
    languages = item.get("languages") if isinstance(item.get("languages"), dict) else {}
    for language, raw_state in languages.items():
        if not isinstance(raw_state, dict):
            continue
        state = normalize_retry_language_entry(raw_state)
        changed = any([
            int(state.get("attempt_count", 0) or 0) != 0,
            float(state.get("next_eligible_at", 0.0) or 0.0) != 0.0,
            str(state.get("last_result") or "") != "",
            state.get("retired_at") is not None,
            state.get("retire_reason") is not None,
        ])
        if not changed:
            continue
        state.update({
            "attempt_count": 0,
            "next_eligible_at": 0.0,
            "last_result": "",
            "retired_at": None,
            "retire_reason": None,
        })
        languages[language] = state
        changed_languages.append(str(language))
    return sorted(set(changed_languages)), len(set(changed_languages))


def _effective_media_for_read(media: Dict[str, Any]) -> Dict[str, Any]:
    return project_media_with_search_metadata(media)


def build_search_metadata_config(paths: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Build the server-owned correction snapshot consumed by execution."""
    requested = {str(path) for path in paths if str(path).strip()}
    if not requested:
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    for path in requested:
        media = library_manager.get_by_path(path)
        if not isinstance(media, dict):
            continue
        metadata = build_media_search_metadata(media)
        envelope = get_search_override_for_path_readonly(str(media.get("path") or ""))
        item: Dict[str, Any] = {
            "effective": copy.deepcopy(metadata["effective"]),
            "has_override": bool(metadata["has_override"]),
            "revision": metadata["revision"],
            "correction_revision": int((envelope or {}).get("revision", 0) or 0),
        }
        if bool(media.get("_scan_parse_failed")):
            item["fallback"] = {
                field: copy.deepcopy(media.get(field))
                for field in ("source", "release_group", "resolution", "streaming_service", "video_codec", "audio_codec", "frame_rate", "duration")
                if media.get(field) is not None
            }
        result[path] = item
    return result


def sync_retry_lifecycle_seen(media_items: Sequence[Dict[str, Any]]) -> int:
    """Reconcile seen media through the automation lifecycle coordinator."""
    rules = settings_manager.get().subtitle_coverage
    return automation_retry_coordinator.sync_seen(
        media_items,
        reconcile_media=ensure_retry_item_for_media_locked,
        media_languages=lambda media, include_external: media_languages_set(media, rules, include_external),
        normalize_state=normalize_retry_language_entry,
        clear_retirement=clear_retry_retirement,
        save_state=save_automation_retry_state_locked,
    )


automation_retry_store = AutomationRetryStore(
    path=AUTOMATION_RETRY_STATE_PATH,
    version=AUTOMATION_RETRY_STATE_VERSION,
    default_state=default_automation_retry_state,
    normalize_path=normalize_fs_path,
    validate_item=validate_retry_item_payload,
    normalize_item=normalize_retry_item_entry,
    read_json=read_json_file,
    atomic_write=atomic_write_json,
    storage_error_type=StorageUnavailableError,
    validate_state=validate_retry_state_auxiliary_payload,
)


def load_automation_retry_state() -> Dict[str, Any]:
    global automation_retry_storage_error
    if automation_retry_storage_error is not None:
        return default_automation_retry_state()
    automation_retry_store.path = AUTOMATION_RETRY_STATE_PATH
    state, error = automation_retry_store.load()
    automation_retry_storage_error = error
    return state


def save_automation_retry_state_locked() -> None:
    global automation_retry_storage_error, automation_retry_durable_snapshot, automation_retry_revision
    automation_retry_store.path = AUTOMATION_RETRY_STATE_PATH
    try:
        snapshot, error = automation_retry_store.save(
            automation_retry_state,
            automation_retry_durable_snapshot,
            automation_retry_storage_error,
        )
    except StorageUnavailableError as exc:
        automation_retry_storage_error = exc
        raise
    automation_retry_storage_error = error
    automation_retry_durable_snapshot = snapshot
    automation_retry_revision += 1
    _dashboard_source_changed("automation_retry", automation_retry_revision)


def initialize_automation_retry_state() -> None:
    """Load retry state through the automation lifecycle coordinator."""
    def set_snapshot(loaded: Dict[str, Any]) -> None:
        global automation_retry_durable_snapshot, automation_retry_revision
        automation_retry_durable_snapshot = copy.deepcopy(loaded)
        if automation_retry_storage_error is None:
            automation_retry_revision += 1
            _dashboard_source_changed("automation_retry", automation_retry_revision)

    automation_retry_coordinator.initialize(
        load_automation_retry_state,
        set_snapshot,
    )


def ensure_retry_item_locked(path_value: str) -> Dict[str, Any]:
    normalized_path = normalize_fs_path(path_value)
    if not normalized_path:
        normalized_path = str(path_value or "").strip()
    items = automation_retry_state.setdefault("items", {})
    if normalized_path not in items:
        now_iso = datetime.now().isoformat()
        items[normalized_path] = {
            "path": str(path_value or "").strip(),
            "identity_key": "",
            "first_seen_at": now_iso,
            "last_seen_at": now_iso,
            "languages": {},
            "last_download": None,
            "subtitle_provenance": {},
        }
    item = items[normalized_path]
    if not str(item.get("path") or "").strip():
        item["path"] = str(path_value or "").strip()
    if "identity_key" not in item:
        item["identity_key"] = ""
    if not str(item.get("first_seen_at") or "").strip():
        item["first_seen_at"] = datetime.now().isoformat()
    if not str(item.get("last_seen_at") or "").strip():
        item["last_seen_at"] = item.get("first_seen_at") or datetime.now().isoformat()
    if not isinstance(item.get("languages"), dict):
        item["languages"] = {}
    if not isinstance(item.get("subtitle_provenance"), dict):
        item["subtitle_provenance"] = {}
    return item


def get_backoff_delay_hours(attempt_count: int) -> int:
    return get_policy_backoff_delay_hours(attempt_count, AUTO_DOWNLOAD_BACKOFF_LADDER_HOURS)


def reset_automation_retry_backoff(reason: str) -> int:
    touched = 0
    with automation_retry_lock:
        for item in (automation_retry_state.get("items") or {}).values():
            languages = item.get("languages") if isinstance(item, dict) else None
            if not isinstance(languages, dict):
                continue
            for language_state in languages.values():
                if not isinstance(language_state, dict):
                    continue
                if float(language_state.get("next_eligible_at", 0.0) or 0.0) > 0:
                    touched += 1
                if str(language_state.get("retired_at") or "").strip():
                    touched += 1
                language_state["attempt_count"] = 0
                language_state["next_eligible_at"] = 0.0
                language_state["retired_at"] = None
                language_state["retire_reason"] = None
                if str(language_state.get("last_result") or "").strip().lower() != "success":
                    language_state["last_result"] = ""
        if touched > 0:
            save_automation_retry_state_locked()
    if touched > 0:
        log_scheduler.info(f"Automation retry backoff reset due to {reason}; updated={touched}")
    return touched


def upsert_subtitle_provenance_from_result_item(
    *,
    entry: Dict[str, Any],
    result_item: Dict[str, Any],
    batch_id: str,
    mode: str,
    downloaded_at: str,
) -> List[Dict[str, Any]]:
    details_payload = result_item.get("details")
    details = details_payload if isinstance(details_payload, list) else []
    subtitle_provenance = entry.setdefault("subtitle_provenance", {})
    if not isinstance(subtitle_provenance, dict):
        subtitle_provenance = {}
        entry["subtitle_provenance"] = subtitle_provenance

    downloaded_subtitles: List[Dict[str, Any]] = []
    normalized_mode = str(mode or "manual").strip().lower() or "manual"
    normalized_batch_id = str(batch_id or "").strip() or None
    normalized_downloaded_at = str(downloaded_at or "").strip() or None

    for detail in details:
        if not isinstance(detail, dict):
            continue
        subtitle_path = str(detail.get("path") or "").strip() or None
        normalized_subtitle_path = normalize_fs_path(subtitle_path or "")
        language = canonical_language(detail.get("language")) or str(detail.get("language") or "").strip().lower() or None
        provider = str(detail.get("provider") or "").strip().lower() or None
        subtitle_id = str(detail.get("subtitle_id") or detail.get("id") or "").strip() or None

        score_raw: Optional[float]
        score_percent: Optional[float]
        try:
            score_raw = float(detail.get("score_raw"))
        except (TypeError, ValueError):
            score_raw = None
        try:
            score_percent = float(detail.get("score_percent"))
        except (TypeError, ValueError):
            score_percent = None

        hearing_impaired_value = detail.get("hearing_impaired")
        hearing_impaired = bool(hearing_impaired_value) if hearing_impaired_value is not None else None

        raw_matches = detail.get("matches")
        matches: List[str] = []
        if isinstance(raw_matches, list):
            for match in raw_matches:
                token = str(match or "").strip()
                if token:
                    matches.append(token)
        matches = sorted(set(matches))

        provenance_entry = normalize_subtitle_provenance_entry({
            "record_id": detail.get("_pending_operation") or uuid.uuid4().hex,
            "published_digest": detail.get("published_digest"),
            "original_media_path": str(entry.get("path") or "").strip(),
            "original_subtitle_path": str(subtitle_path or "").strip(),
            "original_location_inferred": False,
            "media_identity": {
                "filename": Path(str(entry.get("path") or "")).name,
                "size": int(entry.get("size")) if str(entry.get("size") or "").isdigit() and int(entry.get("size")) > 0 else None,
            },
            "media_snapshot": {
                "display_name": entry.get("display_name") or entry.get("name"),
                "type": entry.get("type"),
                "modified_time": entry.get("modified_time"),
                "search_overrides": copy.deepcopy(entry.get("search_overrides")) if entry.get("search_overrides") is not None else None,
            },
            "bad_sync": False,
            "relinked_at": None,
            "provider": provider,
            "score_raw": score_raw,
            "score_percent": score_percent,
            "matches": matches,
            "subtitle_id": subtitle_id,
            "language": language,
            "hearing_impaired": hearing_impaired,
            "downloaded_at": normalized_downloaded_at,
            "batch_id": normalized_batch_id,
            "mode": normalized_mode,
        })
        if normalized_subtitle_path:
            subtitle_provenance[normalized_subtitle_path] = provenance_entry

        downloaded_subtitles.append({
            "path": subtitle_path,
            "language": provenance_entry.get("language"),
            "provider": provenance_entry.get("provider"),
            "score_raw": provenance_entry.get("score_raw"),
            "score_percent": provenance_entry.get("score_percent"),
            "matches": provenance_entry.get("matches") or [],
            "subtitle_id": provenance_entry.get("subtitle_id"),
            "hearing_impaired": provenance_entry.get("hearing_impaired"),
            "downloaded_at": provenance_entry.get("downloaded_at"),
            "download_mode": provenance_entry.get("mode"),
            "download_batch_id": provenance_entry.get("batch_id"),
        })

    return downloaded_subtitles


def remove_subtitle_provenance_path(video_path: str, subtitle_path: str) -> None:
    normalized_video_path = normalize_fs_path(video_path)
    normalized_subtitle_path = normalize_fs_path(subtitle_path)
    if not normalized_video_path or not normalized_subtitle_path:
        return

    with inventory_mutation_lock:
        with automation_retry_lock:
            item = (automation_retry_state.get("items") or {}).get(normalized_video_path)
            if not isinstance(item, dict):
                return
            subtitle_provenance = item.get("subtitle_provenance")
            if not isinstance(subtitle_provenance, dict):
                return
            if subtitle_provenance.pop(normalized_subtitle_path, None) is not None:
                save_automation_retry_state_locked()


def rename_subtitle_provenance_path(
    video_path: str,
    old_subtitle_path: str,
    new_subtitle_path: str,
    resolved_lang: Optional[str] = None,
) -> None:
    normalized_video_path = normalize_fs_path(video_path)
    normalized_old_path = normalize_fs_path(old_subtitle_path)
    normalized_new_path = normalize_fs_path(new_subtitle_path)
    if not normalized_video_path or not normalized_new_path:
        return

    normalized_language = canonical_language(resolved_lang) if resolved_lang is not None else None
    with inventory_mutation_lock:
        with automation_retry_lock:
            item = (automation_retry_state.get("items") or {}).get(normalized_video_path)
            if not isinstance(item, dict):
                return
            subtitle_provenance = item.get("subtitle_provenance")
            if not isinstance(subtitle_provenance, dict):
                return

            existing_entry = subtitle_provenance.get(normalized_old_path) if normalized_old_path else None
            if not isinstance(existing_entry, dict):
                existing_entry = subtitle_provenance.get(normalized_new_path) if normalized_new_path else None
            if not isinstance(existing_entry, dict):
                return

            updated_entry = normalize_subtitle_provenance_entry(existing_entry)
            if normalized_language:
                updated_entry["language"] = normalized_language
            subtitle_provenance[normalized_new_path] = updated_entry
            if normalized_old_path and normalized_old_path != normalized_new_path:
                subtitle_provenance.pop(normalized_old_path, None)
            save_automation_retry_state_locked()


def _upsert_last_download_snapshot_locked(
    *,
    mode: str,
    batch_id: str,
    result_item: Dict[str, Any],
    fallback_elapsed_seconds: float,
    fallback_requested_languages: Sequence[str],
) -> None:
    path = str(result_item.get("path") or "").strip()
    if not path:
        return
    details_payload = result_item.get("details")
    details = details_payload if isinstance(details_payload, list) else []
    provider_download_counts: Dict[str, int] = {}
    for detail in details:
        if not isinstance(detail, dict):
            continue
        token = str(detail.get("provider") or "").strip().lower()
        if token:
            provider_download_counts[token] = provider_download_counts.get(token, 0) + 1

    requested = normalize_requested_languages(result_item.get("requested_languages") or fallback_requested_languages)
    downloaded = normalize_requested_languages(result_item.get("languages") or [])
    missing = normalize_requested_languages(result_item.get("missing_languages") or [lang for lang in requested if lang not in downloaded])
    snapshot_time = datetime.now().isoformat()
    normalized_mode = str(mode or "manual").strip().lower() or "manual"
    normalized_batch_id = str(batch_id or "").strip() or None
    score_policy_payload = result_item.get("score_policy")
    score_policy = dict(score_policy_payload) if isinstance(score_policy_payload, dict) else None
    snapshot = {
        "mode": normalized_mode,
        "status": str(result_item.get("status") or ("success" if result_item.get("success") else "error")).strip().lower() or "error",
        "requested_languages": requested,
        "downloaded_languages": downloaded,
        "missing_languages": missing,
        "provider_summary": provider_download_counts,
        "error": shorten_error_text(result_item.get("error")),
        "timestamp": snapshot_time,
        "batch_id": normalized_batch_id,
        "elapsed_seconds": float(result_item.get("total_seconds", fallback_elapsed_seconds) or fallback_elapsed_seconds or 0.0),
        "downloaded_subtitles": [],
        "score_policy": score_policy,
    }
    entry = ensure_retry_item_locked(path)
    snapshot["downloaded_subtitles"] = upsert_subtitle_provenance_from_result_item(
        entry=entry,
        result_item=result_item,
        batch_id=batch_id,
        mode=mode,
        downloaded_at=snapshot_time,
    )
    if normalized_mode == "manual":
        languages = entry.setdefault("languages", {})
        for lang in downloaded:
            token = canonical_language(lang)
            if not token:
                continue
            state = normalize_retry_language_entry(languages.get(token))
            state["last_result"] = "success"
            state["next_eligible_at"] = 0.0
            clear_retry_retirement(state)
            languages[token] = state
    entry["last_download"] = snapshot


def build_manual_conflict_resolve_result_item(
    *,
    video_path: str,
    details: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    normalized_details = [dict(item) for item in details if isinstance(item, dict)]
    downloaded_languages = normalize_requested_languages(
        [item.get("language") for item in normalized_details if item.get("language")]
    )
    return {
        "success": True,
        "status": "success",
        "path": video_path,
        "downloaded": len(normalized_details),
        "requested_languages": downloaded_languages,
        "languages": downloaded_languages,
        "missing_languages": [],
        "details": normalized_details,
        "total_seconds": 0.0,
        "score_policy": None,
    }


def get_item_known_age_days(item: Dict[str, Any], now_ts: Optional[float] = None) -> Optional[float]:
    return get_policy_item_known_age_days(item, now_ts=now_ts)


def should_retire_retry_language(
    *,
    item: Dict[str, Any],
    language_state: Dict[str, Any],
    settings: AppSettings,
    now_ts: Optional[float] = None,
) -> bool:
    return should_policy_retire_retry_language(
        item=item,
        language_state=language_state,
        settings=settings,
        now_ts=now_ts,
    )


def clear_retry_retirement(language_state: Dict[str, Any]) -> None:
    clear_policy_retry_retirement(language_state)


def maybe_retire_retry_language(
    *,
    item: Dict[str, Any],
    language_state: Dict[str, Any],
    settings: AppSettings,
    now_ts: Optional[float] = None,
    now_iso: Optional[str] = None,
) -> bool:
    return maybe_policy_retire_retry_language(
        item=item,
        language_state=language_state,
        settings=settings,
        now_ts=now_ts,
        now_iso=now_iso,
    )


def _runtime_operation_reason_locked() -> Optional[str]:
    """Return the public operation reason while admission is serialized."""
    owner = str(runtime_admission_state.get("owner") or "").strip().lower()
    if subtitle_recovery_failed:
        return "subtitle_recovery_required"
    if owner:
        return str(runtime_admission_state.get("reason") or "inventory_mutation_running")
    # These projections cover the short window between an async route being
    # accepted and its worker claiming the common reservation.
    if bool(scan_status.get("running")):
        return "scan_running"
    if bool(automation_download_status.get("running")) or automation_runtime.is_running("download"):
        return "automation_download_running"
    if bool(automation_scan_status.get("running")) or automation_runtime.is_running("scan"):
        return "scan_running"
    if automation_runtime.is_manual_download_running():
        return "manual_download_running"
    return None


def _try_acquire_runtime_admission_locked(owner: str, reason: str) -> bool:
    """Atomically claim the shared runtime reservation.

    Callers must hold ``inventory_mutation_lock``.  Existing status flags are
    consulted under the same lock so a check-then-act race cannot enter a
    worker or metadata mutation between two operations.
    """
    token = str(owner or "").strip().lower()
    if not token:
        return False
    if runtime_admission_state.get("owner"):
        return False
    existing = _runtime_operation_reason_locked()
    if existing:
        return False
    runtime_admission_state.update(owner=token, reason=str(reason or "inventory_mutation_running"))
    return True


def _release_runtime_admission_locked(owner: Optional[str] = None) -> None:
    current = str(runtime_admission_state.get("owner") or "").strip().lower()
    requested = str(owner or "").strip().lower()
    if current and (not requested or current == requested):
        if current in {"manual", "download", "conflict", "file_mutation"}:
            _recover_subtitles()
        runtime_admission_state.update(owner=None, reason=None)


def _try_start_inventory_mutation(owner: str = "mutation") -> bool:
    with inventory_mutation_lock:
        return _try_acquire_runtime_admission_locked(owner, "inventory_mutation_running")


def _finish_inventory_mutation(owner: str = "mutation") -> None:
    with inventory_mutation_lock:
        _release_runtime_admission_locked(owner)


@contextmanager
def _runtime_mutation_reservation(owner: str = "mutation") -> Iterator[bool]:
    admitted = _try_start_inventory_mutation(owner)
    try:
        yield admitted
    finally:
        if admitted:
            _finish_inventory_mutation(owner)


def _admit_file_mutation(function: Any) -> Any:
    """Decorate subtitle file mutations with the common admission guard."""
    @wraps(function)
    async def guarded(*args: Any, **kwargs: Any) -> Any:
        if not _try_start_inventory_mutation("file_mutation"):
            raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
        try:
            return await function(*args, **kwargs)
        finally:
            _finish_inventory_mutation("file_mutation")
    return guarded


def prune_priority_paths(existing_paths: Sequence[str]) -> Dict[str, Any]:
    existing_set = {str(path).strip() for path in existing_paths if str(path).strip()}
    state = load_automation_state()
    state["priority_paths"] = [path for path in state.get("priority_paths", []) if path in existing_set]
    return state


def enqueue_priority_paths(new_paths: Sequence[str]) -> Dict[str, Any]:
    incoming = [str(path).strip() for path in new_paths if str(path).strip()]
    if not incoming:
        return load_automation_state()
    state = load_automation_state()
    existing = [str(path).strip() for path in state.get("priority_paths", []) if str(path).strip()]
    seen: Set[str] = set()
    merged: List[str] = []
    for path in incoming + existing:
        if path in seen:
            continue
        seen.add(path)
        merged.append(path)
    state["priority_paths"] = merged
    save_automation_state(state)
    return state


def _try_start_automation(kind: str) -> bool:
    reason = "scan_running" if str(kind).strip().lower() == "scan" else "automation_download_running"
    with inventory_mutation_lock:
        if not _try_acquire_runtime_admission_locked(str(kind).strip().lower(), reason):
            return False
        if not automation_runtime.try_start(kind):
            _release_runtime_admission_locked(str(kind).strip().lower())
            return False
        return True


def _finish_automation(kind: str) -> None:
    automation_runtime.finish(kind)
    with inventory_mutation_lock:
        _release_runtime_admission_locked(str(kind).strip().lower())


def _queue_pending_automation(kind: str) -> bool:
    return automation_runtime.queue_pending(kind)


def _pop_pending_automation(kind: str) -> bool:
    return automation_runtime.pop_pending(kind)


def _is_runtime_running(kind: str) -> bool:
    return automation_runtime.is_running(kind)


def _request_automation_stop() -> None:
    automation_runtime.request_stop()


def _is_automation_stop_requested() -> bool:
    return automation_runtime.is_stop_requested()


def _clear_automation_stop_requested() -> None:
    automation_runtime.clear_stop_requested()


def _try_start_manual_download(batch_id: str) -> bool:
    with inventory_mutation_lock:
        if not _try_acquire_runtime_admission_locked("manual", "manual_download_running"):
            return False
        if not automation_runtime.try_start_manual_download(batch_id):
            _release_runtime_admission_locked("manual")
            return False
        return True


def _finish_manual_download() -> None:
    automation_runtime.finish_manual_download()
    with inventory_mutation_lock:
        _release_runtime_admission_locked("manual")


def _set_manual_download_process(process: Optional[Any]) -> None:
    automation_runtime.set_manual_download_process(process)


def _is_manual_download_running() -> bool:
    return automation_runtime.is_manual_download_running()


def _request_manual_download_stop() -> bool:
    return automation_runtime.request_manual_download_stop()


def _is_manual_download_stop_requested() -> bool:
    return automation_runtime.is_manual_download_stop_requested()


def _start_deferred_automation_worker(worker_fn: Any, name: str) -> None:
    automation_runtime.start_worker(worker_fn, name)


def _plan_download_batch(
    records: Sequence[Dict[str, Any]],
    state: Dict[str, Any],
    max_items: int,
) -> Tuple[Dict[str, Dict[str, Any]], List[str], Dict[str, Any]]:
    eligible = {row["path"]: row for row in records if row["eligibility_bucket"] == "eligible"}
    selected, next_state = select_policy_download_batch(list(eligible), state, max_items)
    return eligible, selected, next_state


def extract_media_year(media: Optional[Dict[str, Any]]) -> Optional[int]:
    if not isinstance(media, dict):
        return None
    raw = media.get("year")
    try:
        year_value = int(raw)
    except (TypeError, ValueError):
        return None
    if year_value < 1900 or year_value > 2100:
        return None
    return year_value


def compute_media_age_policy(media: Optional[Dict[str, Any]], settings: AppSettings, now_ts: Optional[float] = None) -> Dict[str, Any]:
    current_ts = float(now_ts if now_ts is not None else time.time())
    file_age_days: Optional[float] = None
    max_age_days = max(0, int(getattr(settings, "automation_download_max_age_days", 0) or 0))
    modified = (media or {}).get("modified_time") if isinstance(media, dict) else None
    try:
        modified_ts = float(modified)
    except (TypeError, ValueError):
        modified_ts = None
    if modified_ts is not None and modified_ts > 0:
        file_age_days = max(0.0, (current_ts - modified_ts) / 86400.0)

    release_year = extract_media_year(media)
    release_age_years: Optional[int] = None
    within_release_age_limit = True
    release_cap = max(0, int(getattr(settings, "automation_download_release_max_age_years", 0) or 0))
    if release_year is not None:
        release_age_years = max(0, datetime.fromtimestamp(current_ts).year - release_year)
        if release_cap > 0 and release_age_years > release_cap:
            within_release_age_limit = False

    return {
        "file_age_days": round(file_age_days, 3) if file_age_days is not None else None,
        "legacy_file_age_limit_days": max_age_days,
        "release_year": release_year,
        "release_age_years": release_age_years,
        "within_file_age_limit": True,
        "within_release_age_limit": within_release_age_limit,
    }


def get_retry_language_snapshot(path_value: str, language: str) -> Dict[str, Any]:
    token = canonical_language(language)
    if not token:
        return {
            "attempt_count": 0,
            "last_attempt_at": None,
            "next_eligible_at": 0.0,
            "last_result": "",
        }
    normalized_path = normalize_fs_path(path_value)
    with automation_retry_lock:
        item = (automation_retry_state.get("items") or {}).get(normalized_path)
        if not isinstance(item, dict):
            return {
                "attempt_count": 0,
                "last_attempt_at": None,
                "next_eligible_at": 0.0,
                "last_result": "",
            }
        languages = item.get("languages")
        if not isinstance(languages, dict):
            return {
                "attempt_count": 0,
                "last_attempt_at": None,
                "next_eligible_at": 0.0,
                "last_result": "",
            }
        return normalize_retry_language_entry(languages.get(token))


def to_iso_from_unix_ts(value: Any) -> Optional[str]:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(ts).isoformat()
    except Exception:
        return None


def to_unix_ts_from_iso(value: Any) -> Optional[float]:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).timestamp()
    except Exception:
        return None


def tokenize_text_search(query: Any) -> List[str]:
    raw = str(query or "").strip().lower()
    if not raw:
        return []
    tokens: List[str] = []
    for match in re.finditer(r'"([^"]+)"|(\S+)', raw):
        token = str(match.group(1) or match.group(2) or "").strip()
        if token:
            tokens.append(token)
    return tokens


def normalize_downloaded_inventory_media_type(value: Any) -> str:
    token = str(value or "all").strip().lower() or "all"
    if token in DOWNLOADED_SUBTITLE_INVENTORY_MEDIA_TYPES:
        return token
    raise ValueError(
        "Invalid media_type. Allowed values: all, movie, episode, video"
    )


def normalize_downloaded_inventory_sort(value: Any) -> str:
    token = str(value or "downloaded_new").strip().lower() or "downloaded_new"
    if token in DOWNLOADED_SUBTITLE_INVENTORY_SORTS:
        return token
    allowed = ", ".join(sorted(DOWNLOADED_SUBTITLE_INVENTORY_SORTS))
    raise ValueError(f"Invalid sort. Allowed values: {allowed}")


def normalize_downloaded_inventory_media_type_value(value: Any) -> str:
    token = str(value or "").strip().lower()
    if token in {"movie", "episode"}:
        return token
    return "video"


def build_downloaded_subtitle_record_id(
    media_path: str,
    subtitle_path: str,
    downloaded_at: Optional[str],
    subtitle_id: Optional[str],
) -> str:
    seed = "||".join([
        normalize_fs_path(media_path),
        normalize_fs_path(subtitle_path),
        str(downloaded_at or ""),
        str(subtitle_id or ""),
    ])
    return uuid.uuid5(uuid.NAMESPACE_URL, seed).hex


def collect_downloaded_subtitle_inventory_rows() -> List[Dict[str, Any]]:
    active_media_by_path: Dict[str, Dict[str, Any]] = {}
    for media_item in library_manager.get_all():
        if not isinstance(media_item, dict):
            continue
        media_path = str(media_item.get("path") or "").strip()
        if not media_path or ignored_manager.is_ignored(media_path):
            continue
        active_media_by_path[normalize_fs_path(media_path)] = media_item

    with automation_retry_lock:
        retry_items_snapshot = copy.deepcopy(automation_retry_state.get("items") or {})
        retained_snapshot = copy.deepcopy(automation_retry_state.get("retained_inventory") or {})
        pending_snapshot = copy.deepcopy(automation_retry_state.get("pending_library_repairs") or {})

    entries: List[Tuple[str, str, Dict[str, Any], Optional[Dict[str, Any]], Optional[str], Optional[str]]] = []
    for retry_media_path, retry_item in retry_items_snapshot.items():
        if not isinstance(retry_item, dict):
            continue
        media_path = str(retry_item.get("path") or retry_media_path or "").strip()
        provenance_map = retry_item.get("subtitle_provenance") if isinstance(retry_item.get("subtitle_provenance"), dict) else {}
        for subtitle_path_key, raw_provenance in provenance_map.items():
            subtitle_path = str(subtitle_path_key or "").strip()
            if subtitle_path:
                normalized_provenance = normalize_subtitle_provenance_entry(raw_provenance, media_path=media_path, subtitle_path=subtitle_path)
                identity = normalized_provenance.get("media_identity") if isinstance(normalized_provenance.get("media_identity"), dict) else {}
                active_media = active_media_by_path.get(normalize_fs_path(media_path))
                if identity.get("size") is None and isinstance(active_media, dict):
                    try:
                        active_size = int(active_media.get("size"))
                    except (TypeError, ValueError):
                        active_size = 0
                    if active_size > 0:
                        identity["size"] = active_size
                        identity["filename"] = Path(media_path).name
                if identity.get("size") is None:
                    match = re.search(r":release:(?P<name>.+):size:(?P<size>[1-9][0-9]*)$", str(retry_item.get("identity_key") or ""))
                    if match and match.group("name") == Path(media_path).stem:
                        identity["size"] = int(match.group("size"))
                        identity["filename"] = Path(media_path).name
                correction_conflict = bool(
                    retry_item.get("search_override_needs_review")
                    or (isinstance(retry_item.get("search_override_conflicts"), list) and retry_item.get("search_override_conflicts"))
                )
                entries.append((
                    media_path,
                    subtitle_path,
                    normalized_provenance,
                    active_media,
                    None,
                    "destination_conflict" if correction_conflict else None,
                ))
    for retained_key, retained in retained_snapshot.items():
        if not isinstance(retained, dict):
            continue
        media_path = str(retained.get("media_path") or "").strip()
        subtitle_path = str(retained.get("subtitle_path") or "").strip()
        provenance = retained.get("provenance")
        if not media_path or not subtitle_path or not isinstance(provenance, dict):
            continue
        entries.append((media_path, subtitle_path, normalize_subtitle_provenance_entry(provenance, media_path=media_path, subtitle_path=subtitle_path), active_media_by_path.get(normalize_fs_path(media_path)), str(retained.get("destination_record_id") or "").strip() or None, str(retained.get("status_reason") or "").strip() or None))

    rows: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    if not entries:
        return rows
    roots = extract_paths(settings_manager.get().scan_paths, enabled_only=True)
    root_available = {root: os.path.isdir(root) for root in roots}
    file_states: Dict[str, Optional[bool]] = {}

    def file_state(path: str) -> Optional[bool]:
        if path not in file_states:
            file_states[path] = _inventory_file_state(path)
        return file_states[path]

    for media_path, subtitle_path, provenance, media_item, destination_record_id, retained_reason in entries:
        record_id = str(provenance.get("record_id") or build_legacy_inventory_record_id(media_path, subtitle_path, provenance.get("downloaded_at"), provenance.get("subtitle_id"))).lower()
        if record_id in seen_ids:
            raise ValueError(f"duplicate inventory record_id: {record_id}")
        seen_ids.add(record_id)
        snapshot = provenance.get("media_snapshot") if isinstance(provenance.get("media_snapshot"), dict) else {}
        media_display_name = str((media_item or {}).get("display_name") or (media_item or {}).get("name") or snapshot.get("display_name") or Path(media_path).stem).strip() or Path(media_path).stem
        media_type = normalize_downloaded_inventory_media_type_value((media_item or {}).get("type") or snapshot.get("type"))
        try:
            media_modified_time = float((media_item or {}).get("modified_time"))
        except (TypeError, ValueError):
            try:
                media_modified_time = float(snapshot.get("modified_time"))
            except (TypeError, ValueError):
                media_modified_time = None
        media_exists = file_state(media_path)
        subtitle_exists = file_state(subtitle_path)
        configured = False
        source_accessible = True
        for root, available in root_available.items():
            media_in_root = is_within(media_path, root)
            subtitle_in_root = is_within(subtitle_path, root)
            if media_in_root and subtitle_in_root:
                configured = True
            if not available and (media_in_root or subtitle_in_root):
                source_accessible = False
        conflict = bool(destination_record_id or retained_reason == "destination_conflict")
        status, status_reason = classify_status(media_exists=media_exists, subtitle_exists=subtitle_exists, source_accessible=source_accessible, configured=configured, conflict=conflict, reason=retained_reason)
        if media_exists is None or subtitle_exists is None:
            status, status_reason = classify_status(media_exists=media_exists, subtitle_exists=subtitle_exists, source_accessible=False, configured=configured, conflict=conflict, reason="root_unavailable")
        subtitle_bad_sync = bool(provenance.get("bad_sync", False))
        if isinstance(media_item, dict):
            for subtitle in media_item.get("subtitles") or []:
                if isinstance(subtitle, dict) and normalize_fs_path(str(subtitle.get("path") or "")) == normalize_fs_path(subtitle_path):
                    subtitle_bad_sync = bool(subtitle.get("bad_sync", subtitle_bad_sync))
        pending = pending_snapshot.get(record_id) if isinstance(pending_snapshot, dict) else None
        if isinstance(pending, dict) and "bad_sync" in pending:
            subtitle_bad_sync = bool(pending.get("bad_sync"))
        downloaded_at = str(provenance.get("downloaded_at") or "").strip() or None
        downloaded_ts = to_unix_ts_from_iso(downloaded_at)
        if downloaded_at and downloaded_ts is None:
            downloaded_at = None
        try:
            score_raw = float(provenance.get("score_raw"))
        except (TypeError, ValueError):
            score_raw = None
        try:
            score_percent = float(provenance.get("score_percent"))
        except (TypeError, ValueError):
            score_percent = None
        rows.append({
            "record_id": record_id,
            "media_path": media_path,
            "media_display_name": media_display_name,
            "media_type": media_type,
            "media_modified_time": media_modified_time,
            "subtitle_path": subtitle_path,
            "language": canonical_language(provenance.get("language")) or "und",
            "provider": str(provenance.get("provider") or "").strip().lower() or None,
            "score_raw": score_raw,
            "score_percent": score_percent,
            "matches": sorted({str(token).strip() for token in (provenance.get("matches") or []) if str(token).strip()}),
            "subtitle_id": str(provenance.get("subtitle_id") or "").strip() or None,
            "hearing_impaired": provenance.get("hearing_impaired"),
            "downloaded_at": downloaded_at,
            "download_mode": str(provenance.get("mode") or "").strip().lower() or None,
            "download_batch_id": str(provenance.get("batch_id") or "").strip() or None,
            "subtitle_exists": subtitle_exists is True,
            "bad_sync": subtitle_bad_sync,
            "original_media_path": str(provenance.get("original_media_path") or media_path),
            "original_subtitle_path": str(provenance.get("original_subtitle_path") or subtitle_path),
            "original_location_inferred": bool(provenance.get("original_location_inferred", True)),
            "media_in_library": isinstance(media_item, dict),
            "media_exists": media_exists,
            "status": status,
            "status_reason": status_reason,
            "relinked_at": provenance.get("relinked_at"),
            "destination_record_id": destination_record_id,
            "_media_identity": copy.deepcopy(provenance.get("media_identity") or {"filename": Path(media_path).name, "size": None}),
            "_downloaded_ts": downloaded_ts,
            "_score_sort": score_percent if score_percent is not None else score_raw,
        })
    return rows


def normalize_downloaded_inventory_language_filter(value: Optional[str]) -> Set[str]:
    tokens: Set[str] = set()
    raw_value = str(value or "").strip()
    if not raw_value:
        return tokens
    for chunk in re.split(r"[,\s]+", raw_value):
        token = canonical_language(chunk) or str(chunk or "").strip().lower()
        if token:
            tokens.add(token)
    return tokens


def query_downloaded_subtitle_inventory(
    *,
    rows: Sequence[Dict[str, Any]],
    limit: int,
    offset: int,
    query: Optional[str],
    language: Optional[str],
    provider: Optional[str],
    media_type: str,
    max_age_hours: Optional[int],
    sort: str,
    status: str = "all",
    checked_at: Optional[str] = None,
) -> Dict[str, Any]:
    type_counts = {
        "all": 0,
        "movie": 0,
        "episode": 0,
        "video": 0,
    }
    for row in rows:
        type_counts["all"] += 1
        row_type = str(row.get("media_type") or "").strip().lower()
        if row_type in {"movie", "episode"}:
            type_counts[row_type] += 1
        else:
            type_counts["video"] += 1

    language_tokens = normalize_downloaded_inventory_language_filter(language)
    provider_token = str(provider or "").strip().lower() or None
    query_tokens = tokenize_text_search(query)
    now_ts = time.time()

    prefiltered: List[Dict[str, Any]] = []
    for row in rows:
        if provider_token and str(row.get("provider") or "").strip().lower() != provider_token:
            continue
        if media_type != "all" and str(row.get("media_type") or "").strip().lower() != media_type:
            continue

        downloaded_ts = row.get("_downloaded_ts")
        if max_age_hours is not None:
            if downloaded_ts is None:
                continue
            if (now_ts - float(downloaded_ts)) > (max_age_hours * 3600):
                continue

        if query_tokens:
            searchable_parts = [
                str(row.get("media_display_name") or ""),
                str(row.get("media_path") or ""),
                str(row.get("subtitle_path") or ""),
                str(row.get("language") or ""),
                str(row.get("provider") or ""),
                str(row.get("subtitle_id") or ""),
                str(row.get("download_batch_id") or ""),
                str(row.get("download_mode") or ""),
                str(row.get("original_media_path") or ""),
                str(row.get("original_subtitle_path") or ""),
                " ".join(str(token) for token in (row.get("matches") or [])),
            ]
            searchable_text = " ".join(searchable_parts).lower()
            if not all(token in searchable_text for token in query_tokens):
                continue

        prefiltered.append(row)

    available_languages_source = [
        row for row in prefiltered
        if status == "all" or str(row.get("status") or "") == status
    ]
    available_languages = sorted({
        canonical_language(row.get("language"))
        or str(row.get("language") or "").strip().lower()
        or "und"
        for row in available_languages_source
    })

    filtered_by_facets: List[Dict[str, Any]] = []
    for row in prefiltered:
        row_language = (
            canonical_language(row.get("language"))
            or str(row.get("language") or "").strip().lower()
            or "und"
        )
        if language_tokens and row_language not in language_tokens:
            continue
        filtered_by_facets.append(row)

    status_counts = {key: 0 for key in ("all", "available", "missing", "source_unavailable", "needs_review")}
    status_counts["all"] = len(filtered_by_facets)
    for row in filtered_by_facets:
        row_status = str(row.get("status") or "missing")
        if row_status in status_counts:
            status_counts[row_status] += 1

    filtered = [
        row for row in filtered_by_facets
        if status == "all" or str(row.get("status") or "") == status
    ]

    if sort == "downloaded_new":
        filtered.sort(key=lambda item: (
            item.get("_downloaded_ts") is None,
            -float(item.get("_downloaded_ts") or 0.0),
            str(item.get("media_display_name") or "").lower(),
            str(item.get("subtitle_path") or "").lower(),
            str(item.get("record_id") or ""),
        ))
    elif sort == "downloaded_old":
        filtered.sort(key=lambda item: (
            item.get("_downloaded_ts") is None,
            float(item.get("_downloaded_ts") or 0.0),
            str(item.get("media_display_name") or "").lower(),
            str(item.get("subtitle_path") or "").lower(),
            str(item.get("record_id") or ""),
        ))
    elif sort == "score_desc":
        filtered.sort(key=lambda item: (
            item.get("_score_sort") is None,
            -float(item.get("_score_sort") or 0.0),
            item.get("_downloaded_ts") is None,
            -float(item.get("_downloaded_ts") or 0.0),
            str(item.get("media_display_name") or "").lower(),
            str(item.get("record_id") or ""),
        ))
    elif sort == "score_asc":
        filtered.sort(key=lambda item: (
            item.get("_score_sort") is None,
            float(item.get("_score_sort") or 0.0),
            item.get("_downloaded_ts") is None,
            -float(item.get("_downloaded_ts") or 0.0),
            str(item.get("media_display_name") or "").lower(),
            str(item.get("record_id") or ""),
        ))
    elif sort == "media_name_desc":
        filtered.sort(key=lambda item: (
            item.get("_downloaded_ts") is None,
            -float(item.get("_downloaded_ts") or 0.0),
            str(item.get("subtitle_path") or "").lower(),
            str(item.get("record_id") or ""),
        ))
        filtered.sort(
            key=lambda item: str(item.get("media_display_name") or "").lower(),
            reverse=True,
        )
    else:
        filtered.sort(key=lambda item: (
            str(item.get("media_display_name") or "").lower(),
            item.get("_downloaded_ts") is None,
            -float(item.get("_downloaded_ts") or 0.0),
            str(item.get("subtitle_path") or "").lower(),
            str(item.get("record_id") or ""),
        ))

    total = len(filtered)
    page_items = filtered[offset: offset + limit]
    has_more = (offset + limit) < total

    items = [
        {
            key: value
            for key, value in item.items()
            if not str(key).startswith("_")
        }
        for item in page_items
    ]
    return {
        "items": items,
        "available_languages": available_languages,
        "type_counts": type_counts,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "status_counts": status_counts,
        "checked_at": checked_at or datetime.now().astimezone().isoformat(),
    }


def build_subtitle_inventory(
    media: Dict[str, Any],
    subtitle_provenance: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    provenance_map = subtitle_provenance if isinstance(subtitle_provenance, dict) else {}
    inventory: List[Dict[str, Any]] = []
    represented_languages: Set[str] = set()
    synthetic_embedded_languages: Set[str] = set()
    synthetic_detected_languages: Set[str] = set()

    def resolve_language_token(value: Any) -> str:
        return canonical_language(value) or str(value or "").strip().lower() or "und"

    def append_synthetic_row(language: str, source: str, track=None) -> None:
        inventory.append({
            "track": track,
            "language": language,
            "raw_language": None,
            "source": source,
            "path": None,
            "subtitle_exists": None,
            "modified_time": None,
            "size": None,
            "detected_by_normalization": False,
            "normalized_lang": None,
            "normalized_language_name": None,
            "normalized_flags": [],
            "rename_preview_path": None,
            "needs_manual_language_assignment": False,
            "provider": None,
            "score_raw": None,
            "score_percent": None,
            "matches": [],
            "subtitle_id": None,
            "downloaded_at": None,
            "download_mode": None,
            "download_batch_id": None,
            "bad_sync": False,
        })

    subtitles = media.get("subtitles") or []
    if isinstance(subtitles, list):
        for subtitle in subtitles:
            if not isinstance(subtitle, dict):
                continue
            subtitle_path = str(subtitle.get("path") or "").strip()
            normalized_subtitle_path = normalize_fs_path(subtitle_path) if subtitle_path else ""
            provenance_entry = provenance_map.get(normalized_subtitle_path) if normalized_subtitle_path else None
            if not isinstance(provenance_entry, dict):
                provenance_entry = {}
            modified_time: Optional[float] = None
            size_value: Optional[int] = None
            subtitle_exists: Optional[bool] = None
            if subtitle_path:
                try:
                    subtitle_exists = bool(os.path.isfile(subtitle_path))
                except Exception:
                    subtitle_exists = False
            if subtitle_exists:
                try:
                    modified_time = float(os.path.getmtime(subtitle_path))
                except Exception:
                    modified_time = None
                try:
                    size_value = int(os.path.getsize(subtitle_path))
                except Exception:
                    size_value = None
            language_token = resolve_language_token(subtitle.get("language"))
            represented_languages.add(language_token)
            inventory.append({
                "language": language_token,
                "raw_language": canonical_language(subtitle.get("raw_language")) or str(subtitle.get("raw_language") or "").strip().lower() or None,
                "source": str(subtitle.get("source") or "local").strip().lower() or "local",
                "path": subtitle_path or None,
                "subtitle_exists": subtitle_exists,
                "modified_time": modified_time,
                "size": size_value,
                "detected_by_normalization": bool(subtitle.get("detected_by_normalization", False)),
                "normalized_lang": canonical_language(subtitle.get("normalized_lang")) or str(subtitle.get("normalized_lang") or "").strip().lower() or None,
                "normalized_language_name": str(subtitle.get("normalized_language_name") or "").strip() or None,
                "normalized_flags": [
                    str(flag).strip().lower()
                    for flag in (subtitle.get("normalized_flags") or [])
                    if str(flag).strip()
                ],
                "rename_preview_path": str(subtitle.get("rename_preview_path") or "").strip() or None,
                "needs_manual_language_assignment": bool(subtitle.get("needs_manual_language_assignment", False)),
                "provider": str(provenance_entry.get("provider") or "").strip().lower() or None,
                "score_raw": provenance_entry.get("score_raw"),
                "score_percent": provenance_entry.get("score_percent"),
                "matches": list(provenance_entry.get("matches") or []),
                "subtitle_id": str(provenance_entry.get("subtitle_id") or "").strip() or None,
                "downloaded_at": str(provenance_entry.get("downloaded_at") or "").strip() or None,
                "download_mode": str(provenance_entry.get("mode") or "").strip().lower() or None,
                "download_batch_id": str(provenance_entry.get("batch_id") or "").strip() or None,
                "bad_sync": bool(subtitle.get("bad_sync", False)),
            })

    for track in media.get("embedded_subtitle_tracks") or []:
        if not isinstance(track, dict):
            continue
        lang = resolve_language_token(track.get("language"))
        represented_languages.add(lang)
        synthetic_embedded_languages.add(lang)
        append_synthetic_row(lang, "embedded", track)

    embedded_languages = media.get("embedded_subtitle_languages") or []
    if isinstance(embedded_languages, list):
        for raw_lang in embedded_languages:
            lang = resolve_language_token(raw_lang)
            if lang in synthetic_embedded_languages:
                continue
            synthetic_embedded_languages.add(lang)
            represented_languages.add(lang)
            append_synthetic_row(lang, "embedded")

    detected_languages = media.get("subtitle_languages") or []
    if isinstance(detected_languages, list):
        for raw_lang in detected_languages:
            lang = resolve_language_token(raw_lang)
            if lang in synthetic_detected_languages or lang in represented_languages:
                continue
            synthetic_detected_languages.add(lang)
            represented_languages.add(lang)
            append_synthetic_row(lang, "detected")

    inventory.sort(
        key=lambda item: (
            str(item.get("source") or ""),
            str(item.get("language") or ""),
            str(item.get("path") or ""),
        )
    )
    return inventory


def build_automation_backoff_payload(
    path_value: str,
    desired_languages: Sequence[str],
    media: Optional[Dict[str, Any]] = None,
    retry_eligibility: Optional[Dict[str, Any]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    normalized_path = normalize_fs_path(path_value)
    item = (
        _get_retry_item_for_media_readonly(media)
        if isinstance(media, dict)
        else _get_retry_item_for_path_readonly(normalized_path)
    ) or {}
    languages_payload = item.get("languages") if isinstance(item.get("languages"), dict) else {}
    last_download = dict(item.get("last_download")) if isinstance(item.get("last_download"), dict) else None
    subtitle_provenance_payload = item.get("subtitle_provenance") if isinstance(item.get("subtitle_provenance"), dict) else {}
    subtitle_provenance = {
        normalize_fs_path(str(subtitle_path or "")): normalize_subtitle_provenance_entry(provenance)
        for subtitle_path, provenance in subtitle_provenance_payload.items()
        if normalize_fs_path(str(subtitle_path or ""))
    }

    desired = normalize_requested_languages(desired_languages)
    language_tokens = sorted(set(desired) | set(normalize_requested_languages(languages_payload.keys())))
    projected_retired = {
        str(language).strip().lower()
        for language in (retry_eligibility or {}).get("retired_languages", [])
        if str(language).strip()
    }
    payload: Dict[str, Any] = {}
    for token in language_tokens:
        normalized = normalize_retry_language_entry(languages_payload.get(token))
        is_projected_retired = token in projected_retired
        payload[token] = {
            "attempt_count": int(normalized.get("attempt_count", 0) or 0),
            "last_attempt_at": normalized.get("last_attempt_at"),
            "next_eligible_at": to_iso_from_unix_ts(normalized.get("next_eligible_at", 0.0)),
            "last_result": str(normalized.get("last_result") or ""),
            "retired_at": normalized.get("retired_at"),
            "retire_reason": normalized.get("retire_reason")
            or ("min_age_and_attempts" if is_projected_retired else None),
            "first_seen_at": item.get("first_seen_at"),
            "last_seen_at": item.get("last_seen_at"),
            "known_age_days": round(get_item_known_age_days(item, now_ts=now_ts) or 0.0, 3)
            if item.get("first_seen_at")
            else None,
            "identity_key": item.get("identity_key"),
        }
    return payload, last_download, subtitle_provenance


def build_next_auto_attempt_payload(
    *,
    media: Dict[str, Any],
    settings: AppSettings,
    age_policy: Dict[str, Any],
    automation_backoff: Dict[str, Any],
    retry_eligibility: Optional[Dict[str, Any]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    next_runs = extract_next_run_times("automation_download_", limit=1)
    next_scheduler_run = str(next_runs[0]).strip() if next_runs else None
    next_scheduler_ts = to_unix_ts_from_iso(next_scheduler_run)
    requested_languages = normalize_requested_languages(settings.languages)
    current_ts = float(now_ts if now_ts is not None else time.time())

    if retry_eligibility is None:
        present_languages = media_languages_set(media, settings.subtitle_coverage)
        missing_languages = [lang for lang in requested_languages if not has_language(present_languages, lang)]
        if isinstance(automation_backoff, dict) and automation_backoff:
            retry_states: Dict[str, Dict[str, Any]] = {}
            first_seen_at: Optional[str] = None
            for language in requested_languages:
                raw_state = automation_backoff.get(language)
                if not isinstance(raw_state, dict):
                    retry_states[language] = {}
                    continue
                state = dict(raw_state)
                state["next_eligible_at"] = (
                    to_unix_ts_from_iso(state.get("next_eligible_at")) or 0.0
                )
                retry_states[language] = state
                if first_seen_at is None and state.get("first_seen_at"):
                    first_seen_at = str(state["first_seen_at"])
            retry_eligibility = automation_retry_coordinator.evaluate(
                retry_states,
                item={"first_seen_at": first_seen_at},
                settings=settings,
                now_ts=current_ts,
                backoff_enabled=bool(getattr(settings, "automation_download_backoff_enabled", True)),
            )
        else:
            projected = _evaluate_download_eligibility(
                media=media,
                settings=settings,
                requested=requested_languages,
                now_ts=current_ts,
                backoff_enabled=bool(getattr(settings, "automation_download_backoff_enabled", True)),
                replace_if_better_score=bool(getattr(settings, "automation_replace_if_better_score", True)),
                upgrade_until_score_percent=int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0),
            ) or {}
            retry_eligibility = projected.get("_retry_eligibility") or {}
            missing_languages = list(projected.get("missing_languages") or [])
            if projected.get("age_policy"):
                age_policy = dict(projected["age_policy"])
    else:
        present_languages = media_languages_set(media, settings.subtitle_coverage)
        missing_languages = [lang for lang in requested_languages if not has_language(present_languages, lang)]

    eligibility = retry_eligibility or {}
    eligible_languages = {
        str(language).strip().lower()
        for language in eligibility.get("eligible_languages", [])
        if str(language).strip()
    }
    blocked_languages = {
        str(language).strip().lower(): float(timestamp)
        for language, timestamp in (eligibility.get("blocked_languages") or {}).items()
        if str(language).strip()
    }
    retired_languages = {
        str(language).strip().lower()
        for language in eligibility.get("retired_languages", [])
        if str(language).strip()
    }
    missing_set = set(missing_languages)
    missing_eligible_languages = missing_set & eligible_languages
    missing_blocked_languages = {
        language: timestamp
        for language, timestamp in blocked_languages.items()
        if language in missing_set
    }
    missing_retired_languages = sorted(missing_set & retired_languages)

    earliest_eligible_ts: Optional[float] = None
    if missing_languages:
        if missing_eligible_languages:
            earliest_eligible_ts = current_ts
        elif missing_blocked_languages:
            earliest_eligible_ts = min(missing_blocked_languages.values())

    reason = "Eligible on next automation run"
    next_attempt_ts: Optional[float] = None
    if not settings.automation_download_enabled:
        reason = "Automation download is disabled"
    elif not settings.subtitle_coverage.external_text:
        reason = "External text subtitles are excluded in Subtitle Handling"
    elif not missing_languages:
        reason = "No missing desired subtitle languages"
    elif len(missing_retired_languages) == len(missing_languages):
        reason = "Retired after automation lifecycle limits"
    elif not bool(age_policy.get("within_release_age_limit", True)):
        reason = "Blocked by max release age policy"
    elif next_scheduler_ts is None:
        reason = "No scheduler run is currently configured"
    else:
        eligible_ts = earliest_eligible_ts if earliest_eligible_ts is not None else current_ts
        next_attempt_ts = max(float(next_scheduler_ts), float(eligible_ts))
        if settings.automation_download_backoff_enabled and not missing_eligible_languages and eligible_ts > current_ts:
            reason = "Backoff delay active for missing language retries"

    return {
        "missing_languages": missing_languages,
        "retired_languages": missing_retired_languages,
        "next_scheduler_run": next_scheduler_run,
        "next_eligible_at": to_iso_from_unix_ts(earliest_eligible_ts) if earliest_eligible_ts is not None else None,
        "next_attempt_at": to_iso_from_unix_ts(next_attempt_ts) if next_attempt_ts is not None else None,
        "reason": reason,
    }


_LIVE_RETRY_ITEM = object()


def _collect_upgrade_candidate_languages(
    *,
    media: Dict[str, Any],
    path: str,
    requested: Sequence[str],
    present_languages: Set[str],
    replace_if_better_score: bool,
    upgrade_until_score_percent: int,
    retry_item: Any = _LIVE_RETRY_ITEM,
    language_policies=None,
    rules=CoverageRules(),
) -> List[str]:
    if not replace_if_better_score:
        return []

    requested_set = set(requested)
    upgrade_threshold = max(0, min(100, int(upgrade_until_score_percent or 0)))
    item = _get_retry_item_for_media_readonly(media) if retry_item is _LIVE_RETRY_ITEM else retry_item
    subtitle_provenance: Dict[str, Dict[str, Any]] = {}
    if isinstance(item, dict):
        raw_provenance = item.get("subtitle_provenance")
        if isinstance(raw_provenance, dict):
            subtitle_provenance = {
                normalize_fs_path(str(subtitle_path or "")): normalize_subtitle_provenance_entry(value)
                for subtitle_path, value in raw_provenance.items()
                if normalize_fs_path(str(subtitle_path or ""))
            }

    upgrade_candidates: List[str] = []
    for subtitle in (media.get("subtitles") or []):
        if not isinstance(subtitle, dict):
            continue
        source = str(subtitle.get("source") or "local").strip().lower()
        if source == "subdir" or external_coverage(subtitle, rules).status != "covered":
            continue
        subtitle_path = normalize_fs_path(str(subtitle.get("path") or "").strip())
        if not subtitle_path:
            continue
        provenance = subtitle_provenance.get(subtitle_path)
        if not isinstance(provenance, dict):
            continue
        try:
            existing_score = float(provenance.get("score_raw"))
        except (TypeError, ValueError):
            existing_score = None
        if existing_score is None:
            continue
        try:
            existing_score_percent = float(provenance.get("score_percent"))
        except (TypeError, ValueError):
            existing_score_percent = None
        lang = canonical_language(subtitle.get("language"))
        override = getattr((language_policies or {}).get(lang), "upgrade_until_score_percent", None)
        threshold = upgrade_threshold if override is None else override
        if existing_score_percent is not None and existing_score_percent >= threshold:
            continue
        if not lang or lang not in requested_set:
            continue
        if not has_language(present_languages, lang):
            continue
        if lang not in upgrade_candidates:
            upgrade_candidates.append(lang)

    return upgrade_candidates


def _evaluate_download_eligibility(
    *,
    media: Dict[str, Any],
    settings: AppSettings,
    requested: Sequence[str],
    now_ts: float,
    backoff_enabled: bool,
    replace_if_better_score: bool,
    upgrade_until_score_percent: int,
    retry_item: Any = _LIVE_RETRY_ITEM,
) -> Optional[Dict[str, Any]]:
    """Build a pure retry/age eligibility projection for one media item."""
    # Downloaded sidecars could never satisfy an embedded-only policy.
    if not settings.subtitle_coverage.external_text:
        return None
    path = str(media.get("path") or "").strip()
    if not path:
        return None

    present_languages = media_languages_set(media, settings.subtitle_coverage)
    recovery = bad_sync_targets(media, requested, settings.subtitle_coverage)
    # Only the health queue can authorize an exact repair. Never let a
    # coverage change turn a protected sidecar into an ordinary upgrade.
    protected = {health_checks.language_key(s.get("language") or "") for s in media.get("subtitles") or []
                 if s.get("health_problem") and not s.get("bad_sync")}
    missing = [lang for lang in requested if not has_language(present_languages, lang)
               and not has_language(protected, lang)
               and (replace_if_better_score or lang not in recovery)]
    upgrade_candidates = _collect_upgrade_candidate_languages(
        media=media,
        path=path,
        requested=requested,
        present_languages=present_languages,
        replace_if_better_score=replace_if_better_score,
        upgrade_until_score_percent=upgrade_until_score_percent,
        retry_item=retry_item,
        language_policies=getattr(settings, "language_policies", {}),
        rules=settings.subtitle_coverage,
    )

    missing_set = set(missing)
    upgrade_set = set(upgrade_candidates)
    if missing:
        queue_domain = "missing_backlog"
    elif upgrade_candidates:
        queue_domain = "upgrade_candidates"
    else:
        queue_domain = ""

    target_languages = [lang for lang in requested if lang in missing_set or lang in upgrade_set]
    if not target_languages:
        return None

    lifecycle_value = _get_retry_item_for_media_readonly(media) if retry_item is _LIVE_RETRY_ITEM else retry_item
    lifecycle_item = lifecycle_value if isinstance(lifecycle_value, dict) else {}
    languages_payload = lifecycle_item.get("languages") if isinstance(lifecycle_item.get("languages"), dict) else {}
    language_states = {
        lang: normalize_retry_language_entry(languages_payload.get(lang))
        for lang in target_languages
    }
    age_policy = compute_media_age_policy(media, settings, now_ts=now_ts)
    retry_eligibility = automation_retry_coordinator.evaluate(
        language_states,
        item=lifecycle_item,
        settings=settings,
        now_ts=now_ts,
        backoff_enabled=backoff_enabled,
    )
    eligible_languages = list(retry_eligibility.get("eligible_languages") or [])
    blocked_languages = dict(retry_eligibility.get("blocked_languages") or {})
    retired_languages = list(retry_eligibility.get("retired_languages") or [])
    eligibility_bucket = str(retry_eligibility.get("eligibility_bucket") or "none")

    if not bool(age_policy.get("within_release_age_limit", True)):
        if eligibility_bucket != "retired":
            eligibility_bucket = "blocked_age"
        eligible_languages = []
        blocked_languages = {}
    elif eligibility_bucket == "none":
        return None

    return {
        "path": path,
        "queue_domain": queue_domain,
        "missing_languages": missing,
        "upgrade_languages": upgrade_candidates,
        "target_languages": target_languages,
        "recovery_targets": recovery,
        "eligible_languages": eligible_languages,
        "blocked_languages": blocked_languages,
        "retired_languages": retired_languages,
        "age_policy": age_policy,
        "eligibility_bucket": eligibility_bucket,
        "_retry_eligibility": retry_eligibility,
    }


def _build_download_queue_record(
    *,
    media: Dict[str, Any],
    settings: AppSettings,
    requested: Sequence[str],
    now_ts: float,
    backoff_enabled: bool,
    replace_if_better_score: bool,
    upgrade_until_score_percent: int,
    retry_item: Any = _LIVE_RETRY_ITEM,
    ignored_paths: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    path = str(media.get("path") or "").strip()
    if not path:
        return None
    if ignored_paths is None:
        if ignored_manager.is_ignored(path):
            return None
    elif normalize_fs_path(path) in ignored_paths:
        return None
    evaluation = _evaluate_download_eligibility(
        media=media,
        settings=settings,
        requested=requested,
        now_ts=now_ts,
        backoff_enabled=backoff_enabled,
        replace_if_better_score=replace_if_better_score,
        upgrade_until_score_percent=upgrade_until_score_percent,
        retry_item=retry_item,
    )
    if evaluation is None:
        return None
    evaluation.pop("_retry_eligibility", None)
    return evaluation


def _collect_download_queue_records(
    settings: AppSettings,
    *,
    media_items: Optional[Sequence[Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
    retry_items: Optional[Mapping[str, Dict[str, Any]]] = None,
    ignored_paths: Optional[Set[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    requested = normalize_requested_languages(settings.languages)
    if not requested:
        return [], requested

    current_ts = float(now_ts if now_ts is not None else time.time())
    backoff_enabled = bool(getattr(settings, "automation_download_backoff_enabled", True))
    replace_if_better_score = bool(getattr(settings, "automation_replace_if_better_score", True))
    upgrade_until_score_percent = int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0)
    records: List[Dict[str, Any]] = []
    source_items = media_items if media_items is not None else library_manager.get_all()
    for raw_media in source_items:
        if not isinstance(raw_media, dict):
            continue
        if retry_items is None:
            retry_item = _get_retry_item_for_media_readonly(raw_media)
            row_ignored_paths = ignored_paths
        else:
            path_key = normalize_fs_path(str(raw_media.get("path") or ""))
            retry_item = retry_items.get(path_key)
            row_ignored_paths = ignored_paths if ignored_paths is not None else set()
        envelope = retry_item.get("search_overrides") if isinstance(retry_item, dict) else None
        media = project_effective_media(raw_media, envelope) if envelope else raw_media
        record = _build_download_queue_record(
            media=media,
            settings=settings,
            requested=requested,
            now_ts=current_ts,
            backoff_enabled=backoff_enabled,
            replace_if_better_score=replace_if_better_score,
            upgrade_until_score_percent=upgrade_until_score_percent,
            retry_item=retry_item,
            ignored_paths=row_ignored_paths,
        )
        if record:
            records.append(record)

    return records, requested


def _worklist_last_download_payload(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    requested = normalize_requested_languages(value.get("requested_languages") or value.get("languages") or [])
    downloaded = normalize_requested_languages(value.get("downloaded_languages") or value.get("languages") or [])
    status = str(value.get("status") or value.get("result") or "").strip().lower()
    if status not in {"success", "partial", "missing", "failed", "timeout", "no_result", "skipped", ""}:
        status = "failed"
    return {
        "timestamp": str(value.get("timestamp") or value.get("downloaded_at") or "").strip() or None,
        "mode": str(value.get("mode") or value.get("download_mode") or "").strip().lower() or None,
        "requested_languages": requested,
        "downloaded_languages": downloaded,
        "status": status,
    }


def _worklist_timestamp(value: Any) -> Optional[float]:
    return to_unix_ts_from_iso(value)


def _worklist_cooldowns(settings: AppSettings, now_ts: float) -> List[Dict[str, Any]]:
    selected = set(normalize_provider_tokens(getattr(settings, "providers", []) or [])) - RETIRED_PROVIDERS
    entries: List[Dict[str, Any]] = []
    with provider_runtime_lock:
        runtime_providers = provider_runtime_state.get("providers") or {}
        for token in sorted(selected):
            raw = runtime_providers.get(token)
            if not isinstance(raw, dict):
                continue
            try:
                cooldown_until_ts = float(raw.get("cooldown_until", 0.0) or 0.0)
            except (TypeError, ValueError):
                cooldown_until_ts = 0.0
            remaining = int(max(0, round(cooldown_until_ts - now_ts)))
            if remaining <= 0:
                continue
            diagnostics = raw.get("diagnostics") if isinstance(raw.get("diagnostics"), dict) else {}
            reason = shorten_error_text(
                diagnostics.get("last_error") or raw.get("last_error") or raw.get("last_error_kind")
            ) or None
            entries.append({
                "provider": token,
                "cooldown_until": to_iso_from_unix_ts(cooldown_until_ts),
                "remaining_seconds": remaining,
                "cooldown_reason": reason,
            })
    return entries


def _worklist_projection_rows(
    settings: AppSettings,
    media_items: Sequence[Dict[str, Any]],
    *,
    now_ts: Optional[float] = None,
    include_upgrades: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], float]:
    """Build target rows, their media, and the next time a status can change."""
    current_ts = float(now_ts if now_ts is not None else time.time())
    # Release-age gates advance at the local year boundary.
    deadline = datetime(datetime.fromtimestamp(current_ts).year + 1, 1, 1).timestamp()
    desired = normalize_requested_languages(settings.languages)
    rows: List[Dict[str, Any]] = []
    media_by_target: Dict[str, Dict[str, Any]] = {}
    for raw_media in media_items:
        if not isinstance(raw_media, dict):
            continue
        path = str(raw_media.get("path") or "").strip()
        normalized_path = normalize_fs_path(path)
        if not path or not normalized_path or ignored_manager.is_ignored(path):
            continue
        # A worklist only needs the effective identity, not edit tokens or
        # the full metadata editor payload. Read retry and override data once.
        lifecycle_item = _get_retry_item_for_media_readonly(raw_media) or {}
        override = normalize_search_override_envelope(lifecycle_item.get("search_overrides"))
        has_override = bool(override and override.get("values") is not None)
        media = project_effective_media(raw_media, override) if has_override else raw_media
        evaluation = _evaluate_download_eligibility(
            media=media,
            settings=settings,
            requested=desired,
            now_ts=current_ts,
            retry_item=lifecycle_item,
            backoff_enabled=bool(getattr(settings, "automation_download_backoff_enabled", True)),
            replace_if_better_score=bool(getattr(settings, "automation_replace_if_better_score", True)),
            upgrade_until_score_percent=int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0),
        )
        if not evaluation:
            continue
        missing_set = set(normalize_requested_languages(evaluation.get("missing_languages") or []))
        upgrade_set = set(normalize_requested_languages(evaluation.get("upgrade_languages") or []))
        languages_payload = lifecycle_item.get("languages") if isinstance(lifecycle_item.get("languages"), dict) else {}
        retry_eligibility = evaluation.get("_retry_eligibility") or {}
        blocked = {
            canonical_language(lang) or str(lang).strip().lower(): float(deadline)
            for lang, deadline in (retry_eligibility.get("blocked_languages") or {}).items()
            if str(lang).strip()
        }
        retired = set(normalize_requested_languages(retry_eligibility.get("retired_languages") or []))
        if blocked:
            deadline = min(deadline, min(blocked.values()))
        if languages_payload:
            retirement = get_policy_next_retry_retirement_at(
                item=lifecycle_item,
                language_states={lang: languages_payload.get(lang) for lang in missing_set | upgrade_set},
                settings=settings,
                now_ts=current_ts,
            )
            if retirement is not None:
                deadline = min(deadline, retirement)
        age_policy = dict(evaluation.get("age_policy") or {})
        last_download = _worklist_last_download_payload(lifecycle_item.get("last_download"))
        display_name = str(media.get("display_name") or media.get("name") or "").strip() or humanize_media_label(path)
        media_type = normalize_downloaded_inventory_media_type_value(media.get("type"))
        candidate_kinds = (("missing", missing_set), ("upgrade", upgrade_set if include_upgrades else set()))
        evidence = evaluate_coverage(media, settings.subtitle_coverage) if missing_set else {}
        for kind, language_set in candidate_kinds:
            for language in desired:
                if language not in language_set:
                    continue
                state = normalize_retry_language_entry(languages_payload.get(language))
                if language in retired:
                    row_status, status_reason, next_ts = "retired", "retry_retired", None
                elif not bool(age_policy.get("within_release_age_limit", True)):
                    row_status, status_reason, next_ts = "blocked_age", "release_age_limit", None
                elif language in blocked and bool(getattr(settings, "automation_download_backoff_enabled", True)):
                    row_status, status_reason, next_ts = "blocked_backoff", "retry_backoff", blocked[language]
                else:
                    row_status, status_reason, next_ts = "eligible", "eligible_now", current_ts
                retry_last = state.get("last_attempt_at")
                retry_last_ts = _worklist_timestamp(retry_last)
                download_last = last_download.get("timestamp") if last_download else None
                download_last_ts = _worklist_timestamp(download_last)
                requested_for_download = set(last_download.get("requested_languages") or []) if last_download else set()
                if download_last_ts is not None and language not in requested_for_download:
                    download_last_ts = None
                    download_last = None
                if retry_last_ts is None and download_last_ts is None:
                    last_attempt_at, last_attempt_source, last_attempt_ts = None, None, None
                elif (retry_last_ts or 0.0) >= (download_last_ts or 0.0):
                    last_attempt_at, last_attempt_source, last_attempt_ts = retry_last, "retry", retry_last_ts
                else:
                    last_attempt_at, last_attempt_source, last_attempt_ts = download_last, "last_download", download_last_ts
                retired_at = state.get("retired_at")
                retirement_projected = language in retired and not retired_at
                finding = evidence.get(language_key(language))
                reason = finding.reason if finding else "missing_required_language"
                if kind == "upgrade":
                    reason = "below_upgrade_threshold"
                    qualifying_known_below = False
                    qualifying_unknown_percent = False
                    policy = getattr(settings, "language_policies", {}).get(language)
                    upgrade_threshold = getattr(policy, "upgrade_until_score_percent", None)
                    if upgrade_threshold is None:
                        upgrade_threshold = int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0)
                    for subtitle in media.get("subtitles") or []:
                        if not isinstance(subtitle, dict) or canonical_language(subtitle.get("language")) != language:
                            continue
                        if str(subtitle.get("source") or "local").strip().lower() == "subdir":
                            continue
                        if external_coverage(subtitle, settings.subtitle_coverage).status != "covered":
                            continue
                        provenance_map = lifecycle_item.get("subtitle_provenance") if isinstance(lifecycle_item.get("subtitle_provenance"), dict) else {}
                        provenance = provenance_map.get(normalize_fs_path(str(subtitle.get("path") or "")))
                        if not isinstance(provenance, dict):
                            continue
                        try:
                            float(provenance.get("score_raw"))
                        except (TypeError, ValueError):
                            continue
                        try:
                            score_percent = float(provenance.get("score_percent"))
                        except (TypeError, ValueError):
                            qualifying_unknown_percent = True
                        else:
                            if score_percent < upgrade_threshold:
                                qualifying_known_below = True
                    if qualifying_known_below:
                        reason = "below_upgrade_threshold"
                    elif qualifying_unknown_percent:
                        reason = "upgrade_score_percent_unknown"
                recovery = evaluation["recovery_targets"].get(language)
                identity = json.dumps([language, recovery], sort_keys=True) if recovery else language
                target_id = worklist_target_id(normalized_path, identity)
                row = {
                    "target_id": target_id,
                    "recovery_path": recovery["path"] if recovery else None,
                    "media_path": path,
                    "media_display_name": display_name,
                    "media_type": media_type,
                    "language": language,
                    "kind": kind,
                    "reason": reason,
                    "status": row_status,
                    "status_reason": status_reason,
                    "can_download": row_status == "eligible",
                    "has_search_override": has_override,
                    "last_attempt_at": last_attempt_at,
                    "last_attempt_source": last_attempt_source,
                    "next_eligible_at": to_iso_from_unix_ts(next_ts),
                    "retry": {
                        "attempt_count": int(state.get("attempt_count", 0) or 0),
                        "last_attempt_at": state.get("last_attempt_at"),
                        "last_result": str(state.get("last_result") or ""),
                        "next_eligible_at": to_iso_from_unix_ts(state.get("next_eligible_at", 0.0)),
                        "retired": bool(retired_at or retirement_projected),
                        "retired_at": retired_at,
                        "retire_reason": state.get("retire_reason") or ("min_age_and_attempts" if retirement_projected else None),
                        "retirement_projected": retirement_projected,
                        "can_reset": bool(
                            int(state.get("attempt_count", 0) or 0)
                            or float(state.get("next_eligible_at", 0.0) or 0.0)
                            or str(state.get("last_result") or "")
                            or state.get("retired_at")
                            or state.get("retire_reason")
                        ),
                    },
                    "age_policy": age_policy,
                    "current_subtitles": [],
                    "last_download": last_download,
                    "_normalized_media_path": normalized_path,
                    "_next_eligible_ts": next_ts,
                    "_last_attempt_ts": last_attempt_ts,
                }
                rows.append(row)
                media_by_target[target_id] = media
    return rows, media_by_target, deadline


@dataclass(frozen=True)
class _WorklistSnapshot:
    revisions: Dict[str, int]
    built_at: float
    deadline: float
    rows: List[Dict[str, Any]]
    media_by_target: Dict[str, Dict[str, Any]]


_worklist_cache: Optional[_WorklistSnapshot] = None
_worklist_cache_lock = threading.Lock()


def _read_worklist_snapshot() -> Tuple[AppSettings, _WorklistSnapshot, float]:
    """Share one projection across GET filters and pages. Mutations never use it."""
    global _worklist_cache
    # Serialize cold builds only among worklist readers. No source writer
    # takes this lock. Discard a build for reuse if inputs moved during it.
    with _worklist_cache_lock:
        revisions = _dashboard_summary_source_revisions()
        settings = settings_manager.get()
        now = time.time()
        if (
            _worklist_cache is not None
            and _worklist_cache.revisions == revisions
            and _worklist_cache.built_at <= now < _worklist_cache.deadline
            and revisions == _dashboard_summary_source_revisions()
        ):
            return settings, _worklist_cache, now
        _worklist_cache = None
        rows, media, deadline = _worklist_projection_rows(settings, library_manager.get_all(), now_ts=now)
        snapshot = _WorklistSnapshot(revisions, now, deadline, rows, media)
        if revisions == _dashboard_summary_source_revisions():
            _worklist_cache = snapshot
        return settings, snapshot, now


def _collect_download_candidates(
    settings: AppSettings,
    *,
    media_items: Optional[Sequence[Dict[str, Any]]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    queue_records, requested = _collect_download_queue_records(
        settings,
        media_items=media_items,
        now_ts=now_ts,
    )
    candidates = [
        record
        for record in queue_records
        if str(record.get("eligibility_bucket") or "") == "eligible"
    ]
    return candidates, requested


def _apply_download_retry_lifecycle(
    *,
    queue_records: Sequence[Dict[str, Any]],
    media_items: Sequence[Dict[str, Any]],
    settings: AppSettings,
    now_ts: float,
) -> int:
    """Apply retry entry creation and retirement for an explicit download run."""
    media_by_path = {
        normalize_fs_path(str(media.get("path") or "")): media
        for media in media_items
        if isinstance(media, dict) and str(media.get("path") or "").strip()
    }
    touched = 0
    changed = False

    def mark_changed() -> None:
        nonlocal changed
        changed = True

    with automation_retry_lock:
        for record in queue_records:
            path = str(record.get("path") or "").strip()
            media = media_by_path.get(normalize_fs_path(path))
            if not isinstance(media, dict):
                continue
            item = ensure_retry_item_for_media_locked(media, on_change=mark_changed)
            languages_payload = item.setdefault("languages", {})
            for language in record.get("target_languages") or []:
                token = canonical_language(language)
                if not token:
                    continue
                state = normalize_retry_language_entry(languages_payload.get(token))
                if maybe_retire_retry_language(
                    item=item,
                    language_state=state,
                    settings=settings,
                    now_ts=now_ts,
                ):
                    languages_payload[token] = state
                    touched += 1
        if changed or touched:
            save_automation_retry_state_locked()
    return touched


def build_automation_download_queue_summary(settings: AppSettings) -> Dict[str, Any]:
    queue_records, _ = _collect_download_queue_records(settings)
    return aggregate_automation_queue(queue_records)


def _dashboard_retry_snapshot() -> Dict[str, Dict[str, Any]]:
    with automation_retry_lock:
        items = automation_retry_state.get("items") or {}
        return copy.deepcopy(items) if isinstance(items, dict) else {}


def _dashboard_summary_source_revisions() -> Dict[str, int]:
    with automation_retry_lock:
        retry_revision = automation_retry_revision
    return {
        "settings": int(settings_manager.revision()),
        "library": int(library_manager.revision()),
        "ignored": int(ignored_manager.revision()),
        "automation_retry": int(retry_revision),
    }


def _dashboard_summary_deadline(
    settings: AppSettings,
    retry_items: Mapping[str, Dict[str, Any]],
    queue_records: Sequence[Dict[str, Any]],
    now_ts: float,
) -> float:
    """Reuse the exact targets and effective release years evaluated for this summary."""
    deadlines = []
    for record in queue_records:
        deadlines.extend(
            float(ts) for ts in record["blocked_languages"].values() if float(ts) > now_ts
        )
        targets = record["target_languages"]
        retry_item = retry_items.get(normalize_fs_path(record["path"]))
        if isinstance(retry_item, dict):
            languages = retry_item.get("languages") if isinstance(retry_item.get("languages"), dict) else {}
            retirement_ts = get_policy_next_retry_retirement_at(
                item=retry_item,
                language_states={language: languages.get(language) for language in targets},
                settings=settings,
                now_ts=now_ts,
            )
            if retirement_ts is not None:
                deadlines.append(retirement_ts)

        release_deadline = get_policy_next_release_age_transition_at(
            record["age_policy"]["release_year"],
            getattr(settings, "automation_download_release_max_age_years", 0),
            now_ts=now_ts,
        )
        if release_deadline is not None:
            deadlines.append(release_deadline)
    return min(deadlines) if deadlines else 0.0


def _build_dashboard_summary_payload(
    media_items: Sequence[Dict[str, Any]],
    settings: AppSettings,
    ignored_paths: Set[str],
    retry_items: Mapping[str, Dict[str, Any]],
    now_ts: float,
) -> Tuple[Dict[str, Any], float]:
    effective_items: List[Dict[str, Any]] = []
    for raw_media in media_items:
        path_key = normalize_fs_path(str(raw_media.get("path") or ""))
        if path_key in ignored_paths:
            continue
        retry_item = retry_items.get(path_key)
        envelope = retry_item.get("search_overrides") if isinstance(retry_item, dict) else None
        effective_items.append(project_effective_media(raw_media, envelope) if envelope else raw_media)

    queue_records, _ = _collect_download_queue_records(
        settings,
        media_items=media_items,
        now_ts=now_ts,
        retry_items=retry_items,
        ignored_paths=ignored_paths,
    )
    worklist_missing = sum(len(row["missing_languages"]) for row in queue_records)
    worklist_upgrade = sum(len(row["upgrade_languages"]) for row in queue_records)

    payload = {
        "generated_at": datetime.fromtimestamp(now_ts).astimezone().isoformat(),
        "library": aggregate_library_coverage(effective_items, settings.languages, settings.subtitle_coverage),
        "queue": aggregate_automation_queue(queue_records),
        "worklist": {
            "missing": worklist_missing,
            "upgrade": worklist_upgrade,
            "total": worklist_missing + worklist_upgrade,
        },
    }
    deadline = _dashboard_summary_deadline(settings, retry_items, queue_records, now_ts)
    return payload, deadline


def _dashboard_required_stores_available() -> bool:
    for manager in (settings_manager, library_manager, ignored_manager):
        available = getattr(manager, "is_available", None)
        if callable(available) and not available():
            return False
    with automation_retry_lock:
        return automation_retry_storage_error is None


def refresh_dashboard_summary_cache() -> bool:
    """Refresh the complete summary if inputs changed or a policy deadline passed."""
    if not _dashboard_required_stores_available():
        dashboard_summary_cache.set_storage_available(False)
        return False
    dashboard_summary_cache.set_storage_available(True)
    now_ts = time.time()
    if dashboard_summary_cache.should_refresh(_dashboard_summary_source_revisions(), now_ts):
        require_storage_ready("settings", "library", "ignored", "automation_retry")
        revisions = _dashboard_summary_source_revisions()
        change_serial = dashboard_summary_cache.change_serial()
        settings = settings_manager.get()
        media_items = library_manager.get_all()
        ignored_paths = {
            normalize_fs_path(path)
            for path in ignored_manager.get_all_paths()
            if normalize_fs_path(path)
        }
        retry_items = _dashboard_retry_snapshot()
        if revisions != _dashboard_summary_source_revisions():
            return False
        built_at = time.time()
        payload, next_deadline = _build_dashboard_summary_payload(
            media_items, settings, ignored_paths, retry_items, built_at
        )
        if revisions != _dashboard_summary_source_revisions():
            return False
        return dashboard_summary_cache.publish(
            payload,
            revisions,
            change_serial=change_serial,
            next_deadline=next_deadline,
        )
    return False


def refresh_dashboard_summary_job() -> None:
    try:
        refresh_dashboard_summary_cache()
    except Exception as exc:
        unavailable = isinstance(exc, StorageUnavailableError) or (
            isinstance(exc, HTTPException) and exc.status_code == 503
        )
        dashboard_summary_cache.record_failure(
            time.time(), retry_seconds=5.0, storage_unavailable=unavailable
        )
        log_storage.error(f"Dashboard summary refresh failed; keeping the last complete snapshot: {exc}")


def media_languages_set(media, rules, include_external=True) -> Set[str]:
    return present_languages(media or {}, rules, include_external=include_external)


def group_download_targets(
    paths: Sequence[str],
    requested_languages: Sequence[str],
    include_external_existing: bool,
    rules: CoverageRules = CoverageRules(),
) -> Tuple[Dict[Tuple[str, ...], List[str]], List[str], List[str]]:
    normalized_requested = normalize_requested_languages(requested_languages)

    grouped: Dict[Tuple[str, ...], List[str]] = {}
    skipped: List[str] = []

    for path in paths:
        media = library_manager.get_by_path(path)
        existing = media_languages_set(media, rules, include_external=include_external_existing)
        missing = tuple(lang for lang in normalized_requested if not has_language(existing, lang))
        if not missing:
            skipped.append(path)
            continue
        grouped.setdefault(missing, []).append(path)

    return grouped, skipped, normalized_requested


def merge_download_results(group_results: Sequence[Dict[str, Any]], skipped_paths: Sequence[str]) -> Dict[str, Any]:
    merged = {
        "success": True,
        "processed": 0,
        "successful": 0,
        "partial": 0,
        "failed": 0,
        "results": [],
        "timestamp": datetime.now().isoformat(),
        "skipped_embedded": len(skipped_paths),
        "skipped_paths": list(skipped_paths),
        "elapsed_seconds": 0.0,
        "provider_timing_summary": {},
        "timed_out_count": 0,
        "provider_skipped_cooldown_count": 0,
        "strategy_used": "balanced",
        "conflict_count": 0,
        "conflicted_target_paths": [],
        "requires_overwrite_confirmation": False,
        "conflicts": [],
        "conflict_resolution": None,
    }
    strategy_used = "balanced"
    conflicted_paths: Set[str] = set()
    for result in group_results:
        merged["processed"] += int(result.get("processed", 0))
        merged["successful"] += int(result.get("successful", 0))
        merged["partial"] += int(result.get("partial", 0))
        merged["failed"] += int(result.get("failed", 0))
        merged["results"].extend(result.get("results", []))
        merged["elapsed_seconds"] += float(result.get("elapsed_seconds", 0.0) or 0.0)
        merged["timed_out_count"] += int(result.get("timed_out_count", 0) or 0)
        merged["provider_skipped_cooldown_count"] += int(result.get("provider_skipped_cooldown_count", 0) or 0)
        merged["conflict_count"] += int(result.get("conflict_count", 0) or 0)
        for path in (result.get("conflicted_target_paths") or []):
            token = str(path or "").strip()
            if token:
                conflicted_paths.add(token)
        for conflict in (result.get("conflicts") or []):
            if isinstance(conflict, dict):
                merged["conflicts"].append(conflict)
        strategy_used = normalize_provider_strategy(result.get("strategy_used") or strategy_used)
        if not result.get("success", True):
            merged["success"] = False

    if skipped_paths:
        merged["message"] = f"Skipped {len(skipped_paths)} item(s) that already cover requested languages."

    merged["provider_timing_summary"] = merge_provider_timing_summaries(group_results)
    merged["strategy_used"] = strategy_used
    merged["conflicted_target_paths"] = sorted(conflicted_paths)

    return merged


def merge_provider_summaries(group_results: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, int]]:
    merged: Dict[str, Dict[str, int]] = {}
    for result in group_results:
        provider_summary = result.get("provider_summary") or {}
        if not isinstance(provider_summary, dict):
            continue
        for provider_name, counters in provider_summary.items():
            key = str(provider_name or "").strip().lower()
            if not key:
                continue
            target = merged.setdefault(
                key,
                {"attempted": 0, "downloaded": 0, "failed": 0, "no_result": 0},
            )
            if not isinstance(counters, dict):
                continue
            target["attempted"] += int(counters.get("attempted", 0) or 0)
            target["downloaded"] += int(counters.get("downloaded", 0) or 0)
            target["failed"] += int(counters.get("failed", 0) or 0)
            target["no_result"] += int(counters.get("no_result", 0) or 0)
    return merged


def merge_provider_timing_summaries(group_results: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for result in group_results:
        timing = result.get("provider_timing_summary") or {}
        if not isinstance(timing, dict):
            continue
        for provider_name, counters in timing.items():
            token = str(provider_name or "").strip().lower()
            if not token:
                continue
            target = merged.setdefault(
                token,
                {"attempted": 0, "timed_out": 0, "total_seconds": 0.0, "avg_seconds": 0.0},
            )
            if not isinstance(counters, dict):
                continue
            target["attempted"] += int(counters.get("attempted", 0) or 0)
            target["timed_out"] += int(counters.get("timed_out", 0) or 0)
            target["total_seconds"] += float(counters.get("total_seconds", 0.0) or 0.0)

    for token, counters in merged.items():
        attempted = int(counters.get("attempted", 0) or 0)
        total_seconds = float(counters.get("total_seconds", 0.0) or 0.0)
        counters["total_seconds"] = round(total_seconds, 3)
        counters["avg_seconds"] = round((total_seconds / attempted), 3) if attempted > 0 else 0.0
    return merged


def summarize_download_item(result_item: Dict[str, Any]) -> Dict[str, Any]:
    path = str(result_item.get("path") or "").strip()
    media_name = Path(path).name if path else "unknown"
    status = str(result_item.get("status") or ("success" if result_item.get("success") else "error")).strip().lower()
    downloaded_count = int(result_item.get("downloaded", 0) or 0)

    requested_tokens: List[str] = []
    for value in result_item.get("requested_languages") or []:
        token = str(value or "").strip().lower()
        if token:
            requested_tokens.append(token)

    language_tokens: List[str] = []
    for value in result_item.get("languages") or []:
        token = str(value or "").strip().lower()
        if token:
            language_tokens.append(token)
    if not language_tokens:
        for detail in result_item.get("details") or []:
            if not isinstance(detail, dict):
                continue
            token = str(detail.get("language") or "").strip().lower()
            if token:
                language_tokens.append(token)
    languages_joined = ",".join(sorted(set(language_tokens))) or "none"

    provider_tokens: List[str] = []
    for detail in result_item.get("details") or []:
        if not isinstance(detail, dict):
            continue
        token = str(detail.get("provider") or "").strip().lower()
        if token:
            provider_tokens.append(token)
    providers_joined = ",".join(sorted(set(provider_tokens))) or "unknown"

    missing_tokens: List[str] = []
    for value in result_item.get("missing_languages") or []:
        token = str(value or "").strip().lower()
        if token:
            missing_tokens.append(token)

    requested_set = sorted(set(requested_tokens))
    downloaded_set = sorted(set(language_tokens))
    if not missing_tokens and requested_set:
        missing_tokens = [lang for lang in requested_set if lang not in downloaded_set]

    if status == "success" and missing_tokens:
        status = "partial"

    return {
        "path": path,
        "media_name": media_name,
        "status": status,
        "downloaded_count": downloaded_count,
        "requested_languages": ",".join(requested_set) or "none",
        "languages": languages_joined,
        "missing_languages": ",".join(sorted(set(missing_tokens))) or "none",
        "providers": providers_joined,
        "error": str(result_item.get("error") or "").strip(),
    }


def build_download_config(
    paths: Sequence[str],
    languages: Sequence[str],
    settings: AppSettings,
    max_items: Optional[int] = None,
    batch_id: Optional[str] = None,
    mode: str = "manual",
    overwrite_existing: bool = False,
    overwrite_paths: Optional[Sequence[str]] = None,
    existing_provenance_by_target_path: Optional[Dict[str, Dict[str, Any]]] = None,
    conflict_stage_dir: Optional[str] = None,
) -> Dict[str, Any]:
    config = {
        'paths': list(paths),
        'languages': list(languages),
        'max_items': max_items,
        'delay_seconds': settings.delay_between_downloads,
        'providers': [name for name in settings.providers if name not in RETIRED_PROVIDERS],
        'provider_credentials': settings.provider_credentials,
        'language_policies': {
            code: policy.model_dump(exclude_none=True)
            for code, policy in getattr(settings, "language_policies", {}).items()
        },
        'provider_strategy': normalize_provider_strategy(getattr(settings, "provider_strategy", "balanced")),
        'download_item_timeout_seconds': int(getattr(settings, "download_item_timeout_seconds", 120) or 0),
        'provider_cooldown_minutes': int(getattr(settings, "provider_cooldown_minutes", 15) or 0),
        'download_min_score_percent': int(getattr(settings, "download_min_score_percent", 60) or 0),
        'download_skip_wrong_fps': bool(getattr(settings, "download_skip_wrong_fps", True)),
        'ffprobe_path': resolve_ffprobe_status().get("path"),
        'automation_replace_if_better_score': bool(getattr(settings, "automation_replace_if_better_score", True)),
        'overwrite_existing': bool(overwrite_existing),
        'overwrite_paths': normalize_path_list(list(overwrite_paths or [])),
        'existing_provenance_by_target_path': existing_provenance_by_target_path or {},
        'conflict_stage_dir': str(conflict_stage_dir or "").strip() or None,
        'encoding': settings.subtitle_encoding,
        'batch_id': str(batch_id or uuid.uuid4().hex[:8]),
        'mode': str(mode or "manual").strip().lower(),
        'log_level': str(settings.log_level or "INFO").strip().upper(),
    }
    # This map is server-owned and scoped to the paths admitted by the route.
    # Direct execution callers may omit it and retain the historical behavior.
    config['search_metadata_by_path'] = build_search_metadata_config(paths)
    with automation_retry_lock:
        items = automation_retry_state.get("items") or {}
        config["blocked_fingerprints_by_path"] = {
            path: copy.deepcopy(history) for path in paths
            if (history := (items.get(normalize_fs_path(path)) or {}).get("rejected_subtitles"))
        }
    if mode in {"auto", "manual"}:
        for path in paths:
            media = library_manager.get_by_path(path) or {}
            targets = bad_sync_targets(media, languages, settings.subtitle_coverage)
            if targets:
                config.setdefault("recovery_targets", {})[path] = targets
            if mode == "auto" or overwrite_existing:
                config.setdefault("backup_entries", {}).update({
                    normalize_fs_path(sub["path"]): sub for sub in media.get("subtitles") or []
                    if sub.get("path") and is_external_subtitle_source(sub.get("source"))
                })
    return config


def summarize_download_group(
    *,
    group_index: int,
    group_batch_id: str,
    languages: Sequence[str],
    path_count: int,
    result: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "group_index": int(group_index),
        "group_batch_id": str(group_batch_id or ""),
        "languages": [str(lang).strip().lower() for lang in languages if str(lang).strip()],
        "path_count": int(path_count),
        "processed": int(result.get("processed", 0) or 0),
        "successful": int(result.get("successful", 0) or 0),
        "partial": int(result.get("partial", 0) or 0),
        "failed": int(result.get("failed", 0) or 0),
        "skipped_embedded": int(result.get("skipped_embedded", 0) or 0),
        "elapsed_seconds": float(result.get("elapsed_seconds", 0.0) or 0.0),
        "provider_summary": result.get("provider_summary") or {},
    }


def collect_successful_result_paths(group_results: Sequence[Dict[str, Any]]) -> List[str]:
    paths: List[str] = []
    for result in group_results:
        for item in result.get("results", []):
            if item.get("success"):
                paths.append(item.get("path"))
    return [path for path in paths if path]


def update_retry_state_from_group_results(
    *,
    mode: str,
    batch_id: str,
    requested_languages: Sequence[str],
    group_results: Sequence[Dict[str, Any]],
    apply_backoff: bool,
) -> None:
    """Commit each completed worker group once, including provenance and retry gates."""
    defaults = normalize_requested_languages(requested_languages)
    settings = settings_manager.get() if apply_backoff else None
    for group in group_results:
        results = group.get("results")
        if not isinstance(results, list):
            continue
        items = [row for row in results if isinstance(row, dict) and str(row.get("path") or "").strip()]
        if not items:
            continue
        elapsed = float(group.get("elapsed_seconds", 0.0) or 0.0)
        requested = normalize_requested_languages(group.get("requested_languages") or defaults)
        with inventory_mutation_lock, automation_retry_lock:
            try:
                for item in items:
                    _upsert_last_download_snapshot_locked(
                        mode=mode, batch_id=batch_id, result_item=item,
                        fallback_elapsed_seconds=elapsed, fallback_requested_languages=requested,
                    )
                    if settings is not None:
                        automation_retry_coordinator.apply_backoff_updates_locked(
                            result_item=item,
                            settings=settings,
                            ensure_item=ensure_retry_item_locked,
                            normalize_languages=normalize_requested_languages,
                            canonical_language=canonical_language,
                            is_timeout=is_timeout_error_text,
                        )
                save_automation_retry_state_locked()
            except Exception:
                # A malformed result can also fail before the atomic write.
                automation_retry_state.clear()
                automation_retry_state.update(copy.deepcopy(automation_retry_durable_snapshot))
                raise


def _execute_manual_download_groups(
    *,
    grouped: Mapping[Tuple[str, ...], Sequence[str]],
    settings: AppSettings,
    normalized_requested: Sequence[str],
    batch_id: str,
    overwrite_existing: bool = False,
    overwrite_paths: Optional[Sequence[str]] = None,
    conflict_session_id: Optional[str] = None,
    group_preflight: Optional[Any] = None,
    on_group_submitted: Optional[Any] = None,
    selected_candidate: Optional[List[str]] = None,
    expected_video_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Run exact manual groups while the caller owns manual admission."""
    batch_started = time.monotonic()
    session_id = str(conflict_session_id or uuid.uuid4().hex[:16]).strip()
    conflict_stage_dir = ensure_manual_conflict_cache_dir() / session_id
    conflict_stage_dir.mkdir(parents=True, exist_ok=True)
    group_results: List[Dict[str, Any]] = []
    group_summaries: List[Dict[str, Any]] = []
    skipped_paths: List[str] = []
    skipped_targets: List[Dict[str, str]] = []
    cancelled = False
    execution_settings = settings
    try:
        group_entries = grouped.items() if hasattr(grouped, "items") else grouped
        for group_index, (languages, raw_paths) in enumerate(group_entries, start=1):
            paths_for_group = list(raw_paths)
            group_languages = tuple(normalize_requested_languages(languages))
            if group_preflight is not None:
                preflight = group_preflight(group_languages, paths_for_group)
                if not preflight or not preflight[0]:
                    if preflight and len(preflight) > 1:
                        skipped_targets.extend(preflight[1])
                    break
                paths_for_group = list(preflight[1])
                group_languages = tuple(normalize_requested_languages(preflight[2]))
                if len(preflight) > 3 and preflight[3] is not None:
                    execution_settings = preflight[3]
                if not paths_for_group or not group_languages:
                    continue
            if _is_manual_download_stop_requested():
                cancelled = True
                for path in paths_for_group:
                    skipped_paths.append(path)
                break
            if on_group_submitted is not None:
                on_group_submitted(group_languages, paths_for_group)
            group_batch_id = f"{batch_id}-g{group_index:02d}"
            config = build_download_config(
                paths_for_group,
                group_languages,
                execution_settings,
                max_items=None,
                batch_id=group_batch_id,
                mode="manual",
                overwrite_existing=overwrite_existing,
                overwrite_paths=overwrite_paths,
                existing_provenance_by_target_path=collect_existing_provenance_by_target_path(paths_for_group),
                conflict_stage_dir=str(conflict_stage_dir),
            )
            if selected_candidate is not None:
                config["selected_candidate"] = selected_candidate
                config["expected_video_version"] = expected_video_version
            result = run_download_script(config)
            if result.get("cancelled"):
                if result.get("results"):
                    group_results.append(result)
                cancelled = True
                break
            if "error" in result:
                update_retry_state_from_group_results(
                    mode="manual", batch_id=batch_id, requested_languages=normalized_requested,
                    group_results=[*group_results, result], apply_backoff=False,
                )
                raise HTTPException(status_code=500, detail=result["error"])
            group_results.append(result)
            group_summaries.append(summarize_download_group(
                group_index=group_index,
                group_batch_id=group_batch_id,
                languages=group_languages,
                path_count=len(paths_for_group),
                result=result,
            ))

        merged_result = merge_download_results(group_results, skipped_paths)
        merged_result["requested_languages"] = normalize_requested_languages(normalized_requested)
        merged_result["batch_id"] = batch_id
        merged_result["elapsed_seconds"] = round(time.monotonic() - batch_started, 3)
        merged_result["provider_summary"] = merge_provider_summaries(group_results)
        merged_result["group_summaries"] = group_summaries
        merged_result["requires_overwrite_confirmation"] = False
        merged_result["conflict_resolution"] = None
        merged_result["cancelled"] = bool(cancelled)
        if cancelled:
            merged_result["success"] = False
            merged_result["message"] = "Manual download stop requested"
        elif int(merged_result.get("conflict_count", 0) or 0) > 0 and not overwrite_existing:
            collected_conflicts = collect_manual_conflicts_from_group_results(group_results)
            conflict_manifest = create_manual_conflict_session(
                collected_conflicts,
                batch_id=batch_id,
                session_id=session_id,
            )
            if conflict_manifest:
                merged_result["requires_overwrite_confirmation"] = True
                merged_result["conflict_resolution"] = {
                    "session_id": conflict_manifest.get("session_id"),
                    "expires_at": conflict_manifest.get("expires_at"),
                    "conflicts": conflict_manifest.get("conflicts") or [],
                }
        if merged_result.get("conflict_resolution") is None:
            shutil.rmtree(conflict_stage_dir, ignore_errors=True)
        update_retry_state_from_group_results(
            mode="manual",
            batch_id=batch_id,
            requested_languages=normalized_requested,
            group_results=group_results,
            apply_backoff=False,
        )
        unique_rescan_paths = list(dict.fromkeys(collect_successful_result_paths(group_results)))
        if unique_rescan_paths and not cancelled:
            enabled_excluded_paths = extract_paths(execution_settings.excluded_scan_paths, enabled_only=True)
            rescan_result = run_scan_script(
                unique_rescan_paths,
                batch_size=execution_settings.scan_batch_size,
                ignored_paths=ignored_manager.get_all_paths(),
                excluded_paths=enabled_excluded_paths,
                embedded_subtitle_detection_enabled=execution_settings.embedded_subtitle_detection_enabled,
                embedded_subtitle_parser_mode=execution_settings.embedded_subtitle_parser_mode,
                detect_subdir_external_subtitles=execution_settings.detect_subdir_external_subtitles,
                copy_subdir_subtitles_next_to_media=execution_settings.copy_subdir_subtitles_next_to_media,
                desired_languages=execution_settings.languages,
                coverage_rules=execution_settings.subtitle_coverage,
                scan_metadata_cache_enabled=execution_settings.scan_metadata_cache_enabled,
                scan_cache_ttl_days=execution_settings.scan_cache_ttl_days,
                force_refresh_metadata=True,
                max_timeout_seconds=execution_settings.scan_timeout_deep_seconds,
                stall_timeout_seconds=execution_settings.scan_stall_timeout_seconds,
            )
            if rescan_result.get("success"):
                update_library_batch_preserving_bad_sync(rescan_result.get("files", []))
        if skipped_targets:
            merged_result["worklist_skipped_targets"] = skipped_targets
        return merged_result
    except Exception:
        # Preserve a live conflict session only after a normal result has
        # handed its manifest to the client.  Setup/executor failures can
        # safely discard their private staging directory.
        if not group_results:
            shutil.rmtree(conflict_stage_dir, ignore_errors=True)
        raise


def load_doc_content(doc_key: str) -> Dict[str, Any]:
    path = DOC_FILES[doc_key]
    if not path.exists():
        return {
            "content": f"# Document Unavailable\n\n`{path.name}` was not found in this deployment.",
            "updated_at": None,
        }

    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        content = path.read_text(encoding="utf-8", errors="replace")

    return {
        "content": content,
        "updated_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
    }


def is_docker_runtime() -> bool:
    if os.path.exists("/.dockerenv"):
        return True
    cgroup_path = "/proc/1/cgroup"
    if os.path.exists(cgroup_path):
        try:
            cgroup_data = Path(cgroup_path).read_text(encoding="utf-8", errors="ignore")
            if "docker" in cgroup_data or "containerd" in cgroup_data:
                return True
        except Exception:
            return False
    return False


def get_effective_path_mode() -> str:
    if is_docker_runtime():
        return "container"
    if os.name == "nt":
        return "windows"
    return "container"


def resolve_ffprobe_status() -> Dict[str, Any]:
    binary_name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    external_candidate = EXTERNAL_DIR / binary_name
    if external_candidate.exists() and external_candidate.is_file():
        return {
            "available": True,
            "path": str(external_candidate),
            "source": "external",
        }

    path_candidate = shutil.which("ffprobe")
    if path_candidate:
        return {
            "available": True,
            "path": str(path_candidate),
            "source": "path",
        }

    return {
        "available": False,
        "path": None,
        "source": None,
    }


def log_ffprobe_startup_status() -> None:
    ffprobe_status = resolve_ffprobe_status()
    ffprobe_path = ffprobe_status.get("path")
    ffprobe_source = ffprobe_status.get("source")

    if not ffprobe_status.get("available") or not ffprobe_path:
        log_app.warning("ffprobe startup check: unavailable")
        return

    try:
        completed = subprocess.run(
            [str(ffprobe_path), "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception as exc:
        log_app.warning(f"ffprobe startup check failed path={ffprobe_path} error={exc}")
        return

    version_line = ""
    for line in (completed.stdout or "").splitlines():
        token = str(line or "").strip()
        if token:
            version_line = token
            break
    if not version_line:
        for line in (completed.stderr or "").splitlines():
            token = str(line or "").strip()
            if token:
                version_line = token
                break

    if completed.returncode == 0:
        if version_line:
            log_app.info(
                f"ffprobe startup check: available source={ffprobe_source} path={ffprobe_path} version=\"{version_line}\""
            )
        else:
            log_app.info(f"ffprobe startup check: available source={ffprobe_source} path={ffprobe_path}")
    else:
        log_app.warning(
            f"ffprobe startup check: command_failed source={ffprobe_source} path={ffprobe_path} "
            f"returncode={completed.returncode}"
        )


def is_first_setup() -> bool:
    # An empty library or disabled folders alone do not mean a new installation.
    return (get_effective_path_mode() == "container"
            and not settings_manager.settings_file.exists()
            and not library_manager.library_file.exists())


def build_settings_response(settings: AppSettings) -> Dict[str, Any]:
    effective_mode = get_effective_path_mode()
    media_root = normalize_media_root(settings.media_root)
    warnings = collect_path_warnings(settings.scan_paths, settings.excluded_scan_paths, effective_mode, media_root)
    ffprobe_status = resolve_ffprobe_status()

    payload = settings.model_dump(exclude={"provider_credentials"})
    payload["setup_required"] = is_first_setup()
    payload["provider_credentials_configured"] = {
        provider: dict.fromkeys(fields, True)
        for provider, fields in settings.provider_credentials.items()
    }
    parser_mode = normalize_embedded_parser_mode(payload.get("embedded_subtitle_parser_mode"))
    if parser_mode == "FFPROBE" and not ffprobe_status.get("available"):
        parser_mode = "AUTO"

    payload["embedded_subtitle_parser_mode"] = parser_mode
    payload["media_root"] = media_root
    payload["effective_path_mode"] = effective_mode
    payload["path_warnings"] = warnings
    payload["tool_status"] = {
        "ffprobe": ffprobe_status,
    }
    return payload


register_extra_providers()


def get_available_providers_runtime() -> List[str]:
    if provider_manager is None:
        return []
    try:
        names = provider_manager.names()
    except Exception:
        return []
    tokens: List[str] = []
    for name in names:
        token = str(name or "").strip().lower()
        if token and token not in RETIRED_PROVIDERS and token not in tokens:
            tokens.append(token)
    return sorted(tokens)


def get_provider_plugin(provider_name: str) -> Optional[Any]:
    if provider_manager is None:
        return None
    try:
        return provider_manager[str(provider_name)].plugin
    except Exception:
        return None


def get_provider_required_fields(provider_name: str) -> List[str]:
    plugin = get_provider_plugin(provider_name)
    if plugin is None:
        return []

    try:
        signature = inspect.signature(plugin.__init__)
    except Exception:
        return []

    fields: List[str] = []
    for param_name in signature.parameters:
        token = str(param_name or "").strip().lower()
        if token == "self":
            continue
        if token in PROVIDER_CREDENTIAL_FIELDS and token not in fields:
            fields.append(token)
    return fields


def get_provider_support(provider_name: str) -> Dict[str, bool]:
    plugin = get_provider_plugin(provider_name)
    if plugin is None:
        return {"movie": True, "episode": True}

    video_types = getattr(plugin, "video_types", None)
    if not video_types:
        return {"movie": True, "episode": True}

    type_names = {getattr(item, "__name__", "").strip().lower() for item in video_types}
    supports_movie = "movie" in type_names
    supports_episode = "episode" in type_names

    if not supports_movie and not supports_episode:
        return {"movie": True, "episode": True}
    return {"movie": supports_movie, "episode": supports_episode}


def get_provider_supported_languages(provider_name: str) -> Optional[List[str]]:
    plugin = get_provider_plugin(provider_name)
    if plugin is None:
        return None
    declared = getattr(plugin, "languages", None)
    if declared is None:
        return None
    normalized = {
        canonical_language(str(language))
        for language in (declared or [])
        if canonical_language(str(language))
    }
    return sorted(normalized)


def build_provider_catalog_payload(settings: AppSettings) -> Dict[str, Any]:
    available = get_available_providers_runtime()
    available_set = set(available)

    enabled: List[str] = []
    enabled_unavailable: List[str] = []
    for provider_name in settings.providers:
        token = str(provider_name or "").strip().lower()
        if not token:
            continue
        if token in available_set:
            if token not in enabled:
                enabled.append(token)
        else:
            if token not in enabled_unavailable:
                enabled_unavailable.append(token)

    # Constructor fields describe available inputs. Some adapters validate
    # mandatory credentials at runtime despite accepting None defaults.
    requires_credentials: Dict[str, List[str]] = {}
    credential_requirements = {}
    supports: Dict[str, Dict[str, bool]] = {}
    supported_languages: Dict[str, Optional[List[str]]] = {}
    for provider_name in available:
        requires_credentials[provider_name] = get_provider_required_fields(provider_name)
        if provider_name in {"subdl", "titlovi"}:
            credential_requirements[provider_name] = "required"
        elif provider_name in {"addic7ed", "opensubtitles", "opensubtitlescom", "opensubtitlesvip", "opensubtitlescomvip"}:
            credential_requirements[provider_name] = "optional"
        else:
            credential_requirements[provider_name] = "unknown" if requires_credentials[provider_name] else "none"
        supports[provider_name] = get_provider_support(provider_name)
        supported_languages[provider_name] = get_provider_supported_languages(provider_name)

    return {
        "available": available,
        "enabled": enabled,
        "enabled_unavailable": enabled_unavailable,
        "requires_credentials": requires_credentials,
        "credential_requirements": credential_requirements,
        "supports": supports,
        "supported_languages": supported_languages,
    }


def normalize_provider_strategy(value: Any) -> str:
    token = str(value or "balanced").strip().lower()
    return "fast_first" if token == "fast_first" else "balanced"


def normalize_provider_tokens(values: Sequence[str]) -> List[str]:
    normalized: List[str] = []
    for raw in values or []:
        token = str(raw or "").strip().lower()
        if token and token not in normalized:
            normalized.append(token)
    return normalized


def normalize_provider_credentials_map(value: Any) -> Dict[str, Dict[str, str]]:
    if not isinstance(value, dict):
        return {}
    normalized: Dict[str, Dict[str, str]] = {}
    for provider_name, credentials in value.items():
        provider_token = str(provider_name or "").strip().lower()
        if not provider_token or not isinstance(credentials, dict):
            continue
        clean_credentials: Dict[str, str] = {}
        for key, raw_value in credentials.items():
            key_token = str(key or "").strip().lower()
            text_value = str(raw_value or "").strip()
            if key_token and text_value:
                clean_credentials[key_token] = text_value
        if clean_credentials:
            normalized[provider_token] = clean_credentials
    return normalized


def shorten_error_text(value: Any, max_chars: int = 220) -> str:
    text = str(value or "").strip()
    if len(text) <= max_chars:
        return text
    return text[: max(0, max_chars - 3)].rstrip() + "..."


def is_rate_limited_error_text(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return (
        "http error 429" in text
        or "429 client error" in text
        or "too many requests" in text
        or "rate limit" in text
    )


def is_timeout_error_text(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return "timeout" in text or "timed out" in text


def extract_provider_from_log_line(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    match = re.search(r"provider\s+([a-z0-9_-]+)", text, flags=re.IGNORECASE)
    if not match:
        return None
    token = str(match.group(1) or "").strip().lower()
    return token or None


def empty_provider_runtime_entry() -> Dict[str, Any]:
    return {
        "attempted": 0,
        "successful": 0,
        "no_result": 0,
        "failed": 0,
        "downloaded_subtitles_total": 0,
        "timed_out": 0,
        "skipped_cooldown": 0,
        "total_seconds": 0.0,
        "avg_seconds": 0.0,
        "sample_count": 0,
        "last_result_at": None,
        "last_error": "",
        "last_error_kind": None,
        "last_error_stage": None,
        "diagnostics": {},
        "last_outcome": None,
        "status": "idle",
        "cooldown_until": 0.0,
        "rate_limited_until": 0.0,
    }


def default_provider_runtime_state() -> Dict[str, Any]:
    return {
        "version": PROVIDER_RUNTIME_STATE_VERSION,
        "window_started_at": datetime.now().isoformat(),
        "strategy_used": "balanced",
        "legacy": None,
        "providers": {},
    }


def normalize_provider_diagnostics(value: Any) -> Dict[str, Any]:
    raw = dict(value) if isinstance(value, dict) else {}
    integer_fields = (
        "initialize_attempts", "initialize_failures", "search_attempts", "search_successes",
        "search_no_matches", "search_failures", "download_attempts", "content_downloads",
        "download_failures", "invalid_content", "candidate_count", "rejected_score",
        "rejected_fps", "unsupported_media", "unsupported_languages", "skipped_cooldown",
        "saved_count",
    )
    seconds_fields = ("initialize_seconds", "search_seconds", "download_seconds", "cooldown_until")
    normalized: Dict[str, Any] = {field: max(0, int(raw.get(field, 0) or 0)) for field in integer_fields}
    normalized.update({field: max(0.0, float(raw.get(field, 0.0) or 0.0)) for field in seconds_fields})
    reasons = raw.get("rejection_reasons")
    normalized["rejection_reasons"] = {
        reason: count for reason, count in reasons.items()
        if isinstance(reason, str) and reason.isidentifier() and isinstance(count, int) and count > 0
    } if isinstance(reasons, dict) else {}
    for key in ("last_error", "last_error_kind", "last_error_stage", "last_outcome"):
        text = str(raw.get(key) or "").strip()
        normalized[key] = text or None
    return normalized


def merge_provider_diagnostics(previous: Any, current: Any) -> Dict[str, Any]:
    old = normalize_provider_diagnostics(previous)
    new = normalize_provider_diagnostics(current)
    merged = dict(old)
    for key in (
        "initialize_attempts", "initialize_failures", "search_attempts", "search_successes",
        "search_no_matches", "search_failures", "download_attempts", "content_downloads",
        "download_failures", "invalid_content", "candidate_count", "rejected_score",
        "rejected_fps", "unsupported_media", "unsupported_languages", "skipped_cooldown",
        "saved_count", "initialize_seconds", "search_seconds", "download_seconds",
    ):
        merged[key] = old.get(key, 0) + new.get(key, 0)
    for reason, count in new["rejection_reasons"].items():
        merged["rejection_reasons"][reason] = old["rejection_reasons"].get(reason, 0) + count
    merged["cooldown_until"] = max(old.get("cooldown_until", 0.0), new.get("cooldown_until", 0.0))
    for key in ("last_error", "last_error_kind", "last_error_stage"):
        merged[key] = new.get(key)
    merged["last_outcome"] = new.get("last_outcome") or old.get("last_outcome")
    return merged


def normalize_provider_runtime_entry(value: Any) -> Dict[str, Any]:
    raw = dict(value) if isinstance(value, dict) else {}
    normalized = empty_provider_runtime_entry()
    normalized["attempted"] = int(raw.get("attempted", 0) or 0)
    normalized["successful"] = int(raw.get("successful", 0) or 0)
    normalized["no_result"] = int(raw.get("no_result", 0) or 0)
    normalized["failed"] = int(raw.get("failed", 0) or 0)
    normalized["downloaded_subtitles_total"] = int(raw.get("downloaded_subtitles_total", 0) or 0)
    normalized["timed_out"] = int(raw.get("timed_out", 0) or 0)
    normalized["skipped_cooldown"] = int(raw.get("skipped_cooldown", 0) or 0)
    normalized["total_seconds"] = float(raw.get("total_seconds", 0.0) or 0.0)
    normalized["avg_seconds"] = float(raw.get("avg_seconds", 0.0) or 0.0)
    normalized["sample_count"] = int(raw.get("sample_count", 0) or 0)
    normalized["last_result_at"] = raw.get("last_result_at")
    normalized["last_error"] = str(raw.get("last_error") or "").strip()
    normalized["last_error_kind"] = str(raw.get("last_error_kind") or "").strip().lower() or None
    normalized["last_error_stage"] = str(raw.get("last_error_stage") or "").strip().lower() or None
    normalized["diagnostics"] = normalize_provider_diagnostics(raw.get("diagnostics"))
    normalized["last_outcome"] = str(raw.get("last_outcome") or "").strip().lower() or None
    normalized["status"] = str(raw.get("status") or "idle").strip().lower() or "idle"
    normalized["cooldown_until"] = float(raw.get("cooldown_until", 0.0) or 0.0)
    normalized["rate_limited_until"] = float(raw.get("rate_limited_until", 0.0) or 0.0)
    return normalized


def load_provider_runtime_state_from_disk() -> Dict[str, Any]:
    global provider_runtime_storage_error
    state = default_provider_runtime_state()
    if provider_runtime_storage_error is not None:
        return state
    PROVIDER_RUNTIME_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not PROVIDER_RUNTIME_STATE_PATH.exists():
        provider_runtime_storage_error = None
        return state
    try:
        payload = read_json_file(PROVIDER_RUNTIME_STATE_PATH, store_name="provider_runtime")
    except StorageUnavailableError as exc:
        provider_runtime_storage_error = exc
        log_download.warning(f"Provider runtime state load failed; preserving file: {exc.reason}")
        return state
    if not isinstance(payload, dict):
        provider_runtime_storage_error = StorageUnavailableError(
            "provider_runtime", "the persisted JSON has an invalid schema", PROVIDER_RUNTIME_STATE_PATH
        )
        return state
    payload_version = int(payload.get("version", 1) or 1)
    state["window_started_at"] = str(payload.get("window_started_at") or state["window_started_at"])
    state["strategy_used"] = normalize_provider_strategy(payload.get("strategy_used"))
    legacy_payload = payload.get("legacy")
    providers_payload = payload.get("providers")
    providers: Dict[str, Any] = {}
    if not isinstance(providers_payload, dict):
        provider_runtime_storage_error = StorageUnavailableError(
            "provider_runtime", "the persisted JSON has an invalid schema", PROVIDER_RUNTIME_STATE_PATH
        )
        return state
    try:
        for provider_name, provider_entry in providers_payload.items():
            token = str(provider_name or "").strip().lower()
            if not token:
                continue
            if not isinstance(provider_entry, dict):
                raise ValueError("provider state must be an object")
            providers[token] = normalize_provider_runtime_entry(provider_entry)
    except (TypeError, ValueError) as exc:
        provider_runtime_storage_error = StorageUnavailableError(
            "provider_runtime", "the persisted JSON has an invalid schema", PROVIDER_RUNTIME_STATE_PATH
        )
        provider_runtime_storage_error.__cause__ = exc
        return default_provider_runtime_state()
    if payload_version < PROVIDER_RUNTIME_STATE_VERSION:
        legacy_providers = {
            token: normalize_provider_runtime_entry(entry)
            for token, entry in providers.items()
        }
        state["legacy"] = {
            "window_started_at": state["window_started_at"],
            "providers": legacy_providers,
        }
        migrated: Dict[str, Dict[str, Any]] = {}
        for token, old_entry in legacy_providers.items():
            entry = empty_provider_runtime_entry()
            entry["downloaded_subtitles_total"] = int(old_entry.get("downloaded_subtitles_total", 0) or 0)
            entry["cooldown_until"] = float(old_entry.get("cooldown_until", 0.0) or 0.0)
            entry["rate_limited_until"] = float(old_entry.get("rate_limited_until", 0.0) or 0.0)
            migrated[token] = entry
        state["window_started_at"] = datetime.now().isoformat()
        state["providers"] = migrated
    else:
        state["legacy"] = dict(legacy_payload) if isinstance(legacy_payload, dict) else None
        state["providers"] = providers
    if isinstance(payload.get("statistics"), dict):
        state["statistics"] = payload["statistics"]
    provider_runtime_storage_error = None
    return state


def save_provider_runtime_state_locked() -> None:
    global provider_runtime_storage_error, provider_runtime_durable_snapshot
    if provider_runtime_storage_error is not None and not provider_runtime_storage_error.is_write_failure:
        provider_runtime_state.clear()
        provider_runtime_state.update(copy.deepcopy(provider_runtime_durable_snapshot))
        raise provider_runtime_storage_error
    providers = provider_runtime_state.get("providers") or {}
    payload = {
        "version": PROVIDER_RUNTIME_STATE_VERSION,
        "window_started_at": str(provider_runtime_state.get("window_started_at") or datetime.now().isoformat()),
        "strategy_used": normalize_provider_strategy(provider_runtime_state.get("strategy_used")),
        "legacy": copy.deepcopy(provider_runtime_state.get("legacy")) if isinstance(provider_runtime_state.get("legacy"), dict) else None,
        "statistics": provider_runtime_state.get("statistics", {}),
        "providers": {
            str(provider_name): normalize_provider_runtime_entry(provider_entry)
            for provider_name, provider_entry in providers.items()
            if str(provider_name or "").strip()
        },
    }
    try:
        atomic_write_json(PROVIDER_RUNTIME_STATE_PATH, payload, store_name="provider_runtime")
        provider_runtime_storage_error = None
        provider_runtime_durable_snapshot = copy.deepcopy(provider_runtime_state)
    except StorageUnavailableError as exc:
        provider_runtime_storage_error = exc
        provider_runtime_state.clear()
        provider_runtime_state.update(copy.deepcopy(provider_runtime_durable_snapshot))
        log_download.warning(f"Provider runtime state save failed: {exc.reason}")
        raise


def initialize_provider_runtime_state() -> None:
    global provider_runtime_durable_snapshot
    loaded = load_provider_runtime_state_from_disk()
    with provider_runtime_lock:
        provider_runtime_state.clear()
        provider_runtime_state.update(loaded)
        provider_runtime_durable_snapshot = copy.deepcopy(loaded)


def ensure_provider_runtime_entry_locked(provider_token: str) -> Dict[str, Any]:
    providers = provider_runtime_state.setdefault("providers", {})
    if provider_token not in providers:
        providers[provider_token] = empty_provider_runtime_entry()
    return providers[provider_token]


def apply_provider_cooldown_filter(
    requested_providers: Sequence[str],
    cooldown_minutes: int,
) -> Tuple[List[str], Dict[str, float]]:
    """Return eligible names and absolute deadlines for paused providers."""
    provider_tokens = normalize_provider_tokens(requested_providers)
    if not provider_tokens:
        return [], {}
    if cooldown_minutes <= 0:
        return list(provider_tokens), {}

    now_ts = time.time()
    allowed: List[str] = []
    skipped: Dict[str, float] = {}

    with provider_runtime_lock:
        for token in provider_tokens:
            entry = ensure_provider_runtime_entry_locked(token)
            cooldown_until = float(entry.get("cooldown_until", 0.0) or 0.0)
            if cooldown_until > now_ts:
                skipped[token] = cooldown_until
                continue
            allowed.append(token)

    return allowed, skipped


def build_provider_error_samples(
    result_items: Sequence[Dict[str, Any]],
    fallback_providers: Sequence[str],
) -> Dict[str, str]:
    fallback_tokens = normalize_provider_tokens(fallback_providers)
    errors: Dict[str, str] = {}
    for item in result_items:
        if not isinstance(item, dict):
            continue
        error_text = shorten_error_text(item.get("error"))
        if not error_text:
            continue
        providers = []
        for detail in item.get("details") or []:
            if not isinstance(detail, dict):
                continue
            token = str(detail.get("provider") or "").strip().lower()
            if token and token not in providers:
                providers.append(token)
        if not providers:
            providers = list(fallback_tokens)
        for token in providers:
            if token and token not in errors:
                errors[token] = error_text
    return errors


def build_provider_timing_summary(
    result_items: Sequence[Dict[str, Any]],
    provider_tokens: Sequence[str],
) -> Dict[str, Dict[str, Any]]:
    tokens = normalize_provider_tokens(provider_tokens)
    summary: Dict[str, Dict[str, Any]] = {
        token: {
            "attempted": 0,
            "timed_out": 0,
            "total_seconds": 0.0,
            "avg_seconds": 0.0,
        }
        for token in tokens
    }

    for item in result_items:
        if not isinstance(item, dict):
            continue
        elapsed = float(item.get("total_seconds", 0.0) or 0.0)
        timeout_hit = 1 if is_timeout_error_text(item.get("error")) else 0
        for token in tokens:
            stats = summary.setdefault(
                token,
                {"attempted": 0, "timed_out": 0, "total_seconds": 0.0, "avg_seconds": 0.0},
            )
            stats["attempted"] += 1
            stats["timed_out"] += timeout_hit
            stats["total_seconds"] += elapsed

    for token, stats in summary.items():
        attempted = int(stats.get("attempted", 0) or 0)
        total_seconds = float(stats.get("total_seconds", 0.0) or 0.0)
        stats["total_seconds"] = round(total_seconds, 3)
        stats["avg_seconds"] = round((total_seconds / attempted), 3) if attempted > 0 else 0.0
        stats["timed_out"] = int(stats.get("timed_out", 0) or 0)
    return summary


def update_provider_runtime_after_download(
    *,
    strategy_used: str,
    provider_summary: Dict[str, Dict[str, Any]],
    provider_timing_summary: Dict[str, Dict[str, Any]],
    provider_errors: Dict[str, str],
    cooldown_skipped: Dict[str, float],
    rate_limited_providers: Sequence[str],
    cooldown_minutes: int,
    provider_diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    statistics_batch=None,
) -> None:
    now_ts = time.time()
    now_iso = datetime.now().isoformat()
    cooldown_seconds = max(0, int(cooldown_minutes)) * 60
    rate_limited_set = set(normalize_provider_tokens(rate_limited_providers))
    all_tokens = sorted(
        set(normalize_provider_tokens(provider_summary.keys()))
        | set(normalize_provider_tokens(provider_timing_summary.keys()))
        | set(normalize_provider_tokens(provider_errors.keys()))
        | set(normalize_provider_tokens(cooldown_skipped.keys()))
        | set(rate_limited_set)
    )

    with provider_runtime_lock:
        if statistics_batch and settings_manager.get().provider_statistics_enabled:
            events, receipt, operation = statistics_batch
            provider_statistics.accumulate(provider_runtime_state.setdefault("statistics", {}),
                                           events, receipt, operation=operation)
        provider_runtime_state["strategy_used"] = normalize_provider_strategy(strategy_used)
        for token in all_tokens:
            entry = ensure_provider_runtime_entry_locked(token)
            summary = provider_summary.get(token) if isinstance(provider_summary, dict) else {}
            timing = provider_timing_summary.get(token) if isinstance(provider_timing_summary, dict) else {}
            attempted = int((summary or {}).get("attempted", 0) or 0)
            failed = int((summary or {}).get("failed", 0) or 0)
            no_result = int((summary or {}).get("no_result", 0) or 0)
            downloaded_subtitles = int((summary or {}).get("downloaded", 0) or 0)
            successful = int((summary or {}).get("successful", 0) or 0)
            timed_out = int((timing or {}).get("timed_out", 0) or 0)
            timing_attempted = int((timing or {}).get("timing_sample_count", (timing or {}).get("attempted", 0)) or 0)
            timing_total_seconds = float((timing or {}).get("total_seconds", 0.0) or 0.0)
            skipped_count = 1 if token in cooldown_skipped else 0
            diagnostics = provider_diagnostics.get(token) if isinstance(provider_diagnostics, dict) else None

            if attempted > 0:
                entry["attempted"] += attempted
                entry["failed"] += failed
                entry["no_result"] += no_result
                entry["successful"] += successful
                entry["last_result_at"] = now_iso
                entry["last_outcome"] = (
                    "error" if failed > 0 else
                    ("no_matches" if no_result >= successful and successful > 0 else "healthy")
                )
            elif isinstance(diagnostics, dict) and (
                int(diagnostics.get("unsupported_media", 0) or 0)
                + int(diagnostics.get("unsupported_languages", 0) or 0)
            ) > 0:
                entry["last_result_at"] = now_iso
                entry["last_outcome"] = "unsupported"
                entry["status"] = "unsupported"
            if downloaded_subtitles > 0:
                entry["downloaded_subtitles_total"] += downloaded_subtitles
            if timed_out > 0:
                entry["timed_out"] += timed_out
            if skipped_count > 0:
                entry["skipped_cooldown"] += skipped_count

            if timing_attempted > 0:
                previous_count = int(entry.get("sample_count", 0) or 0)
                previous_total = float(entry.get("total_seconds", 0.0) or 0.0)
                new_count = previous_count + timing_attempted
                new_total = previous_total + timing_total_seconds
                entry["sample_count"] = new_count
                entry["total_seconds"] = round(new_total, 3)
                entry["avg_seconds"] = round((new_total / new_count), 3) if new_count > 0 else 0.0

            error_text = shorten_error_text(provider_errors.get(token))
            if error_text:
                entry["last_error"] = error_text
                if isinstance(diagnostics, dict):
                    entry["last_error_kind"] = diagnostics.get("last_error_kind")
                    entry["last_error_stage"] = diagnostics.get("last_error_stage")
            elif attempted > 0:
                entry["last_error"] = ""
                entry["last_error_kind"] = None
                entry["last_error_stage"] = None

            if isinstance(diagnostics, dict):
                entry["diagnostics"] = merge_provider_diagnostics(entry.get("diagnostics"), diagnostics)
                if diagnostics.get("last_error_kind") == "dns":
                    entry["rate_limited_until"] = 0.0
                    if cooldown_seconds:
                        entry["cooldown_until"] = max(
                            entry["cooldown_until"], float(diagnostics.get("cooldown_until") or 0)
                        )
                if diagnostics.get("last_outcome"):
                    entry["last_outcome"] = diagnostics["last_outcome"]
                    if diagnostics["last_outcome"] in {"healthy", "no_matches", "unsupported"}:
                        entry["rate_limited_until"] = 0.0

            if token in rate_limited_set:
                entry["status"] = "rate_limited"
                entry["last_error"] = "HTTP 429 / rate limit"
                entry["rate_limited_until"] = now_ts + PROVIDER_STATUS_RATE_LIMIT_SECONDS
                if cooldown_seconds > 0:
                    entry["cooldown_until"] = max(float(entry.get("cooldown_until", 0.0) or 0.0), now_ts + cooldown_seconds)
            elif entry.get("last_outcome") in {"error", "no_matches", "unsupported", "healthy"}:
                entry["status"] = str(entry["last_outcome"])
            elif attempted > 0:
                if failed > 0:
                    entry["status"] = "error"
                elif successful > 0 and no_result >= successful:
                    entry["status"] = "no_matches"
                elif successful > 0:
                    entry["status"] = "healthy"
                elif no_result > 0:
                    entry["status"] = "no_matches"
                else:
                    entry["status"] = "idle"

        save_provider_runtime_state_locked()


def build_provider_status_payload(settings: AppSettings) -> Dict[str, Any]:
    selected = set(normalize_provider_tokens(settings.providers))
    available = set(get_available_providers_runtime())
    now_ts = time.time()

    with provider_runtime_lock:
        window_started_at = str(provider_runtime_state.get("window_started_at") or datetime.now().isoformat())
        strategy_used = normalize_provider_strategy(provider_runtime_state.get("strategy_used"))
        runtime_providers = provider_runtime_state.get("providers") or {}
        provider_tokens = sorted(set(runtime_providers.keys()) | selected | available)
        providers_payload: Dict[str, Dict[str, Any]] = {}
        for token in provider_tokens:
            raw = runtime_providers.get(token) if isinstance(runtime_providers, dict) else {}
            entry = dict(raw) if isinstance(raw, dict) else {}
            enabled = token in selected and token not in RETIRED_PROVIDERS
            cooldown_remaining = int(max(0, round(float(entry.get("cooldown_until", 0.0) or 0.0) - now_ts)))
            rate_remaining = int(max(0, round(float(entry.get("rate_limited_until", 0.0) or 0.0) - now_ts)))
            attempted = int(entry.get("attempted", 0) or 0)
            successful = int(entry.get("successful", 0) or 0)
            diagnostics = normalize_provider_diagnostics(entry.get("diagnostics"))
            latest_outcome = diagnostics.get("last_outcome") or entry.get("last_outcome")
            status = "idle"
            if not enabled:
                status = "disabled"
            elif cooldown_remaining > 0:
                status = "cooldown"
            elif latest_outcome in {"healthy", "no_matches", "unsupported"}:
                status = str(latest_outcome)
            elif rate_remaining > 0:
                status = "rate_limited"
            elif latest_outcome == "error":
                status = "error"
            elif str(entry.get("status") or "").strip().lower() in {"error", "authentication", "rate_limited"}:
                status = "error"
            elif str(entry.get("status") or "").strip().lower() in {"no_matches", "unsupported"}:
                status = str(entry.get("status")).strip().lower()
            elif attempted > 0 and successful > 0:
                status = "healthy"
            elif attempted > 0:
                status = "idle"

            providers_payload[token] = {
                "enabled": enabled,
                "status": status,
                "attempted": attempted,
                "successful": successful,
                "no_result": int(entry.get("no_result", 0) or 0),
                "failed": int(entry.get("failed", 0) or 0),
                "downloaded_subtitles_total": int(entry.get("downloaded_subtitles_total", 0) or 0),
                "timed_out": int(entry.get("timed_out", 0) or 0),
                "skipped_cooldown": int(entry.get("skipped_cooldown", 0) or 0),
                "avg_seconds": float(entry.get("avg_seconds", 0.0) or 0.0),
                "timing_sample_count": int(entry.get("sample_count", 0) or 0),
                "last_result_at": entry.get("last_result_at"),
                "last_error": shorten_error_text(entry.get("last_error")),
                "last_error_kind": entry.get("last_error_kind"),
                "last_error_stage": entry.get("last_error_stage"),
                "cooldown_remaining_seconds": cooldown_remaining,
                "diagnostics": diagnostics,
            }

    return {
        "window_started_at": window_started_at,
        "strategy_used": strategy_used,
        "diagnostics_version": DIAGNOSTICS_VERSION,
        "legacy": copy.deepcopy(provider_runtime_state.get("legacy")),
        "providers": providers_payload,
    }


def ensure_container_mode() -> str:
    effective_mode = get_effective_path_mode()
    if effective_mode != "container":
        raise HTTPException(status_code=400, detail="Folder browser is available only in container mode")
    settings = settings_manager.get()
    return normalize_media_root(settings.media_root)


def validate_browse_path(path_value: Optional[str], media_root: str) -> str:
    requested = str(path_value or media_root).strip() or media_root
    if is_windows_drive_path(requested) or is_unc_path(requested):
        raise HTTPException(status_code=400, detail=f"Path must be inside {media_root}")
    if not requested.startswith("/"):
        raise HTTPException(status_code=400, detail=f"Path must be absolute and inside {media_root}")
    normalized = posixpath.normpath(requested)
    if not path_is_under_media_root(normalized, media_root):
        raise HTTPException(status_code=400, detail=f"Path must be inside {media_root}")
    return normalized


def sanitize_rename_flags(flags: Optional[Sequence[str]]) -> List[str]:
    return sanitize_subtitle_rename_flags(flags)


def validate_subtitle_for_video(video_path: str, subtitle_path: str) -> None:
    validate_subtitle_for_video_file(video_path, subtitle_path, SUBTITLE_EXTENSIONS)


def validate_subtitle_extension(subtitle_path: str) -> None:
    validate_subtitle_extension_file(subtitle_path, SUBTITLE_EXTENSIONS)


def is_external_subtitle_source(source_value: Any) -> bool:
    return is_external_subtitle_file_source(source_value)


def find_subtitle_for_media(media_item: Dict[str, Any], subtitle_path: str) -> Optional[Dict[str, Any]]:
    return find_subtitle_in_media(media_item, subtitle_path)


def build_bad_sync_map_from_subtitles(subtitles: Any) -> Dict[str, bool]:
    return build_subtitle_bad_sync_map(subtitles)


def merge_bad_sync_flags_into_media_entry(
    scanned_media: Dict[str, Any],
    existing_media: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    return merge_subtitle_bad_sync_flags(scanned_media, existing_media)


def merge_bad_sync_flags_into_scan_results(files: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    existing_media_by_path: Dict[str, Dict[str, Any]] = {}
    for item in library_manager.get_all():
        if not isinstance(item, dict):
            continue
        path_value = str(item.get("path") or "").strip()
        normalized_path = normalize_fs_path(path_value)
        if not normalized_path:
            continue
        existing_media_by_path[normalized_path] = item

    merged_files: List[Dict[str, Any]] = []
    for file_entry in files or []:
        if not isinstance(file_entry, dict):
            continue
        media_path = str(file_entry.get("path") or "").strip()
        normalized_media_path = normalize_fs_path(media_path)
        existing_media = existing_media_by_path.get(normalized_media_path)
        merged_files.append(merge_bad_sync_flags_into_media_entry(file_entry, existing_media))
    return merged_files


def update_library_batch_preserving_bad_sync(files: Sequence[Dict[str, Any]]) -> None:
    library_manager.update_batch_with_transform(
        list(files or []),
        lambda file_entry, existing_media: merge_bad_sync_flags_into_media_entry(file_entry, existing_media),
    )


def update_library_file_preserving_bad_sync(file_entry: Dict[str, Any]) -> None:
    media_path = str(file_entry.get("path") or "").strip()

    merged_holder: Dict[str, Any] = {}

    def transform(existing_media: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        merged_holder["value"] = merge_bad_sync_flags_into_media_entry(file_entry, existing_media)
        return merged_holder["value"]

    if library_manager.update_transform(media_path, transform):
        merged = merged_holder.get("value") or file_entry
    else:
        merged = merge_bad_sync_flags_into_media_entry(file_entry, None)
        library_manager.update_file(merged)
    sync_retry_lifecycle_seen([merged])


def with_subtitle_bad_sync_defaults(media_item: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(media_item, dict):
        return media_item
    subtitles = media_item.get("subtitles")
    if not isinstance(subtitles, list):
        return media_item

    normalized_subtitles: List[Any] = []
    changed = False
    for subtitle in subtitles:
        if not isinstance(subtitle, dict):
            normalized_subtitles.append(subtitle)
            continue
        normalized_bad_sync = bool(subtitle.get("bad_sync", False))
        needs_update = ("bad_sync" not in subtitle) or not isinstance(subtitle.get("bad_sync"), bool)
        if needs_update:
            subtitle_copy = dict(subtitle)
            subtitle_copy["bad_sync"] = normalized_bad_sync
            normalized_subtitles.append(subtitle_copy)
            changed = True
        else:
            normalized_subtitles.append(subtitle)

    if not changed:
        return media_item
    media_copy = dict(media_item)
    media_copy["subtitles"] = normalized_subtitles
    return media_copy


def require_library_media_item(path_value: str) -> Dict[str, Any]:
    target_path = str(path_value or "").strip()
    if not target_path:
        raise HTTPException(status_code=400, detail="path query parameter is required")

    candidate = _find_visible_library_media(target_path)
    if candidate is not None:
        return candidate
    raise HTTPException(status_code=404, detail="Media item not found")


def find_external_subtitle_for_media(media_item: Dict[str, Any], subtitle_path: str) -> Optional[Dict[str, Any]]:
    subtitle = find_subtitle_for_media(media_item, subtitle_path)
    if not subtitle:
        return None
    if not is_external_subtitle_source(subtitle.get("source")):
        return None
    return subtitle


def read_text_with_fallback_encodings(file_path: str) -> Tuple[str, str]:
    return read_subtitle_text_with_fallback(file_path, SUBTITLE_PREVIEW_ENCODINGS)


def convert_srt_to_webvtt(srt_text: str) -> str:
    return convert_subtitle_srt_to_webvtt(srt_text)


def build_webvtt_payload(subtitle_path: str) -> str:
    return build_subtitle_webvtt_payload(subtitle_path)


def parse_single_byte_range(range_header: str, file_size: int) -> Tuple[int, int]:
    return parse_subtitle_byte_range(range_header, file_size)


def iter_file_chunk_range(file_path: str, start: int, end: int, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    yield from iter_subtitle_file_chunk_range(file_path, start, end, chunk_size)


def build_subdir_copy_target_path_v2(video_path: str, source_path: str, lang_iso: str) -> Optional[str]:
    return SubtitleFileOperations.build_subdir_copy_target_path(video_path, source_path, lang_iso)


def find_subdir_subtitle_entry(video_path: str, subtitle_path: str) -> Optional[Dict[str, Any]]:
    return _subtitle_operations_for_current_library().find_subdir_entry(video_path, subtitle_path)


def read_subtitle_preview(subtitle_path: str, max_lines: int) -> Dict[str, Any]:
    return _subtitle_operations_for_current_library().preview(subtitle_path, max_lines)


def rescan_video_and_update_library(video_path: str) -> None:
    media_label = humanize_media_label(video_path)
    log_scan.activity(f"Media item rescanned: {media_label}.")
    settings = settings_manager.get()
    enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
    rescan_result = run_scan_script(
        [video_path],
        batch_size=settings.scan_batch_size,
        ignored_paths=ignored_manager.get_all_paths(),
        excluded_paths=enabled_excluded_paths,
        embedded_subtitle_detection_enabled=settings.embedded_subtitle_detection_enabled,
        embedded_subtitle_parser_mode=settings.embedded_subtitle_parser_mode,
        detect_subdir_external_subtitles=settings.detect_subdir_external_subtitles,
        copy_subdir_subtitles_next_to_media=settings.copy_subdir_subtitles_next_to_media,
        desired_languages=settings.languages,
        coverage_rules=settings.subtitle_coverage,
        scan_metadata_cache_enabled=settings.scan_metadata_cache_enabled,
        scan_cache_ttl_days=settings.scan_cache_ttl_days,
        force_refresh_metadata=True,
        max_timeout_seconds=settings.scan_timeout_deep_seconds,
        stall_timeout_seconds=settings.scan_stall_timeout_seconds,
    )
    if rescan_result.get('success') and rescan_result.get('files'):
        update_library_file_preserving_bad_sync(rescan_result['files'][0])
    else:
        library_manager.remove_file(video_path)


def rebuild_media_subtitle_language_fields(media: Dict[str, Any]) -> None:
    SubtitleFileOperations(
        canonical_language=canonical_language,
        subtitle_extensions=SUBTITLE_EXTENSIONS,
    ).rebuild_media_subtitle_language_fields(media)


def update_library_subtitle_after_delete(
    video_path: str,
    subtitle_path: str,
) -> bool:
    return _subtitle_operations_for_current_library().update_library_after_delete(video_path, subtitle_path)


def update_library_after_subdir_copy(
    video_path: str,
    source_subdir_subtitle: Dict[str, Any],
    target_path: str,
    normalized_lang: str,
) -> bool:
    return _subtitle_operations_for_current_library().update_library_after_copy(
        video_path, source_subdir_subtitle, target_path, normalized_lang
    )


def update_library_subtitle_after_rename(
    video_path: str,
    old_subtitle_path: str,
    new_subtitle_path: str,
    resolved_lang: Optional[str] = None
) -> bool:
    return _subtitle_operations_for_current_library().update_library_after_rename(
        video_path, old_subtitle_path, new_subtitle_path, resolved_lang
    )


def log_subprocess_stderr_line(prefix: str, line: str) -> None:
    """Map stderr lines to appropriate log levels, including subliminal-formatted entries."""
    message = str(line or "").strip()
    if not message:
        return

    match = re.match(r"^\[subliminal\]\s+([A-Za-z]+):\s*(.*)$", message)
    if match:
        level = match.group(1).upper()
        detail = match.group(2)
        lowered_detail = detail.lower()
        payload = f"{prefix} [subliminal] {detail}".rstrip()
        if level in {"ERROR", "CRITICAL"} and (
            "429" in lowered_detail or "too many requests" in lowered_detail or "rate limit" in lowered_detail
        ):
            log_subliminal.warning(payload)
            return
        if level == "DEBUG":
            log_subliminal.debug(payload)
        elif level == "INFO":
            log_subliminal.info(payload)
        elif level in {"WARNING", "WARN"}:
            log_subliminal.warning(payload)
        else:
            log_subliminal.error(payload)
        return

    lowered = message.lower()
    warning_tokens = ("warn", "warning", "deprecated", "retry", "rate limit", "timeout", "429", "too many requests")
    payload = f"{prefix} {message}".rstrip()
    if any(token in lowered for token in warning_tokens):
        log_download.warning(payload)
    else:
        log_download.error(payload)


def _archive_source_retry_snapshot(
    destination_item: Dict[str, Any],
    destination_provenance: Dict[str, Any],
    source_item: Mapping[str, Any],
    source_record_id: Any,
) -> None:
    """Keep a complete source retry item when a destination item wins a merge."""
    record_id = str(source_record_id or "").strip().lower()
    if not record_id:
        return
    snapshot = copy.deepcopy(dict(source_item))
    # Keep the snapshot on the moved provenance (the stable source record is
    # the provenance key) and on the destination retry item so multiple
    # merged source records remain independently recoverable after reload.
    destination_provenance["source_retry_snapshot"] = copy.deepcopy(snapshot)
    snapshots = destination_item.get("source_retry_snapshot")
    if not isinstance(snapshots, dict):
        snapshots = {}
        destination_item["source_retry_snapshot"] = snapshots
    snapshots[record_id] = snapshot


def reconcile_retry_history_after_scan(
    *,
    previous_library: Sequence[Dict[str, Any]],
    previous_retry: Dict[str, Any],
    scan_result: Dict[str, Any],
    scanned_files: Sequence[Dict[str, Any]],
    settings: Any,
    scan_settings_signature: Optional[str] = None,
) -> int:
    """Rekey only uniquely proven stale history before normal lifecycle pruning."""
    completed = scan_result.get("completed_scan_paths")
    incomplete = scan_result.get("incomplete_scan_paths")
    configured_roots = extract_paths(getattr(settings, "scan_paths", []), enabled_only=True)
    excluded_roots = extract_paths(getattr(settings, "excluded_scan_paths", []), enabled_only=True)
    if (
        int(scan_result.get("error_count", 0) or 0) > 0
        or scan_result.get("errors")
        or scan_result.get("scan_errors")
        or scan_result.get("error_paths")
        or scan_result.get("unprocessed_paths")
        or scan_result.get("unprocessed_media_paths")
    ):
        return 0
    if not scan_evidence_is_complete(
        configured_roots=configured_roots,
        completed_scan_paths=completed if isinstance(completed, list) else [],
        incomplete_scan_paths=incomplete if isinstance(incomplete, list) else ["incomplete"],
        cancelled=bool(scan_result.get("cancelled")),
        error_count=int(scan_result.get("error_count", 0) or 0),
        unprocessed_paths=(scan_result.get("unprocessed_paths") or scan_result.get("unprocessed_media_paths") or []),
        settings_signature=scan_settings_signature,
        current_signature=_inventory_settings_signature(settings_manager.get()),
    ):
        return 0
    scopes = scan_result.get("scan_scopes")
    if isinstance(scopes, list) and any(
        isinstance(scope, dict)
        and (str(scope.get("status") or "complete").lower() not in {"complete", "completed"} or int(scope.get("error_count", 0) or 0) > 0)
        for scope in scopes
    ):
        return 0
    completed_paths = [normalize_fs_path(str(path)) for path in completed or [] if str(path or "").strip()]

    def stale_path_is_proven(path_value: str) -> bool:
        normalized = normalize_fs_path(path_value)
        if not normalized or any(is_within(normalized, excluded) for excluded in excluded_roots):
            return False
        if not any(is_within(normalized, completed_path) for completed_path in completed_paths):
            return False
        # A successful scan scope must itself remain accessible when deciding
        # that a path is absent; a stat failure is not evidence of deletion.
        return all(os.path.isdir(completed_path) for completed_path in completed_paths)

    media_candidates = [
        {"path": str(file.get("path") or ""), "size": file.get("size"), "is_regular": True}
        for file in scanned_files
        if isinstance(file, dict) and str(file.get("path") or "").strip()
    ]
    subtitle_candidates: List[Dict[str, Any]] = []
    for file in scanned_files:
        if not isinstance(file, dict):
            continue
        media_path = str(file.get("path") or "").strip()
        for subtitle in file.get("subtitles") or []:
            if isinstance(subtitle, dict):
                subtitle_path = str(subtitle.get("path") or "").strip()
                language = canonical_language(subtitle.get("language")) or "und"
            else:
                subtitle_path = str(subtitle or "").strip()
                language = "und"
            if subtitle_path:
                subtitle_candidates.append({"media_path": media_path, "path": subtitle_path, "language": language})
    old_items = previous_retry.get("items") if isinstance(previous_retry, dict) else {}
    if not isinstance(old_items, dict):
        return 0
    candidate_state = copy.deepcopy(automation_retry_state)
    state_items = candidate_state.setdefault("items", {})
    retained_state = candidate_state.setdefault("retained_inventory", {})
    previous_library_by_path = {
        normalize_fs_path(str(item.get("path") or "")): item
        for item in previous_library
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    }
    # Preflight every claim before mutating any item.  This makes input order
    # irrelevant and lets us retain all histories when two sources claim one
    # destination.
    plans: List[Dict[str, Any]] = []
    for old_key, raw_item in sorted(old_items.items(), key=lambda item: normalize_fs_path(str(item[0]))):
        if not isinstance(raw_item, dict):
            continue
        old_path = normalize_fs_path(str(raw_item.get("path") or old_key or ""))
        if not old_path or not stale_path_is_proven(old_path) or _inventory_file_state(old_path) is not False:
            continue
        provenance_map = raw_item.get("subtitle_provenance") if isinstance(raw_item.get("subtitle_provenance"), dict) else {}
        for old_subtitle_key, raw_provenance in sorted(provenance_map.items(), key=lambda item: normalize_fs_path(str(item[0]))):
            old_subtitle = normalize_fs_path(str(old_subtitle_key or ""))
            if not old_subtitle or not stale_path_is_proven(old_subtitle) or _inventory_file_state(old_subtitle) is not False:
                continue
            provenance = normalize_subtitle_provenance_entry(raw_provenance, media_path=old_path, subtitle_path=old_subtitle)
            old_library = previous_library_by_path.get(old_path) or {}
            if isinstance(old_library, dict):
                identity = provenance.setdefault("media_identity", {})
                try:
                    snapshot_size = int(old_library.get("size"))
                except (TypeError, ValueError):
                    snapshot_size = 0
                if snapshot_size > 0 and not identity.get("size"):
                    identity["size"] = snapshot_size
                    identity["filename"] = Path(old_path).name
                for old_subtitle_entry in old_library.get("subtitles") or []:
                    if isinstance(old_subtitle_entry, dict) and normalize_fs_path(str(old_subtitle_entry.get("path") or "")) == old_subtitle:
                        provenance["bad_sync"] = bool(old_subtitle_entry.get("bad_sync", provenance.get("bad_sync", False)))
                        break
                snapshot = provenance.setdefault("media_snapshot", {})
                for key in ("display_name", "type", "modified_time"):
                    if snapshot.get(key) is None and old_library.get(key) is not None:
                        snapshot[key] = copy.deepcopy(old_library.get(key))
                if "search_overrides" in old_library and "search_overrides" not in snapshot:
                    snapshot["search_overrides"] = copy.deepcopy(old_library.get("search_overrides"))
            candidates = candidate_matches({
                "media_path": old_path,
                "subtitle_path": old_subtitle,
                "language": provenance.get("language") or "und",
                "media_identity": provenance.get("media_identity") or {"filename": Path(old_path).name, "size": None},
            }, media_candidates, subtitle_candidates)
            if len(candidates) != 1 or not candidate_is_high_confidence(
                {"media_identity": provenance.get("media_identity"), "language": provenance.get("language")}, candidates[0]
            ):
                continue
            destination = candidates[0]
            destination_media = normalize_fs_path(str(destination.get("media_path") or ""))
            destination_subtitle = normalize_fs_path(str(destination.get("subtitle_path") or ""))
            if destination_media == old_path and destination_subtitle == old_subtitle:
                continue
            plans.append({"source_media": old_path, "source_subtitle": old_subtitle, "destination_media": destination_media, "destination_subtitle": destination_subtitle, "provenance": provenance, "source_item": raw_item})
    claims: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for plan in plans:
        claims.setdefault((plan["destination_media"], plan["destination_subtitle"]), []).append(plan)
    # Snapshot correction authority once per destination media before any
    # subtitle-path group can create a retry item there.  Otherwise the first
    # relocated source would look like an existing destination correction to a
    # later language/source group and become an arbitrary winner.
    destination_correction_authority_by_media = {
        destination_media: (
            isinstance(state_items.get(destination_media), dict)
            and isinstance(state_items[destination_media].get("search_overrides"), dict)
        )
        for destination_media in {destination_key[0] for destination_key in claims}
    }
    moved_count = 0
    changed = False
    for destination_key, claim_group in sorted(claims.items()):
        claim_group.sort(key=lambda plan: (str(plan["provenance"].get("record_id") or ""), plan["source_media"], plan["source_subtitle"]))
        destination_media, destination_subtitle = destination_key
        destination_correction_authoritative = destination_correction_authority_by_media[destination_media]
        destination_item = state_items.get(destination_media)
        destination_map = destination_item.get("subtitle_provenance") if isinstance(destination_item, dict) and isinstance(destination_item.get("subtitle_provenance"), dict) else {}
        destination_existing = destination_map.get(destination_subtitle)
        multi_owner = len({str(plan["provenance"].get("record_id") or "") for plan in claim_group}) > 1
        conflicting = isinstance(destination_existing, dict) and str(destination_existing.get("record_id") or "") != str(claim_group[0]["provenance"].get("record_id") or "")
        for plan in claim_group:
            source_path = plan["source_media"]
            source_item = state_items.get(source_path) if isinstance(state_items.get(source_path), dict) else copy.deepcopy(plan["source_item"])
            source_item_snapshot = copy.deepcopy(source_item)
            source_map = source_item.get("subtitle_provenance") if isinstance(source_item.get("subtitle_provenance"), dict) else {}
            provenance = copy.deepcopy(plan["provenance"])
            source_map.pop(plan["source_subtitle"], None)
            if multi_owner or conflicting:
                retained_state[str(provenance.get("record_id"))] = {
                    "media_path": destination_media,
                    "subtitle_path": destination_subtitle,
                    "provenance": copy.deepcopy(provenance),
                    "destination_record_id": str(destination_existing.get("record_id") or "") if isinstance(destination_existing, dict) else None,
                    "status_reason": "destination_conflict",
                    "source_retry_snapshot": copy.deepcopy(plan["source_item"]),
                }
                changed = True
                if source_map:
                    source_item["subtitle_provenance"] = source_map
                    state_items[source_path] = source_item
                else:
                    state_items.pop(source_path, None)
                continue
            provenance["relinked_at"] = datetime.now().astimezone().isoformat()
            destination_target = state_items.get(destination_media)
            destination_had_item = isinstance(destination_target, dict)
            if destination_had_item:
                source_metadata = copy.deepcopy(source_item)
                source_metadata["subtitle_provenance"] = {}
                destination_target = merge_retry_items(
                    destination_target,
                    source_metadata,
                    destination_correction_authoritative=destination_correction_authoritative,
                )
            else:
                source_metadata = copy.deepcopy(source_item)
                source_metadata["subtitle_provenance"] = {}
                destination_target = source_metadata
            destination_target["path"] = destination_media
            destination_target.setdefault("subtitle_provenance", {})[destination_subtitle] = provenance
            if destination_had_item:
                _archive_source_retry_snapshot(
                    destination_target,
                    destination_target["subtitle_provenance"][destination_subtitle],
                    source_item_snapshot,
                    provenance.get("record_id"),
                )
            state_items[destination_media] = destination_target
            if source_map:
                source_item["subtitle_provenance"] = source_map
                state_items[source_path] = source_item
            elif source_path != destination_media:
                state_items.pop(source_path, None)
            candidate_state.setdefault("pending_library_repairs", {})[str(provenance["record_id"])] = {
                "source_media_path": source_path,
                "source_subtitle_path": plan["source_subtitle"],
                "expected_media_path": destination_media,
                "expected_subtitle_path": destination_subtitle,
                "bad_sync": bool(provenance.get("bad_sync", False)),
                "search_overrides": copy.deepcopy((provenance.get("media_snapshot") or {}).get("search_overrides")),
            }
            moved_count += 1
            changed = True
    if changed:
        with inventory_mutation_lock:
            with automation_retry_lock:
                automation_retry_state.clear()
                automation_retry_state.update(candidate_state)
                save_automation_retry_state_locked()
    return moved_count


def _record_scan_health(settings, paths, result):
    try:
        scan_health.record(settings_manager.settings_file, settings.scan_paths, paths, result)
    except Exception as exc:
        log_scan.warning(f"Could not save scan source health: {exc}")


def execute_scan_job(
    paths: List[str],
    batch_size: int,
    remove_missing: bool,
    prune_paths: Optional[List[str]] = None,
    force_refresh_metadata: bool = False,
    activity_mode: str = "manual",
    admission_reserved: bool = False,
    admission_owner: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a scan job and update library/progress status."""
    admission_owner = str(admission_owner or "scan").strip().lower() or "scan"
    # ``admission_reserved`` is also used for an internal rescan nested inside
    # an outer download reservation.  Only the owner that acquired the
    # reservation may release it.
    admission_claimed = bool(admission_reserved and admission_owner == "scan")
    try:
        ensure_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    except Exception:
        if admission_claimed:
            _finish_inventory_mutation(admission_owner)
        raise
    if not admission_reserved:
        with inventory_mutation_lock:
            admission_claimed = _try_acquire_runtime_admission_locked(admission_owner, "scan_running")
        if not admission_claimed:
            return {"success": False, "error": "Scan or download operation is already running", "busy": True}
    global scan_status
    progress_path = get_scan_progress_path()
    cancel_path = get_scan_cancel_path()
    clear_scan_cancel_flag()
    job_id = scan_status.get("job_id")

    scan_status.update({
        "running": True,
        "stage": "starting",
        "processed": 0,
        "total": 0,
        "found_count": 0,
        "error_count": 0,
        "current_path": None,
        "error": None,
        "cached_reused": 0,
        "rescanned": 0,
        "embedded_refined": 0,
        "embedded_probe_attempted": 0,
        "embedded_probe_success": 0,
        "embedded_probe_failed": 0,
        "embedded_probe_fallback": 0,
        "embedded_probe_unavailable": 0,
        "embedded_probe_skipped": 0,
        "scan_video_seconds": 0.0,
        "embedded_probe_seconds": 0.0,
        "embedded_refine_seconds": 0.0,
        "parse_fallback_count": 0,
        "parse_fallback_with_subtitles": 0,
        "parse_fallback_samples": [],
        "scan_error_samples": [],
        "last_summary": None
    })

    try:
        settings = settings_manager.get()
    except Exception:
        if admission_claimed:
            _finish_inventory_mutation(admission_owner)
        raise
    scan_settings_signature = _inventory_settings_signature(settings)
    effective_mode = get_effective_path_mode()
    media_root = normalize_media_root(settings.media_root)
    enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
    try:
        paths = validate_paths_for_mode(paths, effective_mode, media_root, "Scan")
        if prune_paths is not None:
            prune_paths = validate_paths_for_mode(prune_paths, effective_mode, media_root, "Scan")
    except HTTPException as exc:
        scan_status["running"] = False
        scan_status["stage"] = "error"
        scan_status["error"] = str(exc.detail)
        if admission_claimed:
            _finish_inventory_mutation(admission_owner)
        return {"success": False, "error": str(exc.detail)}

    min_size_bytes = max(0, settings.min_video_size_mb) * 1024 * 1024
    scan_scope = summarize_path_scope(paths)
    if str(activity_mode).strip().lower() == "auto":
        log_scan.activity(f"Automated scan started in {scan_scope}.")
    else:
        log_scan.activity(f"Scan started: scanning for new media items in {scan_scope}.")
    max_timeout_seconds = (
        settings.scan_timeout_deep_seconds
        if force_refresh_metadata
        else settings.scan_timeout_normal_seconds
    )
    stall_timeout_seconds = settings.scan_stall_timeout_seconds
    try:
        result = run_scan_script(
            paths=paths,
            progress_path=progress_path,
            batch_size=batch_size,
            job_id=job_id,
            cancel_path=cancel_path,
            min_size_bytes=min_size_bytes,
            ignored_paths=ignored_manager.get_all_paths(),
            excluded_paths=enabled_excluded_paths,
            embedded_subtitle_detection_enabled=settings.embedded_subtitle_detection_enabled,
            embedded_subtitle_parser_mode=settings.embedded_subtitle_parser_mode,
            detect_subdir_external_subtitles=settings.detect_subdir_external_subtitles,
            copy_subdir_subtitles_next_to_media=settings.copy_subdir_subtitles_next_to_media,
            desired_languages=settings.languages,
            coverage_rules=settings.subtitle_coverage,
            scan_metadata_cache_enabled=settings.scan_metadata_cache_enabled,
            scan_cache_ttl_days=settings.scan_cache_ttl_days,
            force_refresh_metadata=force_refresh_metadata,
            max_timeout_seconds=max_timeout_seconds,
            stall_timeout_seconds=stall_timeout_seconds,
            capture_all_scan_errors=str(settings.log_level or "").strip().upper() == "DEBUG",
        )
    except Exception as exc:
        result = {"success": False, "error": str(exc) or "Scan process failed"}
        scan_status.update({
            "running": False,
            "stage": "error",
            "error": result["error"],
            "last_run": datetime.now().isoformat(),
            "last_summary": None,
        })
        _record_scan_health(settings, paths, result)
        log_scan.error(f"[scan_job] Worker invocation failed: {exc}")
        if admission_claimed:
            _finish_inventory_mutation(admission_owner)
        return result

    if result.get('success'):
        try:
            previous_library_snapshot = library_manager.get_all()
            with automation_retry_lock:
                previous_retry_snapshot = copy.deepcopy(automation_retry_state)
            files = [f for f in (result.get('files', []) or []) if not ignored_manager.is_ignored(f.get('path', ''))]
            existing_paths = {
                str(item.get("path")).strip()
                for item in previous_library_snapshot
                if str(item.get("path") or "").strip()
            }
            returned_paths = [f['path'] for f in files]
            new_items = [media_label_from_file_entry(file_data) for file_data in files if file_data.get("path") not in existing_paths]
            rescanned_existing_labels = [
                media_label_from_file_entry(file_data)
                for file_data in files
                if file_data.get("path") in existing_paths
            ]
            inventory_mutation_lock.acquire()
            inventory_lock_acquired = True
            log_scan.info(f"[scan_job] Updating library with {len(files)} scanned file(s)")
            reconcile_retry_history_after_scan(
                previous_library=previous_library_snapshot,
                previous_retry=previous_retry_snapshot,
                scan_result=result,
                scanned_files=files,
                settings=settings,
                scan_settings_signature=scan_settings_signature,
            )
            update_library_batch_preserving_bad_sync(files)
            sync_retry_lifecycle_seen(files)
            # A prior repair may have durably moved retry metadata while its
            # library projection was interrupted.  Replay before any prune so
            # an old path cannot be removed before the projection is visible.
            _replay_pending_library_repairs(automation_retry_state.get("pending_library_repairs") or {})
            completed_scan_paths = result.get("completed_scan_paths")
            incomplete_scan_paths = result.get("incomplete_scan_paths")
            completion_metadata_valid = (
                isinstance(completed_scan_paths, list)
                and isinstance(incomplete_scan_paths, list)
                and all(isinstance(path, str) and path.strip() for path in completed_scan_paths)
                and all(isinstance(path, str) and path.strip() for path in incomplete_scan_paths)
            )
            if not result.get("cancelled") and completion_metadata_valid:
                if prune_paths is not None:
                    library_manager.remove_not_in_scan(
                        prune_paths,
                        returned_paths,
                        completed_scan_paths=completed_scan_paths,
                        incomplete_scan_paths=incomplete_scan_paths,
                    )
                elif remove_missing:
                    library_manager.remove_missing(
                        paths,
                        returned_paths,
                        completed_scan_paths=completed_scan_paths,
                    )
            inventory_mutation_lock.release()
            inventory_lock_acquired = False

            if files and not result.get("cancelled") and getattr(settings, "health_incremental", True):
                try:
                    # Use reconciled tracks so persisted Bad Sync marks survive a cached scan.
                    inventory = library_manager.get_all()
                    scanned = set(returned_paths)
                    health_store.begin("incremental")
                    processed = health_store.check([item for item in inventory if item["path"] in scanned],
                                                   inventory, cancelled=cancel_path.exists)
                    _project_health(inventory, processed)
                    if admission_owner == "scan":
                        _automatic_health_repair(processed, settings, cancel_path.exists)
                    if health_store.status.get("cancelled"):
                        result["cancelled"] = True
                except Exception as exc:
                    log_scan.error(f"Subtitle checks failed after scan: {exc}")

            candidate_count = int(result.get("candidate_count", scan_status.get("total", 0)) or 0)
            found_count = int(result.get("count", 0) or 0)
            error_count = int(result.get("error_count", 0) or 0)
            log_scan.activity(
                f"Scan completed: {found_count} media file(s) found from {candidate_count} "
                f"candidate file(s); {error_count} error(s)."
            )
            log_activity_media_lines(log_scan, prefix="New media item:", labels=new_items)
            rescanned_count = int(result.get("rescanned", 0) or 0)
            if rescanned_count > 0:
                if str(activity_mode).strip().lower() == "auto":
                    log_scan.activity(f"Media items rescanned: {rescanned_count}.")
                elif rescanned_existing_labels:
                    log_activity_media_lines(log_scan, prefix="Media item rescanned:", labels=rescanned_existing_labels)
                else:
                    log_scan.activity(f"Media items rescanned: {rescanned_count}.")
        except StorageUnavailableError as exc:
            if 'inventory_lock_acquired' in locals() and inventory_lock_acquired:
                inventory_mutation_lock.release()
            scan_status["running"] = False
            scan_status["stage"] = "error"
            scan_status["error"] = exc.reason
            scan_status["last_run"] = datetime.now().isoformat()
            scan_status["last_summary"] = None
            _record_scan_health(settings, paths, {"success": False, "error": exc.reason})
            log_scan.error(f"[scan_job] Persistent storage update failed: {exc.reason}")
            if admission_claimed:
                _finish_inventory_mutation(admission_owner)
            raise
        except Exception as exc:
            if 'inventory_lock_acquired' in locals() and inventory_lock_acquired:
                inventory_mutation_lock.release()
            log_scan.error(f"[scan_job] Failed to update library after scan: {exc}")
            result = {"success": False, "error": f"Library update failed: {exc}"}
    else:
        scan_status["error"] = result.get("error")

    _record_scan_health(settings, paths, result)
    scan_status["last_run"] = datetime.now().isoformat()
    scan_status["found_count"] = int(result.get("count", 0) or 0)
    scan_status["error_count"] = int(result.get("error_count", 0) or 0)
    scan_status["total"] = int(result.get("candidate_count", scan_status.get("total", 0)) or 0)
    scan_status["scan_error_samples"] = [
        str(item).strip() for item in (result.get("errors") or [])
        if str(item or "").strip()
    ]
    scan_status["parse_fallback_count"] = int(result.get("parse_fallback_count", 0) or 0)
    scan_status["parse_fallback_with_subtitles"] = int(result.get("parse_fallback_with_subtitles", 0) or 0)
    scan_status["parse_fallback_samples"] = [
        str(item).strip() for item in (result.get("parse_fallback_samples") or [])
        if str(item or "").strip()
    ]
    scan_status["cached_reused"] = int(result.get("cached_reused", 0) or 0)
    scan_status["rescanned"] = int(result.get("rescanned", 0) or 0)
    scan_status["embedded_refined"] = int(result.get("embedded_refined", 0) or 0)
    scan_status["embedded_probe_attempted"] = int(result.get("embedded_probe_attempted", 0) or 0)
    scan_status["embedded_probe_success"] = int(result.get("embedded_probe_success", 0) or 0)
    scan_status["embedded_probe_failed"] = int(result.get("embedded_probe_failed", 0) or 0)
    scan_status["embedded_probe_fallback"] = int(result.get("embedded_probe_fallback", 0) or 0)
    scan_status["embedded_probe_unavailable"] = int(result.get("embedded_probe_unavailable", 0) or 0)
    scan_status["embedded_probe_skipped"] = int(result.get("embedded_probe_skipped", 0) or 0)
    scan_status["scan_video_seconds"] = float(result.get("scan_video_seconds", 0.0) or 0.0)
    scan_status["embedded_probe_seconds"] = float(result.get("embedded_probe_seconds", 0.0) or 0.0)
    scan_status["embedded_refine_seconds"] = float(result.get("embedded_refine_seconds", 0.0) or 0.0)
    if result.get("success"):
        scan_status["last_summary"] = (
            f"Found {scan_status['found_count']}, errors {scan_status['error_count']}, "
            f"reused {scan_status['cached_reused']}, rescanned {scan_status['rescanned']}, "
            f"embedded refined {scan_status['embedded_refined']}, parse fallback {scan_status['parse_fallback_count']}, "
            f"fallback with subtitles {scan_status['parse_fallback_with_subtitles']}"
        )
    else:
        scan_status["last_summary"] = None
    if result.get("cancelled"):
        scan_status["stage"] = "cancelled"
    else:
        scan_status["stage"] = "done" if result.get("success") else "error"
    scan_status["running"] = False
    if result.get("success"):
        result["scan_summary"] = scan_status["last_summary"]

    scan_kind = "Deep Scan" if force_refresh_metadata else "Scan"
    scan_job_id = str(job_id or "n/a")
    scan_result_label = (
        "cancelled"
        if result.get("cancelled")
        else ("success" if result.get("success") else "error")
    )
    log_scan.info(
        f"[scan_marker] ===== SCAN END job_id={scan_job_id} type={scan_kind} result={scan_result_label} "
        f"reused={scan_status['cached_reused']} rescanned={scan_status['rescanned']} "
        f"embedded_refined={scan_status['embedded_refined']} ====="
    )
    if admission_claimed:
        _finish_inventory_mutation(admission_owner)
    return result


def run_automation_scan() -> None:
    """Background task for automation scan worker."""
    try:
        ensure_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    except StorageUnavailableError as exc:
        automation_scan_status['last_result'] = {"success": False, "storage_unavailable": True, "error": exc.reason}
        log_scheduler.error(f"Automation scan skipped: {exc.reason}")
        return
    if scan_status['running']:
        automation_scan_status['last_result'] = {'error': 'Scan already running'}
        log_scheduler.warning("Automation scan skipped: scan job already running")
        return
    if not _try_start_automation("scan"):
        if _is_runtime_running("download"):
            _queue_pending_automation("scan")
            automation_scan_status['last_result'] = {'deferred': True, 'reason': 'download_running'}
            log_scheduler.info("Automation scan deferred: download in progress (queued once)")
            return
        log_scheduler.warning("Automation scan skipped: another scan worker is already running")
        return

    automation_scan_status['running'] = True
    log_scheduler.info("Automation scan worker started")
    try:
        if _is_automation_stop_requested():
            automation_scan_status['last_result'] = {'cancelled': True, 'reason': 'stop_requested'}
            log_scheduler.info("Automation scan cancelled before start due to stop request")
            return

        settings = settings_manager.get()
        enabled_scan_paths = extract_paths(settings.scan_paths, enabled_only=True)
        if not enabled_scan_paths:
            automation_scan_status['last_result'] = {'error': 'No scan paths configured'}
            log_scheduler.warning("Automation scan skipped: no enabled scan paths")
            return

        existing_paths = {
            str(item.get("path")).strip()
            for item in library_manager.get_all()
            if str(item.get("path") or "").strip()
        }
        scan_status['job_id'] = f"auto-scan-{uuid.uuid4().hex[:8]}"
        write_scan_progress(get_scan_progress_path(), {
            "job_id": scan_status["job_id"],
            "stage": "queued",
            "processed": 0,
            "total": 0,
            "current_path": None,
            "error": None
        })
        scan_result = execute_scan_job(
            paths=enabled_scan_paths,
            batch_size=settings.scan_batch_size,
            remove_missing=False,
            prune_paths=enabled_scan_paths,
            force_refresh_metadata=False,
            activity_mode="auto",
            admission_reserved=True,
        )
        if "error" in scan_result:
            automation_scan_status['last_result'] = scan_result
            log_scheduler.error(f"Automation scan failed: {scan_result.get('error')}")
            return

        scanned_paths = [
            str(file_data.get("path")).strip()
            for file_data in (scan_result.get("files") or [])
            if str(file_data.get("path") or "").strip()
        ]
        new_paths = [path for path in scanned_paths if path not in existing_paths]
        if new_paths:
            enqueue_priority_paths(new_paths)
            log_scheduler.info(f"Automation scan discovered {len(new_paths)} new item(s) for download priority")

        was_cancelled = bool(scan_result.get("cancelled"))
        automation_scan_status['last_result'] = {
            "success": not was_cancelled,
            "cancelled": was_cancelled,
            "count": int(scan_result.get("count", 0) or 0),
            "new_items": len(new_paths),
            "timestamp": datetime.now().isoformat(),
        }
        if was_cancelled:
            log_scheduler.info("Automation scan cancelled by stop request")
    finally:
        automation_scan_status['running'] = False
        automation_scan_status['last_run'] = datetime.now().isoformat()
        _finish_automation("scan")
        _clear_automation_stop_requested()
        log_scheduler.info(
            f"Automation scan worker finished; next scheduled run={next_scheduled_run_text('automation_scan_')}"
        )
        if _pop_pending_automation("download"):
            log_scheduler.info("Automation download resumed from queued request after scan completion")
            _start_deferred_automation_worker(run_automation_download, "automation-download-deferred")


def run_automation_download() -> None:
    """Background task for automation subtitle download worker."""
    try:
        ensure_storage_ready("settings", "library", "ignored", "automation", "automation_retry", "provider_runtime")
    except StorageUnavailableError as exc:
        automation_download_status['last_result'] = {"success": False, "storage_unavailable": True, "error": exc.reason}
        log_scheduler.error(f"Automation download skipped: {exc.reason}")
        return
    if scan_status['running']:
        if _is_runtime_running("scan"):
            _queue_pending_automation("download")
            automation_download_status['last_result'] = {'deferred': True, 'reason': 'scan_running'}
            log_scheduler.info("Automation download deferred: scan in progress (queued once)")
            return
        automation_download_status['last_result'] = {'error': 'Scan already running'}
        log_scheduler.warning("Automation download skipped: scan job already running")
        return
    if not _try_start_automation("download"):
        if _is_runtime_running("scan"):
            _queue_pending_automation("download")
            automation_download_status['last_result'] = {'deferred': True, 'reason': 'scan_running'}
            log_scheduler.info("Automation download deferred: scan in progress (queued once)")
            return
        log_scheduler.warning("Automation download skipped: another download worker is already running")
        return

    automation_download_status['running'] = True
    log_scheduler.info("Automation download worker started")
    try:
        if _is_automation_stop_requested():
            automation_download_status['last_result'] = {'cancelled': True, 'reason': 'stop_requested'}
            log_scheduler.info("Automation download cancelled before start due to stop request")
            return

        settings = settings_manager.get()
        media_items = [item for item in library_manager.get_all() if isinstance(item, dict)]
        all_paths = [
            str(item.get("path")).strip()
            for item in media_items
            if str(item.get("path") or "").strip()
        ]
        state = prune_priority_paths(all_paths)
        selection_now_ts = time.time()
        queue_records, normalized_requested = _collect_download_queue_records(
            settings,
            media_items=media_items,
            now_ts=selection_now_ts,
        )
        _apply_download_retry_lifecycle(
            queue_records=queue_records,
            media_items=media_items,
            settings=settings,
            now_ts=selection_now_ts,
        )
        # Retirement is already projected at selection_now_ts. Applying the
        # lifecycle only records that decision and fills in identity metadata.
        selected_record_by_path, selected_paths, next_state = _plan_download_batch(
            queue_records,
            state,
            settings.automation_download_max_items_per_run,
        )
        save_automation_state(next_state)

        batch_id = uuid.uuid4().hex[:8]
        batch_started = time.monotonic()
        if not selected_paths:
            result = {
                "success": True,
                "message": "No files are currently eligible for automated subtitle download",
                "processed": 0,
                "successful": 0,
                "partial": 0,
                "failed": 0,
                "results": [],
                "skipped_embedded": 0,
                "skipped_paths": [],
                "requested_languages": normalized_requested,
                "batch_id": batch_id,
                "elapsed_seconds": round(time.monotonic() - batch_started, 3),
                "provider_summary": {},
                "group_summaries": [],
                "timestamp": datetime.now().isoformat(),
            }
            automation_download_status['last_result'] = result
            log_scheduler.info("Automation download completed: no eligible items")
            return

        if _is_automation_stop_requested():
            automation_download_status['last_result'] = {
                "success": False,
                "cancelled": True,
                "message": "Automation stop requested",
                "processed": 0,
                "requested_languages": normalized_requested,
                "batch_id": batch_id,
                "elapsed_seconds": round(time.monotonic() - batch_started, 3),
                "timestamp": datetime.now().isoformat(),
            }
            log_scheduler.info("Automation download cancelled before provider requests due to stop request")
            return

        if settings.automation_download_dry_run:
            log_scheduler.activity(
                f"Automated subtitle download dry-run selected {len(selected_paths)} item(s) "
                f"[languages: {format_language_tokens(normalized_requested)}]."
            )
            for path in selected_paths[:ACTIVITY_ITEM_LOG_CAP]:
                log_download.activity(f"Dry-run: would download subtitles for {humanize_media_label(path)}.")
            if len(selected_paths) > ACTIVITY_ITEM_LOG_CAP:
                log_download.activity(
                    f"Dry-run: {len(selected_paths) - ACTIVITY_ITEM_LOG_CAP} additional item(s) selected."
                )
            result = {
                "success": True,
                "dry_run": True,
                "message": "Dry-run completed",
                "processed": len(selected_paths),
                "successful": 0,
                "partial": 0,
                "failed": 0,
                "results": [],
                "skipped_embedded": 0,
                "skipped_paths": [],
                "requested_languages": normalized_requested,
                "batch_id": batch_id,
                "elapsed_seconds": round(time.monotonic() - batch_started, 3),
                "provider_summary": {},
                "group_summaries": [],
                "selected_paths": selected_paths,
                "timestamp": datetime.now().isoformat(),
            }
            automation_download_status['last_result'] = result
            return

        grouped: Dict[Tuple[str, ...], List[str]] = {}
        skipped_paths: List[str] = []
        for selected_path in selected_paths:
            record = selected_record_by_path.get(str(selected_path).strip())
            if not record:
                continue
            eligible_languages = tuple(normalize_requested_languages(record.get("eligible_languages") or []))
            if not eligible_languages:
                skipped_paths.append(selected_path)
                continue
            grouped.setdefault(eligible_languages, []).append(selected_path)
        if not grouped:
            result = {
                "success": True,
                "message": "No files are currently eligible for automated subtitle download",
                "processed": 0,
                "successful": 0,
                "partial": 0,
                "failed": 0,
                "results": [],
                "skipped_embedded": len(skipped_paths),
                "skipped_paths": skipped_paths,
                "requested_languages": normalized_requested,
                "batch_id": batch_id,
                "elapsed_seconds": round(time.monotonic() - batch_started, 3),
                "provider_summary": {},
                "group_summaries": [],
                "timestamp": datetime.now().isoformat(),
            }
            automation_download_status['last_result'] = result
            return

        auto_download_item_count = sum(len(paths_for_group) for paths_for_group in grouped.values())
        existing_provenance_by_target_path = collect_existing_provenance_by_target_path(selected_paths)
        log_scheduler.activity(
            f"Automated subtitle download started for {auto_download_item_count} item(s) "
            f"[languages: {format_language_tokens(normalized_requested)}]."
        )
        group_results: List[Dict[str, Any]] = []
        group_summaries: List[Dict[str, Any]] = []
        cancelled = False
        for group_index, (missing_languages, paths_for_group) in enumerate(grouped.items(), start=1):
            if _is_automation_stop_requested():
                cancelled = True
                break
            group_batch_id = f"{batch_id}-g{group_index:02d}"
            languages_token = ",".join(missing_languages) or "none"
            log_download.debug(
                "[download_group] "
                f"batch_id={batch_id} mode=auto group_index={group_index} "
                f"group_batch_id={group_batch_id} languages={languages_token} "
                f"path_count={len(paths_for_group)}"
            )
            download_config = build_download_config(
                paths_for_group,
                missing_languages,
                settings,
                max_items=None,
                batch_id=group_batch_id,
                mode="auto",
                overwrite_existing=False,
                overwrite_paths=[],
                existing_provenance_by_target_path=existing_provenance_by_target_path,
            )
            group_result = run_download_script(download_config)
            if group_result.get("cancelled"):
                if group_result.get("results"):
                    group_results.append(group_result)
                cancelled = True
                break
            if 'error' in group_result:
                update_retry_state_from_group_results(
                    mode="auto", batch_id=batch_id, requested_languages=normalized_requested,
                    group_results=[*group_results, group_result],
                    apply_backoff=bool(settings.automation_download_backoff_enabled),
                )
                automation_download_status['last_result'] = group_result
                log_scheduler.error(f"Automation download failed during download stage: {group_result.get('error')}")
                return
            group_results.append(group_result)
            group_summary = summarize_download_group(
                group_index=group_index,
                group_batch_id=group_batch_id,
                languages=missing_languages,
                path_count=len(paths_for_group),
                result=group_result,
            )
            group_summaries.append(group_summary)
            log_download.debug(
                "[download_group] "
                f"batch_id={batch_id} mode=auto group_index={group_index} "
                f"group_batch_id={group_batch_id} processed={group_summary['processed']} "
                f"successful={group_summary['successful']} partial={group_summary['partial']} "
                f"failed={group_summary['failed']} "
                f"elapsed_seconds={group_summary['elapsed_seconds']:.3f}"
            )

        if cancelled:
            update_retry_state_from_group_results(
                mode="auto", batch_id=batch_id, requested_languages=normalized_requested,
                group_results=group_results, apply_backoff=bool(settings.automation_download_backoff_enabled),
            )
            automation_download_status['last_result'] = {
                **merge_download_results(group_results, skipped_paths),
                "success": False,
                "cancelled": True,
                "message": "Automation stop requested",
                "requested_languages": normalized_requested,
                "batch_id": batch_id,
                "elapsed_seconds": round(time.monotonic() - batch_started, 3),
                "provider_summary": merge_provider_summaries(group_results),
                "group_summaries": group_summaries,
                "timestamp": datetime.now().isoformat(),
            }
            log_scheduler.info("Automation download cancelled by stop request")
            return

        download_result = merge_download_results(group_results, skipped_paths)
        download_result["requested_languages"] = normalized_requested
        download_result["batch_id"] = batch_id
        download_result["elapsed_seconds"] = round(time.monotonic() - batch_started, 3)
        download_result["provider_summary"] = merge_provider_summaries(group_results)
        download_result["group_summaries"] = group_summaries
        update_retry_state_from_group_results(
            mode="auto",
            batch_id=batch_id,
            requested_languages=normalized_requested,
            group_results=group_results,
            apply_backoff=bool(settings.automation_download_backoff_enabled),
        )
        automation_download_status['last_result'] = download_result
        log_scheduler.info(
            f"Automation download summary: batch_id={batch_id} processed={download_result.get('processed', 0)} "
            f"successful={download_result.get('successful', 0)} partial={download_result.get('partial', 0)} "
            f"failed={download_result.get('failed', 0)} skipped_embedded={download_result.get('skipped_embedded', 0)} "
            f"elapsed_seconds={download_result.get('elapsed_seconds', 0.0):.3f}"
        )

        unique_rescan_paths = list(dict.fromkeys(collect_successful_result_paths(group_results)))
        if download_result.get('success') and unique_rescan_paths:
            scan_status['job_id'] = f"auto-rescan-{uuid.uuid4().hex[:8]}"
            write_scan_progress(get_scan_progress_path(), {
                "job_id": scan_status["job_id"],
                "stage": "queued",
                "processed": 0,
                "total": 0,
                "current_path": None,
                "error": None
            })
            execute_scan_job(
                paths=unique_rescan_paths,
                batch_size=settings.scan_batch_size,
                remove_missing=True,
                force_refresh_metadata=True,
                activity_mode="auto",
                admission_reserved=True,
                admission_owner="download",
            )
    finally:
        automation_download_status['running'] = False
        automation_download_status['last_run'] = datetime.now().isoformat()
        _finish_automation("download")
        _clear_automation_stop_requested()
        log_scheduler.info(
            f"Automation download worker finished; next scheduled run={next_scheduled_run_text('automation_download_')}"
        )
        if _pop_pending_automation("scan"):
            log_scheduler.info("Automation scan resumed from queued request after download completion")
            _start_deferred_automation_worker(run_automation_scan, "automation-scan-deferred")


def _register_automation_jobs(
    *,
    key: str,
    schedule_text: str,
    worker_fn: Any,
    field_name: str,
) -> List[Dict[str, Any]]:
    return automation_scheduler.register_jobs(
        key=key,
        schedule_text=schedule_text,
        worker_fn=worker_fn,
        field_name=field_name,
    )


def _iter_jobs_for_automation_key(key: str) -> List[Any]:
    return automation_scheduler.iter_jobs(key)


def _remove_jobs_for_automation_key(key: str) -> None:
    automation_scheduler.remove_jobs(key)


def _configure_automation_jobs_for_key(
    *,
    key: str,
    enabled: bool,
    schedule_text: str,
    worker_fn: Any,
    field_name: str,
) -> int:
    return automation_scheduler.configure_key(
        key=key,
        field_name=field_name,
        enabled=enabled,
        schedule_text=schedule_text,
        worker_fn=worker_fn,
    )


def register_dashboard_summary_refresh_job() -> None:
    try:
        scheduler.add_job(
            refresh_dashboard_summary_job,
            "interval",
            seconds=1,
            id="dashboard_summary_refresh",
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
    except Exception as exc:
        log_scheduler.error(f"Dashboard summary refresh job could not be registered: {exc}")


class HealthSelection(BaseModel):
    tickets: list[StrictStr] = Field(min_length=1, max_length=100)


def _project_health(media, processed):
    records = health_store.snapshot().get("records", {})
    updates = []
    for item in media:
        changed = False
        for key, _, track in health_checks.targets([item]):
            if key not in processed:
                continue
            row = records.get(key, {})
            problem = row.get("status") == "confirmed" and row.get("reason") != "bad_sync"
            if bool(track.get("health_problem")) != problem:
                if problem:
                    track["health_problem"] = True
                else:
                    track.pop("health_problem", None)
                changed = True
        if changed:
            updates.append(item)
    if updates:
        library_manager.update_batch(updates)


def _refresh_health_target(video, path, operation):
    # Recheck just-installed stable bytes. A damaged health cache must not
    # prevent the durable library and provenance transaction from finishing.
    try:
        key = health_checks.item_key(str(video), str(path))
        prior = health_store.snapshot().get("records", {}).get(key)
        if not prior and operation not in {"repair", "sync"}:
            return
        media = library_manager.get_by_path(video)
        track = find_external_subtitle_for_media(media, str(path)) if media else None
        if not track:
            return
        updated, _ = health_checks.check_one(media, track, prior, published=True)
        repair_message = "Removed extra UTF-8 BOMs" if prior and prior.get("reason") == "duplicate_bom" else "Repaired timestamp"
        message = {"repair": repair_message, "sync": "Adjusted timing",
                   "restore": "Restored backup"}.get(operation, "Replaced subtitle")
        if operation == "mark":
            data = health_store.snapshot()
            health_store.save({**data, "records": {**data["records"], key: updated}})
        else:
            health_store.outcome({"id": key}, message, updated=updated)
        _project_health([media], {key})
    except Exception as exc:
        log_storage.error(f"Could not refresh subtitle finding: {exc}")


def _repair_health_item(row, settings, automatic):
    video, path, lang = row["video"], row["path"], row["language"]
    media = library_manager.get_by_path(video)
    backup = _subtitle_backup_metadata(video, path)
    entry, provenance = backup["entry"], backup.get("provenance") or {}
    if not media or not entry or ignored_manager.is_ignored(video):
        return "Removed or ignored subtitle"
    if (entry.get("source", "local") != "local" or "forced" in (entry.get("normalized_flags") or [])
            or health_checks.language_key(entry.get("language") or "") != lang
            or bool(entry.get("bad_sync")) != row["bad_sync"]):
        return "Protected companion or changed track"
    if (settings.automation_download_dry_run or not settings.automation_replace_if_better_score
            or not settings.subtitle_coverage.external_text):
        return "Writes disabled or dry run"
    if automatic and (provenance.get("published_digest") != row.get("digest")
                      or not provenance.get("provider") or provenance.get("edited")):
        return "Manual or edited file. Preview before repairing."
    if row["action"] == "repair":
        output = subtitle_edits.repair(row)
        subtitle_edits.publish(row, output, backup, "repair", cancelled=health_store.stop.is_set)
    else:
        if not lang or lang not in settings.languages or not settings.providers:
            return "Check configured languages and providers"
        if automatic and not settings.automation_download_enabled:
            return "Automatic downloads disabled"
        config = build_download_config([video], [lang], settings, mode="auto",
            existing_provenance_by_target_path=collect_existing_provenance_by_target_path([video]))
        config["expected_video_version"] = video_fingerprint(video)
        subtitle_edits.source_bytes(row)
        target = {"path": path, "health_digest": row["digest"], "duration": row.get("duration")}
        marked = config.get("recovery_targets", {}).get(video, {}).get(lang, {})
        if row["reason"] == "bad_sync" and marked.get("path") == path:
            target["fingerprint"] = marked.get("fingerprint")
        config["recovery_targets"] = {video: {lang: target}}
        config["health_job"] = True
        result = run_download_script(config)
        if not any(item.get("details") for item in result.get("results", [])):
            return "No validated replacement. Original retained."
    return None


def _repair_health_batch(rows, settings, *, automatic=False, cancelled=lambda: False):
    results = []
    health_store.status.update(mode="recovery", running=True, total=len(rows), done=0, reused=0)
    try:
        for row in rows:
            if health_store.stop.is_set() or cancelled() or subtitle_recovery_failed:
                health_store.status.update(cancelled=True)
                break
            try:
                reason = _repair_health_item(row, settings, automatic)
            except (OSError, ValueError, HTTPException) as exc:
                log_storage.warning(f"Health repair not completed: {exc}")
                reason = "File changed, unavailable or unsafe to repair"
            finally:
                _recover_subtitles()
            if reason:
                health_store.outcome(row, reason)
            latest = health_store.snapshot().get("outcomes", {}).get(row["id"], {})
            results.append({"path": row["path"], "message": reason or latest.get("message", "Check pending")})
            health_store.status["done"] = len(results)
        return {"results": results, "cancelled": health_store.status.get("cancelled", False)}
    finally:
        health_store.status.update(running=False, finished=time.time())


def _automatic_health_repair(processed, settings, cancelled=lambda: False):
    if (not processed or not getattr(settings, "health_repair_enabled", False)
            or settings.automation_download_dry_run or not settings.automation_replace_if_better_score
            or not settings.subtitle_coverage.external_text or health_store.stop.is_set() or cancelled()):
        return
    ensure_storage_ready("settings", "library", "ignored", "automation_retry")
    rows = []
    for row in health_checks.review_rows(health_store.snapshot()):
        # Bad Sync uses the ordinary retry worklist with its existing backoff.
        if row["id"] not in processed or row["status"] != "confirmed" or row["bad_sync"]:
            continue
        if row.get("outcome", {}).get("message") == "Restored backup":
            continue
        if time.time() - row.get("outcome", {}).get("time", 0) < 86400:
            continue
        rows.append(row)
    rows.sort(key=lambda r: r.get("outcome", {}).get("time", 0))
    if rows:
        _repair_health_batch(rows[:min(10, settings.automation_download_max_items_per_run)], settings,
                             automatic=True, cancelled=cancelled)


@app.post("/api/subtitles/health/repair")
def repair_health(selection: HealthSelection):
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    with _runtime_mutation_reservation("health") as acquired:
        if not acquired:
            raise HTTPException(409, "Another operation is running.")
        rows = _selected_health_rows(selection)
        if len(rows) > 10 or any(r["status"] != "confirmed" for r in rows):
            raise HTTPException(422, "Choose up to 10 confirmed problems per repair.")
        settings = settings_manager.get()
        health_store.begin("recovery")
        return _repair_health_batch(rows, settings)


def _deep_health_worker():
    try:
        settings = settings_manager.get()
        media = [row for row in library_manager.get_all() if not ignored_manager.is_ignored(row["path"])]
        processed = health_store.check(media, media, limit=settings.automation_health_max_items,
                                       ffprobe=resolve_ffprobe_status().get("path"))
        _project_health(media, processed)
        _automatic_health_repair(processed, settings)
        _queue_deep_sync(processed, settings)
    except Exception as exc:
        health_store.status.update(error="Deep check failed. See the system log.")
        log_scheduler.error(f"Deep health check failed: {exc}")
    finally:
        health_store.status.update(running=False)
        _finish_inventory_mutation("health")


def run_deep_health():
    ensure_storage_ready("settings", "library", "ignored")
    if not _try_start_inventory_mutation("health"):
        log_scheduler.info("Deep health check skipped while busy")
        return False
    health_store.begin("deep")
    try:
        _start_deferred_automation_worker(_deep_health_worker, "deep-health")
    except Exception:
        health_store.status.update(running=False)
        _finish_inventory_mutation("health")
        raise
    return True


@app.get("/api/subtitles/health")
def health_page(status: str = Query("all", pattern="^(all|healthy|review|confirmed|pending|accepted|recovered)$"),
                page: int = Query(1, ge=1), size: int = Query(25, ge=1, le=100),
                query: str = Query("", max_length=200)):
    return health_checks.page(health_store.snapshot(), status, page, size, query)


def _selected_health_rows(selection):
    tickets = set(selection.tickets)
    rows = [r for r in health_checks.review_rows(health_store.snapshot()) if r["ticket"] in tickets]
    if len(rows) != len(tickets):
        raise HTTPException(409, "Findings have changed. Refresh and select again.")
    for row in rows:
        video = library_manager.get_by_path(row["video"])
        if not video or ignored_manager.is_ignored(row["video"]) or not find_external_subtitle_for_media(video, row["path"]):
            raise HTTPException(409, "Subtitle is no longer in the active library.")
        try:
            if (not row.get("digest") or subtitle_health.identity(row["video"]) != row["video_id"]
                    or subtitle_health.identity(row["path"]) != row["file_id"]
                    or subtitle_recovery.digest(row["path"]) != row["digest"]):
                raise HTTPException(409, "File changed. Check subtitle health again.")
        except OSError:
            raise HTTPException(409, "File unavailable. Check subtitle health again.")
    return rows


@app.post("/api/subtitles/health/preview")
def preview_health(selection: HealthSelection):
    rows = _selected_health_rows(selection)
    return {"items": rows}


@app.post("/api/subtitles/health/accept")
def accept_health(selection: HealthSelection, reopen: bool = False):
    with _runtime_mutation_reservation("health") as acquired:
        if not acquired:
            raise HTTPException(409, "Another job is running.")
        rows = _selected_health_rows(selection)
        if any(r["status"] not in ("review", "accepted") for r in rows):
            raise HTTPException(409, "Only review findings can be marked acceptable.")
        data = health_store.snapshot()
        accepted = dict(data.get("accepted", {}))
        for row in rows:
            if reopen:
                accepted.pop(row["id"], None)
            else:
                accepted[row["id"]] = row["ticket"]
        health_store.save({**data, "accepted": accepted})
        return {"updated": len(rows)}


@app.get("/api/subtitles/health/status")
def health_status():
    return dict(health_store.status)


@app.post("/api/subtitles/health/run")
def start_deep_health():
    if not run_deep_health():
        raise HTTPException(409, "A scan, download or subtitle operation is running.")
    return health_status()


@app.post("/api/subtitles/health/stop")
def stop_health():
    health_store.stop.set()
    return health_status()


def _queue_sync_after_search(config, result, versions):
    if (result.get("error") or result.get("cancelled") or result.get("timed_out_count")
            or result.get("provider_skipped_cooldown_count")):
        return
    additions = []
    for item in result.get("results") or []:
        video = item.get("path")
        for lang in item.get("exhausted_languages") or []:
            target = config.get("recovery_targets", {}).get(video, {}).get(lang)
            if not target or not target.get("fingerprint") or video not in versions:
                continue
            try:
                row, _ = _timing_source(SubtitleSyncIntentRequest(video_path=video, subtitle_path=target["path"]))
                if (row["bad_sync"] and row["video_id"] == versions[video]
                        and target.get("health_digest", row["digest"]) == row["digest"]
                        and subtitle_file_fingerprint(row["path"], lang) == target["fingerprint"]):
                    additions.append((row, True))
            except HTTPException:
                continue
    if additions:
        sync_store.update_queue(additions)


def _queue_deep_sync(processed, settings):
    if not settings.automation_sync_enabled or not processed or health_store.stop.is_set():
        return
    data = health_store.snapshot()
    additions = []
    duplicates = set(data.get("duplicates", []))
    for key in sorted(processed):
        record = data["records"].get(key)
        if (not record or key in duplicates or record["source"] != "local" or record["bad_sync"]
                or record["status"] != "healthy" or record["language"] not in settings.languages):
            continue
        row = {k: record[k] for k in ("video", "path", "language", "bad_sync", "video_id", "file_id", "digest")}
        row["version"] = subtitle_timing.version(row)
        additions.append((row, False))
    sync_store.update_queue(additions)


def _sync_one(job, settings):
    row, raw = _timing_source(SubtitleSyncIntentRequest(video_path=job["video"], subtitle_path=job["path"]))
    if job["version"] != row["version"] or job["recovery"] != row["bad_sync"]:
        return "File or mark changed. Check again."
    proposal = sync_store.analyze(row, raw, resolve_ffprobe_status().get("path"), settings.sync_timeout_seconds)
    if proposal["status"] != "proposed":
        return proposal["reason"]
    explanation = f'{proposal["correction"]} {proposal["offset_ms"]:+} ms. Preview in the player.'
    if not job["recovery"] or sync_store.stop.is_set() or not settings.sync_apply_enabled:
        return explanation
    # Re-read policy after analysis. Only a previously unsuccessful search
    # for the same marked provider file may authorize an unattended edit.
    current = settings_manager.get()
    if (not current.sync_apply_enabled or not current.automation_download_enabled
            or current.automation_download_dry_run or not current.automation_replace_if_better_score
            or not current.subtitle_coverage.external_text or row["language"] not in current.languages):
        return explanation
    media = require_library_media_item(row["video"])
    targets = bad_sync_targets(media, [row["language"]], current.subtitle_coverage)
    target = targets.get(row["language"]) or {}
    backup = _subtitle_backup_metadata(row["video"], row["path"])
    provenance = backup.get("provenance") or {}
    if (target.get("path") != row["path"] or not target.get("fingerprint")
            or target["fingerprint"] != subtitle_file_fingerprint(row["path"], row["language"])
            or provenance.get("published_digest") != row["digest"] or not provenance.get("provider")
            or provenance.get("edited") or not proposal.get("duration")):
        return "Manual review required. " + explanation
    raw = subtitle_edits.source_bytes(row)
    output = subtitle_sync.verified_output(row, raw, proposal)
    fmt = Path(row["path"]).suffix.lower()[1:]
    if (fmt not in {"srt", "ass", "ssa"} or subtitle_health.analyze_bytes(
            output, fmt, row["language"], proposal["duration"])["status"] != "healthy"):
        return "Corrected output requires review."
    subtitle_edits.publish(row, output, backup, "sync", cancelled=sync_store.stop.is_set)
    _recover_subtitles()
    return "Metadata recovery pending" if subtitle_recovery_failed else "Timing corrected and backed up"


def _sync_worker():
    try:
        settings = settings_manager.get()
        jobs = [(key, job) for key, job in sync_store.pending() if job.get("retry_at", 0) <= time.time()]
        jobs = jobs[:min(10 if settings.sync_apply_enabled else 100, settings.automation_sync_max_items)]
        sync_store.status.update(total=len(jobs))
        for key, job in jobs:
            if sync_store.stop.is_set() or subtitle_recovery_failed:
                break
            retry = False
            try:
                message = _sync_one(job, settings)
            except HTTPException as exc:
                message = "File unavailable or no longer active."
                retry = exc.status_code != 404
            except (OSError, ValueError) as exc:
                message = "Analysis unavailable or unsafe. Original retained."
                log_scheduler.warning(f"Sync analysis skipped: {exc}")
                retry = True
            if sync_store.stop.is_set():
                break
            sync_store.finish(key, job, message, retry=retry)
            sync_store.status["done"] += 1
    except Exception as exc:
        log_scheduler.error(f"Sync job failed: {exc}")
        sync_store.status["error"] = "Synchronization failed. See the system log."
    finally:
        sync_store.status.update(running=False, cancelled=sync_store.stop.is_set())
        _finish_inventory_mutation("sync")


def run_sync_job():
    ensure_storage_ready("settings", "library", "ignored", "automation_retry")
    if not _try_start_inventory_mutation("sync"):
        log_scheduler.info("Sync job skipped while busy")
        return False
    sync_store.stop.clear()
    sync_store.status = {"running": True, "mode": "queue", "done": 0, "total": 0}
    try:
        _start_deferred_automation_worker(_sync_worker, "subtitle-sync")
    except Exception:
        sync_store.status["running"] = False
        _finish_inventory_mutation("sync")
        raise
    return True


@app.get("/api/subtitles/sync/status")
def sync_status():
    data = sync_store.snapshot()
    return dict(sync_store.status, pending=len(data.get("queue", {})), history=data.get("history", [])[:10])


@app.post("/api/subtitles/sync/run")
def start_sync():
    if not run_sync_job():
        raise HTTPException(409, "Another operation is running.")
    return sync_status()


@app.post("/api/subtitles/sync/stop")
def stop_sync():
    sync_store.stop.set()
    return sync_status()


def update_scheduler(changed_domains: Optional[Set[str]] = None, emit_logs: bool = True):
    """Update split automation scheduler jobs based on current settings."""
    try:
        settings = settings_manager.get()
    except StorageUnavailableError as exc:
        _remove_jobs_for_automation_key("scan")
        _remove_jobs_for_automation_key("download")
        _remove_jobs_for_automation_key("health")
        _remove_jobs_for_automation_key("sync")
        log_scheduler.error(f"Scheduler disabled: {exc.reason}")
        return
    dependency_errors = collect_storage_diagnostics()
    if dependency_errors:
        _remove_jobs_for_automation_key("scan")
        _remove_jobs_for_automation_key("download")
        _remove_jobs_for_automation_key("health")
        _remove_jobs_for_automation_key("sync")
        log_scheduler.error("Scheduler disabled because authoritative JSON storage is unavailable")
        return
    if changed_domains is None:
        normalized_domains = {"scan", "download", "health", "sync"}
    else:
        normalized_domains = {str(domain).strip().lower() for domain in changed_domains}

    if "sync" in normalized_domains:
        try:
            _configure_automation_jobs_for_key(
                key="sync", enabled=getattr(settings, "automation_sync_enabled", False),
                schedule_text=getattr(settings, "automation_sync_schedule", ""),
                worker_fn=run_sync_job, field_name="automation_sync_schedule")
        except HTTPException as exc:
            log_scheduler.error(f"Sync schedule invalid: {exc.detail}")

    if "health" in normalized_domains:
        try:
            _configure_automation_jobs_for_key(
                key="health", enabled=getattr(settings, "automation_health_enabled", False),
                schedule_text=getattr(settings, "automation_health_schedule", ""),
                worker_fn=run_deep_health, field_name="automation_health_schedule")
        except HTTPException as exc:
            log_scheduler.error(f"Deep health schedule invalid: {exc.detail}")

    if "scan" in normalized_domains:
        try:
            scan_count = _configure_automation_jobs_for_key(
                key="scan",
                enabled=bool(settings.automation_scan_enabled),
                schedule_text=str(settings.automation_scan_schedule or ""),
                worker_fn=run_automation_scan,
                field_name="automation_scan_schedule",
            )
            if emit_logs:
                if settings.automation_scan_enabled:
                    log_scheduler.info(
                        f"Scheduler configured: automation scan enabled ({scan_count} schedule entry/entries)"
                    )
                else:
                    log_scheduler.info("Scheduler configured: automation scan disabled")
        except HTTPException as exc:
            if emit_logs:
                log_scheduler.error(f"Scheduler scan configuration invalid: {exc.detail}")

    if "download" in normalized_domains:
        try:
            download_count = _configure_automation_jobs_for_key(
                key="download",
                enabled=bool(settings.automation_download_enabled),
                schedule_text=str(settings.automation_download_schedule or ""),
                worker_fn=run_automation_download,
                field_name="automation_download_schedule",
            )
            if emit_logs:
                if settings.automation_download_enabled:
                    log_scheduler.info(
                        f"Scheduler configured: automation download enabled ({download_count} schedule entry/entries)"
                    )
                else:
                    log_scheduler.info("Scheduler configured: automation download disabled")
        except HTTPException as exc:
            if emit_logs:
                log_scheduler.error(f"Scheduler download configuration invalid: {exc.detail}")


# API Endpoints
@app.on_event("startup")
async def startup_event():
    """Initialize application on startup."""
    settings = settings_manager.load()
    initialize_provider_runtime_state()
    initialize_automation_retry_state()
    try:
        subtitle_backups.prune()
    except OSError as exc:
        log_storage.warning(f"Could not clean up expired subtitle backups: {exc}")
    if not any(row["store"] in {"library", "automation_retry"} for row in collect_storage_diagnostics()):
        _recover_subtitles()
    try:
        _replay_pending_library_repairs(automation_retry_state.get("pending_library_repairs") or {})
    except Exception as exc:
        log_storage.error(f"Pending inventory library projection remains queued: {exc}")
    logger.configure_from_settings(settings)
    log_ffprobe_startup_status()
    dashboard_summary_cache.clear()
    refresh_dashboard_summary_job()
    register_dashboard_summary_refresh_job()
    scheduler.start()
    if settings_manager.is_available() and not collect_storage_diagnostics():
        update_scheduler()
    else:
        log_scheduler.error("Scheduler disabled because authoritative JSON storage is unavailable")
    version_info = get_version_info()
    log_app.activity(f"Application started (v{version_info.get('full', 'unknown')}).")
    log_app.info("[startup_marker] ===== APPLICATION STARTUP COMPLETED =====")


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup on shutdown."""
    scheduler.shutdown()
    logger.shutdown()


@app.get("/api/status")
async def api_status():
    """API status endpoint."""
    storage_errors = collect_storage_diagnostics()
    storage_write_errors = collect_storage_write_diagnostics()
    return {
        "status": "ok",
        "version": get_version_info(),
        "storage_errors": storage_errors,
        "storage_write_errors": storage_write_errors,
        "storage": {
            "available": not storage_errors,
            "errors": storage_errors,
            "write_errors": storage_write_errors,
        },
    }


@app.get("/api/docs/changelog")
async def get_changelog_doc() -> Dict[str, Any]:
    """Get in-app changelog markdown content."""
    return load_doc_content("changelog")


@app.get("/api/docs/about")
async def get_about_doc() -> Dict[str, Any]:
    """Get in-app software stack and license summary markdown content."""
    return load_doc_content("about")


_media_index_lock = threading.Lock()
_media_index = None
_media_index_revisions = None


def _read_media_index() -> MediaIndex:
    """Reuse one snapshot across filters and pages, never for a write."""
    global _media_index, _media_index_revisions
    require_storage_ready("library", "ignored", "automation_retry", "settings")
    with _media_index_lock:
        # A concurrent write may complete while the snapshot is being built.
        # Retry once, then ask the client to retry instead of returning mixed inputs.
        for _ in range(2):
            revisions = _dashboard_summary_source_revisions()
            if _media_index is not None and _media_index_revisions == revisions:
                return _media_index
            settings = settings_manager.get()
            ignored = {normalize_fs_path(path) for path in ignored_manager.get_all_paths()}
            with automation_retry_lock:
                corrections = {
                    path: copy.deepcopy(item["search_overrides"])
                    for path, item in (automation_retry_state.get("items") or {}).items()
                    if isinstance(item, dict) and item.get("search_overrides")
                }
            index = library_manager.build_media_index(
                settings.languages, settings.ignore_leading_the, ignored, corrections, settings.subtitle_coverage,
            )
            if revisions == _dashboard_summary_source_revisions():
                _media_index, _media_index_revisions = index, revisions
                return index
        raise HTTPException(status_code=409, detail="Library changed during refresh. Please retry.")


@app.post("/api/media/page")
def get_media_page(request: MediaPageRequest) -> Dict[str, Any]:
    result = _read_media_index().query(request, time.time())
    result["items"] = [with_subtitle_bad_sync_defaults(item) for item in result["items"]]
    return result


@app.post("/api/media/paths")
def get_media_paths(request: MediaPathsRequest) -> Dict[str, Any]:
    """Resolve explicit library-wide actions without transferring full media records."""
    return _read_media_index().query(request, time.time())


@app.get("/api/media")
def get_media() -> List[Dict[str, Any]]:
    """Get all media from the persistent library."""
    require_storage_ready("library", "ignored", "automation_retry", "settings")
    settings = settings_manager.get()
    items: List[Dict[str, Any]] = []
    for item in library_manager.get_all():
        if ignored_manager.is_ignored(item.get("path", "")):
            continue
        projected = with_subtitle_bad_sync_defaults(_effective_media_for_read(item))
        projected.pop("_search_metadata_projection", None)
        projected["coverage_status"] = coverage_status(projected, settings.languages, settings.subtitle_coverage)
        items.append(projected)
    log_api.debug(f"/api/media returned {len(items)} item(s)")
    return items


@app.get("/api/media/stream")
def stream_media(path: str, request: Request):
    """Stream a library media file with single-range support for browser seeking."""
    require_storage_ready("library", "ignored")
    media_item = require_library_media_item(path)
    media_path = str(media_item.get("path") or "").strip()
    if not media_path or not os.path.exists(media_path):
        raise HTTPException(status_code=404, detail="Media file not found")
    if not os.path.isfile(media_path):
        raise HTTPException(status_code=400, detail="Target media path is not a file")

    try:
        file_size = int(os.path.getsize(media_path))
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Unable to read media file size") from exc

    media_type = mimetypes.guess_type(media_path)[0] or "application/octet-stream"
    range_header = request.headers.get("range")
    base_headers = {"Accept-Ranges": "bytes"}

    if file_size <= 0:
        if range_header:
            raise HTTPException(
                status_code=416,
                detail="Range not satisfiable",
                headers={"Content-Range": "bytes */0"},
            )
        return Response(content=b"", media_type=media_type, headers={**base_headers, "Content-Length": "0"})

    if range_header:
        try:
            start, end = parse_single_byte_range(range_header, file_size)
        except ValueError as exc:
            raise HTTPException(
                status_code=416,
                detail="Range not satisfiable",
                headers={"Content-Range": f"bytes */{file_size}"},
            ) from exc

        content_length = (end - start) + 1
        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
        return StreamingResponse(
            iter_file_chunk_range(media_path, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )

    return StreamingResponse(
        iter_file_chunk_range(media_path, 0, file_size - 1),
        media_type=media_type,
        headers={**base_headers, "Content-Length": str(file_size)},
    )


@app.get("/api/media/subtitles/vtt")
def get_media_subtitle_vtt(video_path: str, subtitle_path: str):
    """Return a WebVTT payload for an external subtitle associated with a library media item."""
    require_storage_ready("library", "ignored")
    media_item = require_library_media_item(video_path)
    subtitle_entry = find_external_subtitle_for_media(media_item, subtitle_path)
    if not subtitle_entry:
        raise HTTPException(status_code=404, detail="Subtitle not found for media item")

    resolved_subtitle_path = str(subtitle_entry.get("path") or "").strip()
    if not resolved_subtitle_path or not os.path.exists(resolved_subtitle_path):
        raise HTTPException(status_code=404, detail="Subtitle file not found")
    if not os.path.isfile(resolved_subtitle_path):
        raise HTTPException(status_code=400, detail="Target subtitle path is not a file")
    validate_subtitle_extension(resolved_subtitle_path)

    if Path(resolved_subtitle_path).suffix.lower() in {".srt", ".ass", ".ssa", ".vtt"}:
        try:
            raw = subtitle_health.read_stable(resolved_subtitle_path, now=float("inf"))
            payload = subtitle_timing.playback(resolved_subtitle_path, raw, subtitle_entry.get("language") or "")
        except (ValueError, OSError):
            payload = build_webvtt_payload(resolved_subtitle_path)
    else:
        payload = build_webvtt_payload(resolved_subtitle_path)
    return Response(
        content=payload,
        media_type="text/vtt",
        headers={"Cache-Control": "no-store"},
    )


INVENTORY_VIDEO_EXTENSIONS = frozenset({
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".webm", ".ts", ".m2ts", ".flv",
})
INVENTORY_SUBTITLE_EXTENSIONS = frozenset({".srt", ".ass", ".ssa", ".sub", ".vtt", ".mpl", ".txt", ".smi"})


def _inventory_settings_signature(settings: Any) -> str:
    payload = {
        "roots": sorted(normalize_fs_path(path) for path in extract_paths(getattr(settings, "scan_paths", []), enabled_only=True)),
        "excluded": sorted(normalize_fs_path(path) for path in extract_paths(getattr(settings, "excluded_scan_paths", []), enabled_only=True)),
        "ignored": sorted(normalize_fs_path(path) for path in (ignored_manager.get_all_paths() if 'ignored_manager' in globals() else [])),
        "subdir": bool(getattr(settings, "detect_subdir_external_subtitles", False)),
        "min_size": int(getattr(settings, "min_video_size_mb", 0) or 0),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _inventory_file_state(path: str) -> Optional[bool]:
    try:
        info = os.stat(path)
        return stat.S_ISREG(info.st_mode)
    except FileNotFoundError:
        return False
    except (PermissionError, OSError):
        return None


def _inventory_media_is_episode(media_path: str) -> bool:
    """Use scanner-compatible episode directory lookup for common release names."""
    stem = Path(str(media_path or "")).stem
    return bool(re.search(r"(?:^|[. _-])s\d{1,2}[. _-]*e\d{1,3}(?:$|[. _-])", stem, re.IGNORECASE) or re.search(r"(?:^|[. _-])\d{1,2}x\d{1,3}(?:$|[. _-])", stem, re.IGNORECASE))


def _inventory_scanner_subdir_entries(media_path: str) -> List[Dict[str, Any]]:
    """Read the normal scanner's subdirectory associations without scanning."""
    try:
        # Keep the scanner's directory and language rules in one place.  The
        # import is lazy because the backend remains import-safe when the
        # optional subliminal runtime is unavailable.
        from execution.scan_media import detect_subdir_subtitle_entries, resolve_subdir_search_directory

        is_episode = _inventory_media_is_episode(media_path)
        if not resolve_subdir_search_directory(media_path, is_episode):
            return []
        return [entry for entry in detect_subdir_subtitle_entries(media_path, is_episode) if isinstance(entry, dict)]
    except (Exception, SystemExit):
        return []


def _inventory_repair_discover(settings: Any) -> Dict[str, Any]:
    """Collect read-only candidate evidence under configured scan roots."""
    roots = [normalize_fs_path(path) for path in extract_paths(getattr(settings, "scan_paths", []), enabled_only=True) if str(path or "").strip()]
    excluded = [normalize_fs_path(path) for path in extract_paths(getattr(settings, "excluded_scan_paths", []), enabled_only=True) if str(path or "").strip()]
    media_files: List[Dict[str, Any]] = []
    subtitle_files: List[Dict[str, Any]] = []
    root_states: List[Dict[str, Any]] = []
    for root in sorted(set(roots)):
        if any(is_within(root, excluded_root) for excluded_root in excluded):
            root_states.append({"path": root, "state": "partial", "reason": "scan_incomplete"})
            continue
        if not os.path.isdir(root):
            root_states.append({"path": root, "state": "unavailable", "reason": "root_unavailable"})
            continue
        root_error = False
        try:
            def mark_walk_error(_error: OSError) -> None:
                nonlocal root_error
                root_error = True

            for current_root, dirs, files in os.walk(root, topdown=True, followlinks=False, onerror=mark_walk_error):
                current_root = normalize_fs_path(current_root)
                dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(current_root, name)) and not any(is_within(os.path.join(current_root, name), item) for item in excluded)]
                for filename in files:
                    path = normalize_fs_path(os.path.join(current_root, filename))
                    if any(is_within(path, item) for item in excluded) or not is_within(safe_realpath(path), safe_realpath(root)):
                        continue
                    try:
                        info = os.stat(path)
                    except OSError:
                        root_error = True
                        continue
                    if not os.path.isfile(path):
                        continue
                    suffix = Path(filename).suffix.lower()
                    if suffix in INVENTORY_VIDEO_EXTENSIONS:
                        if ignored_manager.is_ignored(path):
                            continue
                        min_size_bytes = max(0, int(getattr(settings, "min_video_size_mb", 0) or 0)) * 1024 * 1024
                        if int(info.st_size) < min_size_bytes:
                            continue
                        media_files.append({"path": path, "size": int(info.st_size), "basename": filename})
                    elif suffix in INVENTORY_SUBTITLE_EXTENSIONS:
                        subtitle_files.append({"path": path, "size": int(info.st_size), "basename": filename})
        except OSError:
            root_error = True
        root_states.append({"path": root, "state": "partial" if root_error else "complete", "reason": "scan_incomplete" if root_error else None})

    # Overlapping configured roots can discover the same regular file more
    # than once.  Candidate matching already keys by path, but the evidence
    # contract exposes one row per normalized file.
    deduped_media_files: Dict[str, Dict[str, Any]] = {}
    for item in sorted(media_files, key=lambda value: normalize_fs_path(str(value.get("path") or ""))):
        path_key = normalize_fs_path(str(item.get("path") or ""))
        if path_key and path_key not in deduped_media_files:
            deduped_media_files[path_key] = item
    media_files = list(deduped_media_files.values())
    deduped_subtitle_files: Dict[str, Dict[str, Any]] = {}
    for item in sorted(subtitle_files, key=lambda value: normalize_fs_path(str(value.get("path") or ""))):
        path_key = normalize_fs_path(str(item.get("path") or ""))
        if path_key and path_key not in deduped_subtitle_files:
            deduped_subtitle_files[path_key] = item
    subtitle_files = list(deduped_subtitle_files.values())
    media_by_path = {str(item["path"]): item for item in media_files}
    subtitle_by_path = {str(item["path"]): item for item in subtitle_files}
    subtitle_rows: List[Dict[str, Any]] = []
    if bool(getattr(settings, "detect_subdir_external_subtitles", False)):
        for media_path in sorted(media_by_path):
            for scanner_entry in _inventory_scanner_subdir_entries(media_path):
                subtitle_path = normalize_fs_path(str(scanner_entry.get("path") or ""))
                discovered_subtitle = subtitle_by_path.get(subtitle_path)
                if not discovered_subtitle:
                    continue
                if any(is_within(subtitle_path, excluded_root) or is_within(safe_realpath(subtitle_path), safe_realpath(excluded_root)) for excluded_root in excluded):
                    continue
                if not any(is_within(safe_realpath(subtitle_path), safe_realpath(root)) for root in roots if os.path.isdir(root)):
                    continue
                subtitle_rows.append({
                    "media_path": media_path,
                    "path": subtitle_path,
                    "language": canonical_language(scanner_entry.get("normalized_lang") or scanner_entry.get("language")) or "und",
                })
    for subtitle in subtitle_files:
        subtitle_path = str(subtitle["path"])
        folder = normalize_fs_path(os.path.dirname(subtitle_path))
        subtitle_name = Path(subtitle_path).stem
        for media_path, media in media_by_path.items():
            media_folder = normalize_fs_path(os.path.dirname(media_path))
            same_folder = media_folder == folder
            folder_name = Path(folder).name.lower()
            try:
                relative_parts = [part.lower() for part in Path(os.path.relpath(folder, media_folder)).parts if part not in {".", ""}]
            except (ValueError, OSError):
                relative_parts = []
            subdir_allowed = (
                bool(getattr(settings, "detect_subdir_external_subtitles", False))
                and is_within(folder, media_folder)
                and (
                    folder_name in {"subs", "subtitles"}
                    or folder_name == Path(media_path).stem.lower()
                    or (relative_parts and relative_parts[0] == "subs")
                )
            )
            if not same_folder and not subdir_allowed:
                continue
            media_stem = Path(media_path).stem
            language = "und"
            if subtitle_name.startswith(media_stem + "."):
                suffix = subtitle_name[len(media_stem) + 1:].split(".", 1)[0]
                if suffix:
                    language = canonical_language(suffix)
                subtitle_rows.append({"media_path": media_path, "path": subtitle_path, "language": language})
            elif subtitle_name == media_stem:
                subtitle_rows.append({"media_path": media_path, "path": subtitle_path, "language": language})
    subtitle_rows = list({
        (normalize_fs_path(str(item.get("media_path") or "")), normalize_fs_path(str(item.get("path") or "")), canonical_language(item.get("language"))): item
        for item in subtitle_rows
    }.values())
    return {
        "roots": root_states,
        "media_files": sorted(media_files, key=lambda item: str(item.get("path"))),
        "subtitle_files": sorted(subtitle_rows, key=lambda item: str(item.get("path"))),
        "scope_complete": bool(root_states) and all(item.get("state") == "complete" for item in root_states),
        "settings_signature": _inventory_settings_signature(settings),
    }


def _inventory_preview_fingerprint(rows: Sequence[Dict[str, Any]], evidence: Dict[str, Any]) -> str:
    paths = {
        normalize_fs_path(str(row.get("media_path") or ""))
        for row in rows
        if str(row.get("media_path") or "").strip()
    }
    paths.update(
        normalize_fs_path(str(row.get("subtitle_path") or ""))
        for row in rows
        if str(row.get("subtitle_path") or "").strip()
    )
    for item in evidence.get("media_files") or []:
        paths.add(normalize_fs_path(str(item.get("path") or "")))
    for item in evidence.get("subtitle_files") or []:
        paths.add(normalize_fs_path(str(item.get("path") or "")))
    with automation_retry_lock:
        retry_snapshot = copy.deepcopy(automation_retry_state)
    payload = {
        "rows": [
            {
                "record_id": row.get("record_id"),
                "media_path": row.get("media_path"),
                "subtitle_path": row.get("subtitle_path"),
                "status": row.get("status"),
                "status_reason": row.get("status_reason"),
            }
            for row in rows
        ],
        "roots": evidence.get("roots") or [],
        "media": [(item.get("path"), item.get("size"), file_fingerprint(item.get("path"))) for item in evidence.get("media_files") or []],
        "subtitles": [(item.get("media_path"), item.get("path"), item.get("language"), file_fingerprint(item.get("path"))) for item in evidence.get("subtitle_files") or []],
        "files": sorted((path, file_fingerprint(path)) for path in paths if path),
        "library": sorted(library_manager.get_all(), key=lambda item: str(item.get("path") or "") if isinstance(item, dict) else ""),
        "retry_state": retry_snapshot,
        "settings_signature": evidence.get("settings_signature"),
    }
    return deterministic_candidate_id(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))


def _inventory_authoritative_state_fingerprint(rows: Sequence[Dict[str, Any]], settings_signature: str) -> str:
    """Fingerprint retry/library state without doing filesystem discovery."""
    with automation_retry_lock:
        retry_snapshot = copy.deepcopy(automation_retry_state)
    payload = {
        "rows": copy.deepcopy(list(rows)),
        "library": sorted(library_manager.get_all(), key=lambda item: str(item.get("path") or "") if isinstance(item, dict) else ""),
        "retry_state": retry_snapshot,
        "settings_signature": settings_signature,
    }
    return deterministic_candidate_id(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))


def _inventory_target_file_fingerprints(items: Sequence[Dict[str, Any]]) -> List[Tuple[str, Optional[Tuple[int, int, int]]]]:
    """Stat only issued source/destination paths for apply revalidation."""
    paths: Set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        for key in ("media_path", "subtitle_path"):
            path = normalize_fs_path(str(item.get(key) or ""))
            if path:
                paths.add(path)
        for candidate in item.get("candidates") or []:
            if not isinstance(candidate, dict):
                continue
            for key in ("media_path", "subtitle_path"):
                path = normalize_fs_path(str(candidate.get(key) or ""))
                if path:
                    paths.add(path)
    return [(path, file_fingerprint(path)) for path in sorted(paths)]


def _inventory_build_preview(requested_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    settings = settings_manager.get()
    rows = collect_downloaded_subtitle_inventory_rows()
    by_id = {str(row.get("record_id")): row for row in rows}
    if requested_ids is None:
        selected_rows = [row for row in rows if row.get("status") != "available"]
    else:
        selected_rows = [by_id[str(record_id)] for record_id in requested_ids if str(record_id) in by_id]
    selected_rows.sort(key=lambda row: str(row.get("record_id") or ""))
    evidence = _inventory_repair_discover(settings)
    scope_complete = bool(evidence.get("scope_complete"))
    blocked_reason = next(
        (str(root.get("reason") or "scan_incomplete") for root in (evidence.get("roots") or []) if root.get("state") != "complete"),
        "scan_incomplete" if evidence.get("roots") else "root_not_configured",
    )
    destination_records = {
        (normalize_fs_path(str(row.get("media_path") or "")), normalize_fs_path(str(row.get("subtitle_path") or ""))): str(row.get("record_id") or "")
        for row in rows
    }
    destination_rows = {
        (normalize_fs_path(str(row.get("media_path") or "")), normalize_fs_path(str(row.get("subtitle_path") or ""))): row
        for row in rows
    }
    now = time.time()
    preview_id = uuid.uuid4().hex
    items: List[Dict[str, Any]] = []
    for row in selected_rows[:200]:
        item = {
            "record_id": row["record_id"],
            "media_path": row["media_path"],
            "subtitle_path": row["subtitle_path"],
            "original_media_path": row.get("original_media_path") or row["media_path"],
            "original_subtitle_path": row.get("original_subtitle_path") or row["subtitle_path"],
            "media_display_name": row["media_display_name"],
            "language": row["language"],
            "status": row["status"],
            "status_reason": row["status_reason"],
            "resolution": "blocked" if not scope_complete else "unmatched",
            "reason": blocked_reason if not scope_complete else "no_candidate",
            "recommended_candidate_id": None,
            "candidate_count": 0,
            "candidates_truncated": False,
            "candidates": [],
        }
        excluded_sources = extract_paths(getattr(settings, "excluded_scan_paths", []), enabled_only=True)
        if any(is_within(str(row.get("media_path") or ""), excluded) for excluded in excluded_sources):
            item["resolution"] = "blocked"
            item["reason"] = "scan_incomplete"
            items.append(item)
            continue
        if row.get("status") == "available":
            item["resolution"] = "blocked"
            item["reason"] = "present"
        elif row.get("subtitle_exists") is True:
            item["resolution"] = "blocked"
            item["reason"] = "source_still_exists"
        elif row.get("status") == "missing":
            matching_record = dict(row)
            matching_record["media_identity"] = row.get("_media_identity")
            candidates = candidate_matches(
                matching_record,
                evidence.get("media_files") or [],
                evidence.get("subtitle_files") or [],
                allow_same_media=row.get("media_exists") is True,
            )
            item["candidate_count"] = len(candidates)
            item["candidates_truncated"] = len(candidates) > 20
            identity = row.get("_media_identity") if isinstance(row.get("_media_identity"), dict) else {}
            candidate_items = []
            for candidate in candidates[:20]:
                candidate_id = deterministic_candidate_id(preview_id, row["record_id"], candidate.get("media_path"), candidate.get("subtitle_path"))
                destination_row = destination_rows.get((normalize_fs_path(str(candidate.get("media_path") or "")), normalize_fs_path(str(candidate.get("subtitle_path") or ""))))
                metadata_conflicts: List[str] = []
                if destination_row and bool(destination_row.get("bad_sync")) != bool(row.get("bad_sync")):
                    metadata_conflicts.append("bad_sync")
                destination_record_id = destination_records.get((normalize_fs_path(str(candidate.get("media_path") or "")), normalize_fs_path(str(candidate.get("subtitle_path") or ""))))
                if destination_record_id:
                    metadata_conflicts.append("destination_record_id")
                destination_conflict = bool(destination_record_id and str(destination_record_id) != str(row.get("record_id") or ""))
                high_confidence = (
                    not destination_conflict
                    and len(candidates) == 1
                    and candidate_is_high_confidence(matching_record, candidate)
                )
                media_candidate_count = len({normalize_fs_path(str(value.get("media_path") or "")) for value in candidates})
                candidate_reason = "destination_conflict" if destination_conflict else ("unique_match" if high_confidence else (
                    "insufficient_identity" if len(candidates) == 1 else
                    ("ambiguous_subtitle" if media_candidate_count == 1 else "ambiguous_media")
                ))
                candidate_items.append({
                    "candidate_id": candidate_id,
                    "media_path": candidate.get("media_path"),
                    "subtitle_path": candidate.get("subtitle_path"),
                    "media_size": candidate.get("media_size"),
                    "language": candidate.get("language"),
                    "confidence": "high" if high_confidence else "manual",
                    "reason": candidate_reason,
                    "selectable": bool(scope_complete),
                    "destination_record_id": destination_record_id,
                    "metadata_conflicts": metadata_conflicts,
                })
            item["candidates"] = candidate_items
            if len(candidates) == 1 and candidate_items and candidate_items[0]["confidence"] == "high" and scope_complete:
                item["resolution"] = "high_confidence"
                item["reason"] = "unique_match"
                item["recommended_candidate_id"] = candidate_items[0]["candidate_id"]
            elif candidates and scope_complete:
                item["resolution"] = "manual"
                item["reason"] = candidate_items[0]["reason"] if candidate_items else "no_candidate"
        items.append(item)
    summary = {"records": len(items), "high_confidence": 0, "manual": 0, "blocked": 0, "unmatched": 0}
    for item in items:
        summary[str(item["resolution"])] += 1
    preview = {
        "preview_id": preview_id,
        "created_at": datetime.now().astimezone().isoformat(),
        "expires_at": datetime.fromtimestamp(now + INVENTORY_PREVIEW_TTL_SECONDS).astimezone().isoformat(),
        "metadata_only": True,
        "scope_complete": scope_complete,
        "roots": evidence.get("roots") or [],
        "summary": summary,
        "remaining_count": max(0, len(selected_rows) - len(items)),
        "items": items,
    }
    preview["fingerprint"] = _inventory_preview_fingerprint(rows, evidence)
    preview["state_fingerprint"] = _inventory_authoritative_state_fingerprint(rows, evidence.get("settings_signature") or "")
    preview["target_fingerprints"] = _inventory_target_file_fingerprints(items)
    preview["evidence"] = evidence
    preview["rows"] = rows
    return preview


def _repair_error(status_code: int, code: str, detail: str, *, metadata_committed: bool = False) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail, "code": code, "metadata_committed": metadata_committed})


def _apply_library_projection_metadata(item: Dict[str, Any], projection: Mapping[str, Any]) -> Dict[str, Any]:
    """Merge only missing user metadata into the freshly scanned destination."""
    projected = copy.deepcopy(item)
    if projection.get("search_overrides") is not None and "search_overrides" not in projected:
        projected["search_overrides"] = copy.deepcopy(projection.get("search_overrides"))
    subtitle_path = normalize_fs_path(str(projection.get("expected_subtitle_path") or ""))
    source_subtitle_path = normalize_fs_path(str(projection.get("source_subtitle_path") or ""))
    if subtitle_path:
        subtitles = projected.get("subtitles") if isinstance(projected.get("subtitles"), list) else []
        found = False
        updated_subtitles: List[Any] = []
        for subtitle in subtitles:
            if not isinstance(subtitle, dict):
                updated_subtitles.append(subtitle)
                continue
            entry = copy.deepcopy(subtitle)
            entry_path = normalize_fs_path(str(entry.get("path") or ""))
            if source_subtitle_path and source_subtitle_path != subtitle_path and entry_path == source_subtitle_path:
                continue
            if entry_path == subtitle_path:
                found = True
                if "bad_sync" not in entry and "bad_sync" in projection:
                    entry["bad_sync"] = bool(projection.get("bad_sync"))
            updated_subtitles.append(entry)
        if not found and "bad_sync" in projection:
            updated_subtitles.append({"path": subtitle_path, "source": "external", "bad_sync": bool(projection.get("bad_sync"))})
        projected["subtitles"] = updated_subtitles
    return projected


def _replay_pending_library_repairs(pending: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Replay durable library projections and clear only successfully applied entries."""
    pending = pending if isinstance(pending, Mapping) else {}
    if not pending:
        return {"applied": [], "remaining": []}
    applied: List[str] = []
    with inventory_mutation_lock:
        with automation_retry_lock:
            for record_id, projection in sorted(pending.items(), key=lambda item: str(item[0])):
                if not isinstance(projection, Mapping):
                    raise RuntimeError(f"invalid pending projection for {record_id}")
                source_path = normalize_fs_path(str(projection.get("source_media_path") or ""))
                destination_path = normalize_fs_path(str(projection.get("expected_media_path") or ""))
                if not source_path or not destination_path:
                    raise RuntimeError(f"invalid pending projection for {record_id}")
                moved = bool(library_manager.move_file(
                    source_path,
                    destination_path,
                    transform=lambda item, data=projection: _apply_library_projection_metadata(item, data),
                ))
                if not moved:
                    raise RuntimeError(f"library projection could not be applied for {record_id}")
                applied.append(str(record_id))
            if applied:
                pending_state = automation_retry_state.setdefault("pending_library_repairs", {})
                for record_id in applied:
                    pending_state.pop(record_id, None)
                save_automation_retry_state_locked()
    return {"applied": applied, "remaining": sorted(str(key) for key in pending if str(key) not in set(applied))}


@dataclass(frozen=True)
class _InventorySnapshot:
    revisions: Dict[str, int]
    checked_at: str
    expires_at: float
    rows: List[Dict[str, Any]]


_inventory_cache: Optional[_InventorySnapshot] = None
_inventory_cache_lock = threading.Lock()
_INVENTORY_CACHE_SECONDS = 10


def _read_inventory_snapshot() -> _InventorySnapshot:
    """Share recent checks across list pages only. Repairs always collect fresh rows."""
    global _inventory_cache
    with _inventory_cache_lock:
        revisions = _dashboard_summary_source_revisions()
        if (
            _inventory_cache is not None
            and _inventory_cache.revisions == revisions
            and time.monotonic() < _inventory_cache.expires_at
        ):
            return _inventory_cache
        _inventory_cache = None
        checked_at = datetime.now().astimezone().isoformat()
        expires_at = time.monotonic() + _INVENTORY_CACHE_SECONDS
        rows = collect_downloaded_subtitle_inventory_rows()
        snapshot = _InventorySnapshot(revisions, checked_at, expires_at, rows)
        if revisions == _dashboard_summary_source_revisions():
            _inventory_cache = snapshot
        return snapshot


@app.get("/api/subtitles/downloaded")
def get_downloaded_subtitles_inventory(
    limit: int = DOWNLOADED_SUBTITLE_INVENTORY_DEFAULT_LIMIT,
    offset: int = 0,
    query: Optional[str] = None,
    language: Optional[str] = None,
    provider: Optional[str] = None,
    media_type: str = "all",
    max_age_hours: Optional[int] = None,
    sort: str = "downloaded_new",
    status: str = "all",
) -> Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    """Return downloaded subtitle inventory rows from persisted provenance state."""
    if limit < 1 or limit > DOWNLOADED_SUBTITLE_INVENTORY_MAX_LIMIT:
        log_api.warning(
            f"/api/subtitles/downloaded invalid limit={limit} "
            f"(max={DOWNLOADED_SUBTITLE_INVENTORY_MAX_LIMIT})"
        )
        raise HTTPException(
            status_code=400,
            detail=(
                f"limit must be between 1 and "
                f"{DOWNLOADED_SUBTITLE_INVENTORY_MAX_LIMIT}"
            ),
        )
    if offset < 0:
        log_api.warning(f"/api/subtitles/downloaded invalid offset={offset}")
        raise HTTPException(status_code=400, detail="offset must be >= 0")
    if max_age_hours is not None and int(max_age_hours) <= 0:
        log_api.warning(
            f"/api/subtitles/downloaded invalid max_age_hours={max_age_hours}"
        )
        raise HTTPException(status_code=400, detail="max_age_hours must be > 0")

    try:
        normalized_media_type = normalize_downloaded_inventory_media_type(media_type)
        normalized_sort = normalize_downloaded_inventory_sort(sort)
        normalized_status = str(status or "all").strip().lower() or "all"
        if normalized_status not in {"all", "available", "missing", "source_unavailable", "needs_review"}:
            raise ValueError("Invalid status. Allowed values: all, available, missing, source_unavailable, needs_review")
    except ValueError as exc:
        log_api.warning(f"/api/subtitles/downloaded invalid query params: {exc}")
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        snapshot = _read_inventory_snapshot()
        payload = query_downloaded_subtitle_inventory(
            rows=snapshot.rows,
            checked_at=snapshot.checked_at,
            limit=int(limit),
            offset=int(offset),
            query=query,
            language=language,
            provider=provider,
            media_type=normalized_media_type,
            max_age_hours=int(max_age_hours) if max_age_hours is not None else None,
            sort=normalized_sort,
            status=normalized_status,
        )
        log_api.debug(
            "/api/subtitles/downloaded returned "
            f"{len(payload.get('items', []))} item(s) "
            f"(total={payload.get('total', 0)}, offset={offset}, limit={limit})"
        )
        return payload
    except HTTPException:
        raise
    except StorageUnavailableError:
        raise
    except Exception as exc:
        log_api.error(f"/api/subtitles/downloaded failed: {exc}")
        raise HTTPException(status_code=500, detail="Failed to load downloaded subtitles inventory") from exc


@app.post("/api/subtitles/downloaded/repair/preview")
async def preview_downloaded_subtitle_repairs(request: InventoryRepairPreviewRequest) -> Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    if scan_status.get("running") or automation_runtime_state.get("download_running") or _is_manual_download_running():
        return _repair_error(409, "repair_busy", "A scan or download is active; retry after it finishes.")
    requested_ids = request.record_ids
    if requested_ids is not None:
        if not requested_ids or len(requested_ids) > 200 or len(set(requested_ids)) != len(requested_ids):
            return _repair_error(400, "invalid_selection", "record_ids must contain 1 to 200 unique record IDs.")
        known = {str(row.get("record_id")) for row in collect_downloaded_subtitle_inventory_rows()}
        unknown = [record_id for record_id in requested_ids if str(record_id) not in known]
        if unknown:
            return _repair_error(404, "record_not_found", "The requested inventory record was not found.")
    try:
        timeout_seconds = max(1, int(getattr(settings_manager.get(), "scan_timeout_normal_seconds", 30) or 30))
        preview = await asyncio.wait_for(asyncio.to_thread(_inventory_build_preview, requested_ids), timeout=timeout_seconds)
    except StorageUnavailableError:
        raise
    except asyncio.TimeoutError:
        timeout_rows = collect_downloaded_subtitle_inventory_rows()
        if requested_ids is None:
            timeout_rows = [row for row in timeout_rows if row.get("status") != "available"]
        else:
            requested_set = {str(record_id) for record_id in requested_ids}
            timeout_rows = [row for row in timeout_rows if str(row.get("record_id")) in requested_set]
        timeout_items = [{
            "record_id": row.get("record_id"),
            "media_path": row.get("media_path"),
            "subtitle_path": row.get("subtitle_path"),
            "original_media_path": row.get("original_media_path") or row.get("media_path"),
            "original_subtitle_path": row.get("original_subtitle_path") or row.get("subtitle_path"),
            "media_display_name": row.get("media_display_name"),
            "language": row.get("language"),
            "status": row.get("status"),
            "status_reason": row.get("status_reason"),
            "resolution": "blocked",
            "reason": "scan_incomplete",
            "recommended_candidate_id": None,
            "candidate_count": 0,
            "candidates_truncated": False,
            "candidates": [],
        } for row in timeout_rows[:200]]
        timeout_now = datetime.now().astimezone()
        return {
            "preview_id": uuid.uuid4().hex,
            "created_at": timeout_now.isoformat(),
            "expires_at": (timeout_now + timedelta(seconds=INVENTORY_PREVIEW_TTL_SECONDS)).isoformat(),
            "metadata_only": True,
            "scope_complete": False,
            "roots": [{"path": path, "state": "not_scanned", "reason": "scan_incomplete"} for path in extract_paths(settings_manager.get().scan_paths, enabled_only=True)],
            "summary": {"records": len(timeout_items), "high_confidence": 0, "manual": 0, "blocked": len(timeout_items), "unmatched": 0},
            "remaining_count": max(0, len(timeout_rows) - len(timeout_items)),
            "items": timeout_items,
        }
    except Exception as exc:
        log_api.error(f"inventory repair preview failed: {exc}")
        return _repair_error(500, "preview_failed", "Repair preview could not be collected.")
    persisted_preview = {key: copy.deepcopy(value) for key, value in preview.items() if key not in {"evidence", "rows"}}
    with inventory_preview_lock:
        expired = [key for key, value in inventory_previews.items() if float(value.get("expires_ts", 0.0) or 0.0) <= time.time()]
        for key in expired:
            inventory_previews.pop(key, None)
        while len(inventory_previews) >= INVENTORY_PREVIEW_MAX:
            oldest = min(inventory_previews, key=lambda key: float(inventory_previews[key].get("created_ts", 0.0) or 0.0))
            inventory_previews.pop(oldest, None)
        persisted_preview["evidence"] = copy.deepcopy(preview.get("evidence") or {})
        persisted_preview["rows"] = copy.deepcopy(preview.get("rows") or [])
        persisted_preview["created_ts"] = time.time()
        persisted_preview["expires_ts"] = time.time() + INVENTORY_PREVIEW_TTL_SECONDS
        inventory_previews[preview["preview_id"]] = persisted_preview
    return {key: value for key, value in preview.items() if key not in {"evidence", "rows", "fingerprint", "state_fingerprint", "target_fingerprints"}}


async def _apply_downloaded_subtitle_repairs_impl(request: InventoryRepairApplyRequest) -> Response:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    if scan_status.get("running") or automation_runtime_state.get("download_running") or _is_manual_download_running():
        return _repair_error(409, "repair_busy", "A scan or download is active; retry after it finishes.")
    requested_selections = [selection.model_dump() for selection in request.selections]
    pending_projection_error: Optional[Exception] = None
    with automation_retry_lock:
        pending_projection_snapshot = copy.deepcopy(automation_retry_state.get("pending_library_repairs") or {})
    if pending_projection_snapshot:
        try:
            # A retry must recover a durable projection before token/fingerprint
            # validation.  The retry commit legitimately changed that
            # fingerprint, so rejecting it first would strand the token.
            _replay_pending_library_repairs(pending_projection_snapshot)
        except Exception as exc:
            pending_projection_error = exc
    with inventory_preview_lock:
        preview = copy.deepcopy(inventory_previews.get(request.preview_id))
    if not preview:
        return _repair_error(409, "preview_expired", "Repair preview is missing or expired; preview again.")
    if float(preview.get("expires_ts", 0.0) or 0.0) <= time.time():
        with inventory_preview_lock:
            inventory_previews.pop(request.preview_id, None)
        return _repair_error(409, "preview_expired", "Repair preview is missing or expired; preview again.")
    if preview.get("consumed_response") is not None:
        if preview.get("consumed_selections") == requested_selections:
            return JSONResponse(status_code=200, content=copy.deepcopy(preview["consumed_response"]))
        return _repair_error(409, "stale_preview", "Repair preview is already consumed; preview again.")
    projection_pending_response = preview.get("projection_pending_response")
    if projection_pending_response is not None and preview.get("projection_pending_selections") == requested_selections:
        if pending_projection_error is not None:
            log_api.error(f"library projection retry failed: {pending_projection_error}")
            return _repair_error(503, "projection_pending", "Repair links were saved; library metadata projection is pending.", metadata_committed=True)
        with inventory_preview_lock:
            stored = inventory_previews.get(request.preview_id)
            if stored is not None:
                stored["consumed_selections"] = copy.deepcopy(requested_selections)
                stored["consumed_response"] = copy.deepcopy(projection_pending_response)
        return JSONResponse(status_code=200, content=copy.deepcopy(projection_pending_response))
    if pending_projection_error is not None:
        log_api.error(f"library projection before repair apply failed: {pending_projection_error}")
        return _repair_error(503, "projection_pending", "Repair links were saved; library metadata projection is pending.", metadata_committed=True)
    if len({selection.record_id for selection in request.selections}) != len(request.selections):
        return _repair_error(400, "invalid_selection", "Selections must contain unique record IDs.")
    issue_map = {str(item.get("record_id")): item for item in preview.get("items") or []}
    target_keys: Set[Tuple[str, str]] = set()
    for selection in requested_selections:
        issue = issue_map.get(str(selection.get("record_id")))
        if not issue:
            return _repair_error(400, "invalid_selection", "The selected record was not issued by this preview.")
        candidate = next((candidate for candidate in issue.get("candidates") or [] if candidate.get("candidate_id") == selection.get("candidate_id")), None)
        if not candidate or not candidate.get("selectable"):
            return _repair_error(400, "invalid_selection", "The selected candidate is unavailable or blocked.")
        target_key = (normalize_fs_path(str(candidate.get("media_path") or "")), normalize_fs_path(str(candidate.get("subtitle_path") or "")))
        if target_key in target_keys:
            return _repair_error(400, "invalid_selection", "Selections cannot claim the same destination.")
        target_keys.add(target_key)

    try:
        current_rows = collect_downloaded_subtitle_inventory_rows()
        settings = settings_manager.get()
        try:
            discovery_timeout_seconds = max(1, int(getattr(settings, "scan_timeout_normal_seconds", 30) or 30))
        except (TypeError, ValueError):
            discovery_timeout_seconds = 30
        current_evidence = await asyncio.wait_for(
            asyncio.to_thread(_inventory_repair_discover, settings),
            timeout=discovery_timeout_seconds,
        )
        current_fingerprint = _inventory_preview_fingerprint(current_rows, current_evidence)
    except StorageUnavailableError:
        raise
    except asyncio.TimeoutError:
        return _repair_error(409, "stale_preview", "Repair preview discovery timed out; refresh the preview.")
    except Exception:
        return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
    if current_fingerprint != preview.get("fingerprint"):
        return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
    current_target_fingerprints = _inventory_target_file_fingerprints(preview.get("items") or [])
    if preview.get("target_fingerprints") is not None and current_target_fingerprints != preview.get("target_fingerprints"):
        return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")

    with inventory_mutation_lock:
        if _is_manual_download_running() or scan_status.get("running"):
            return _repair_error(409, "repair_busy", "A scan or download is active; retry after it finishes.")
        try:
            locked_rows = collect_downloaded_subtitle_inventory_rows()
            locked_settings = settings_manager.get()
            locked_signature = _inventory_settings_signature(locked_settings)
            initial_signature = str(current_evidence.get("settings_signature") or "")
            preview_signature = str((preview.get("evidence") or {}).get("settings_signature") or initial_signature)
            if preview.get("evidence") is not None and (locked_signature != initial_signature or locked_signature != preview_signature):
                return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
            state_fingerprint = preview.get("state_fingerprint")
            if state_fingerprint is not None and _inventory_authoritative_state_fingerprint(locked_rows, locked_signature) != state_fingerprint:
                return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
            if _inventory_target_file_fingerprints(preview.get("items") or []) != current_target_fingerprints:
                return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
        except StorageUnavailableError:
            raise
        except Exception:
            return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
        with automation_retry_lock:
            state_before = copy.deepcopy(automation_retry_state)
            candidate_state = copy.deepcopy(automation_retry_state)
            items_state = candidate_state.setdefault("items", {})
            retained_state = candidate_state.setdefault("retained_inventory", {})
            outcomes: List[Dict[str, Any]] = []
            source_item_cache: Dict[str, Dict[str, Any]] = {}
            source_paths_to_cleanup: Set[str] = set()
            destination_correction_authority: Dict[str, bool] = {}
            for selection in requested_selections:
                issue = issue_map[str(selection["record_id"])]
                candidate = next(item for item in issue.get("candidates") or [] if item.get("candidate_id") == selection["candidate_id"])
                source_path = normalize_fs_path(str(issue.get("media_path") or ""))
                source_subtitle = normalize_fs_path(str(issue.get("subtitle_path") or ""))
                destination_path = normalize_fs_path(str(candidate.get("media_path") or ""))
                destination_subtitle = normalize_fs_path(str(candidate.get("subtitle_path") or ""))
                source_media_state = _inventory_file_state(source_path)
                source_subtitle_state = _inventory_file_state(source_subtitle)
                if source_subtitle_state is not False or (source_media_state is not False and source_path != destination_path):
                    return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
                if _inventory_file_state(destination_path) is not True or _inventory_file_state(destination_subtitle) is not True:
                    return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
                source_item = source_item_cache.get(source_path) or items_state.get(source_path)
                if not isinstance(source_item, dict):
                    return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
                source_item_snapshot = copy.deepcopy(source_item)
                destination_item = items_state.get(destination_path)
                source_provenance = (source_item.get("subtitle_provenance") or {}).get(source_subtitle)
                if not isinstance(source_provenance, dict):
                    return _repair_error(409, "stale_preview", "Repair preview is stale; refresh the preview.")
                source_provenance = normalize_subtitle_provenance_entry(source_provenance, media_path=source_path, subtitle_path=source_subtitle)
                destination_provenance = None
                if isinstance(destination_item, dict):
                    destination_provenance = (destination_item.get("subtitle_provenance") or {}).get(destination_subtitle)
                if destination_provenance and str(destination_provenance.get("record_id") or "") != str(source_provenance.get("record_id") or ""):
                    merged_destination_provenance, _ = merge_provenance(destination_provenance, source_provenance)
                    source_metadata = copy.deepcopy(source_item)
                    source_metadata["subtitle_provenance"] = {}
                    destination_correction_authority.setdefault(
                        destination_path,
                        isinstance(destination_item, dict)
                        and isinstance(destination_item.get("search_overrides"), dict),
                    )
                    merged_destination = merge_retry_items(
                        destination_item or {},
                        source_metadata,
                        destination_correction_authoritative=destination_correction_authority[destination_path],
                    )
                    merged_destination.setdefault("subtitle_provenance", {})[destination_subtitle] = merged_destination_provenance
                    destination_languages = merged_destination.setdefault("languages", {})
                    source_languages = source_item.get("languages") if isinstance(source_item.get("languages"), dict) else {}
                    for language, language_state in source_languages.items():
                        if language not in destination_languages:
                            destination_languages[language] = copy.deepcopy(language_state)
                    if isinstance(destination_item, dict):
                        items_state[destination_path] = merged_destination
                    retained_state[str(source_provenance["record_id"])] = {
                        "media_path": destination_path,
                        "subtitle_path": destination_subtitle,
                        "provenance": copy.deepcopy(source_provenance),
                        "destination_record_id": str(destination_provenance.get("record_id") or "") or None,
                        "status_reason": "destination_conflict",
                        "source_retry_snapshot": copy.deepcopy(source_item),
                    }
                    source_item.setdefault("subtitle_provenance", {}).pop(source_subtitle, None)
                    source_item_cache[source_path] = source_item
                    source_paths_to_cleanup.add(source_path)
                    outcomes.append({"record_id": selection["record_id"], "outcome": "merged", "media_path": destination_path, "subtitle_path": destination_subtitle, "status": "needs_review", "status_reason": "destination_conflict", "destination_record_id": destination_provenance.get("record_id")})
                    continue
                source_map = source_item.setdefault("subtitle_provenance", {})
                source_map.pop(source_subtitle, None)
                if destination_path == source_path:
                    source_map[destination_subtitle] = source_provenance
                    target_item = source_item
                else:
                    destination_had_item = isinstance(destination_item, dict)
                    if destination_had_item:
                        source_metadata = copy.deepcopy(source_item)
                        source_metadata["subtitle_provenance"] = {}
                        destination_correction_authority.setdefault(
                            destination_path,
                            isinstance(destination_item.get("search_overrides"), dict),
                        )
                        target_item = merge_retry_items(
                            destination_item,
                            source_metadata,
                            destination_correction_authoritative=destination_correction_authority[destination_path],
                        )
                    else:
                        source_metadata = copy.deepcopy(source_item)
                        source_metadata["subtitle_provenance"] = {}
                        target_item = source_metadata
                    target_item["path"] = destination_path
                    target_item.setdefault("subtitle_provenance", {})[destination_subtitle] = source_provenance
                    if destination_had_item:
                        _archive_source_retry_snapshot(
                            target_item,
                            target_item["subtitle_provenance"][destination_subtitle],
                            source_item_snapshot,
                            source_provenance.get("record_id"),
                        )
                    source_provenance["relinked_at"] = datetime.now().astimezone().isoformat()
                    items_state[destination_path] = target_item
                    source_item_cache[source_path] = source_item
                    source_paths_to_cleanup.add(source_path)
                candidate_state.setdefault("pending_library_repairs", {})[str(source_provenance["record_id"])] = {
                    "source_media_path": source_path,
                    "source_subtitle_path": source_subtitle,
                    "expected_media_path": destination_path,
                    "expected_subtitle_path": destination_subtitle,
                    "bad_sync": bool(source_provenance.get("bad_sync", False)),
                    "search_overrides": copy.deepcopy((source_provenance.get("media_snapshot") or {}).get("search_overrides")),
                }
                outcomes.append({"record_id": selection["record_id"], "outcome": "repaired", "media_path": destination_path, "subtitle_path": destination_subtitle, "status": "available", "status_reason": "present", "destination_record_id": None})
            for source_path in sorted(source_paths_to_cleanup):
                source_item = source_item_cache.get(source_path)
                if isinstance(source_item, dict) and not (source_item.get("subtitle_provenance") or {}):
                    items_state.pop(source_path, None)
            try:
                automation_retry_state.clear()
                automation_retry_state.update(candidate_state)
                save_automation_retry_state_locked()
            except StorageUnavailableError:
                automation_retry_state.clear()
                automation_retry_state.update(state_before)
                return _repair_error(503, "storage_unavailable", "Repair metadata could not be saved; durable state was preserved.")
    response_payload = {
        "success": True,
        "metadata_only": True,
        "preview_id": request.preview_id,
        "applied_at": datetime.now().astimezone().isoformat(),
        "summary": {
            "selected": len(outcomes),
            "repaired": sum(item["outcome"] == "repaired" for item in outcomes),
            "merged": sum(item["outcome"] == "merged" for item in outcomes),
            "unchanged": sum(item["outcome"] == "unchanged" for item in outcomes),
        },
        "items": outcomes,
    }
    with automation_retry_lock:
        pending_projection_snapshot = copy.deepcopy(automation_retry_state.get("pending_library_repairs") or {})
    try:
        _replay_pending_library_repairs(pending_projection_snapshot)
    except Exception as exc:
        log_api.error(f"library projection after repair commit failed: {exc}")
        with inventory_preview_lock:
            stored = inventory_previews.get(request.preview_id)
            if stored is not None:
                stored["projection_pending_selections"] = copy.deepcopy(requested_selections)
                stored["projection_pending_response"] = copy.deepcopy(response_payload)
        return _repair_error(503, "projection_pending", "Repair links were saved; library metadata projection is pending.", metadata_committed=True)
    with inventory_preview_lock:
        stored = inventory_previews.get(request.preview_id)
        if stored is not None:
            stored["consumed_selections"] = requested_selections
            stored["consumed_response"] = copy.deepcopy(response_payload)
    return JSONResponse(status_code=200, content=response_payload)


@app.post("/api/subtitles/downloaded/repair/apply")
async def apply_downloaded_subtitle_repairs(request: InventoryRepairApplyRequest) -> Response:
    """Apply repair metadata while holding the common mutation admission."""
    if not _try_start_inventory_mutation("repair"):
        return _repair_error(409, "repair_busy", "A scan or download is active; retry after it finishes.")
    try:
        return await _apply_downloaded_subtitle_repairs_impl(request)
    finally:
        _finish_inventory_mutation("repair")


@app.get("/api/subtitles/worklist")
def get_subtitle_worklist(
    q: str = "",
    include_upgrades: bool = False,
    language: str = "",
    status: str = "all",
    media_type: str = "all",
    sort: str = "title",
    offset: int = 0,
    limit: int = 50,
) -> Dict[str, Any]:
    """Project the current missing/upgrade targets without mutating state."""
    require_storage_ready("settings", "library", "ignored", "automation_retry", "provider_runtime")
    if len(str(q or "")) > 300:
        raise HTTPException(status_code=422, detail="q must be at most 300 characters")
    if offset < 0 or limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="offset must be >= 0 and limit must be between 1 and 200")
    normalized_status = str(status or "all").strip().lower() or "all"
    if normalized_status != "all" and normalized_status not in WORKLIST_STATUSES:
        raise HTTPException(status_code=422, detail="Invalid worklist status")
    normalized_type = str(media_type or "all").strip().lower() or "all"
    if normalized_type != "all" and normalized_type not in {"movie", "episode", "video"}:
        raise HTTPException(status_code=422, detail="Invalid media_type")
    normalized_sort = str(sort or "title").strip().lower() or "title"
    if normalized_sort not in {"title", "next_eligible", "last_attempt"}:
        raise HTTPException(status_code=422, detail="Invalid sort")
    language_token = str(language or "").strip().lower()
    if language_token and language_token != "all":
        resolved, _ = resolve_language_input(language_token)
        language_token = canonical_language(resolved or language_token) or ""
        if not language_token:
            raise HTTPException(status_code=422, detail="Invalid language")

    settings, snapshot, now_ts = _read_worklist_snapshot()
    desired = normalize_requested_languages(settings.languages)
    queried = query_worklist_rows(
        snapshot.rows,
        query=q,
        include_upgrades=bool(include_upgrades),
        language=language_token,
        status=normalized_status,
        media_type=normalized_type,
        sort=normalized_sort,
        offset=offset,
        limit=limit,
        desired_languages=desired,
    )
    enriched: List[Dict[str, Any]] = []
    for row in queried["items"]:
        media = snapshot.media_by_target.get(str(row.get("target_id") or ""))
        if isinstance(media, dict):
            # Only page copies receive time-dependent values and live file checks.
            if row["status"] == "eligible":
                row["next_eligible_at"] = to_iso_from_unix_ts(now_ts)
            row["age_policy"] = compute_media_age_policy(media, settings, now_ts=now_ts)
            retry_item = _get_retry_item_for_media_readonly(media) or {}
            provenance = retry_item.get("subtitle_provenance") if isinstance(retry_item.get("subtitle_provenance"), dict) else {}
            evidence = []
            for item in build_subtitle_inventory(media, provenance):
                if str(item.get("language") or "").strip().lower() != str(row.get("language") or "").strip().lower():
                    continue
                item = {
                    "language": item.get("language"),
                    "source": item.get("source"),
                    "path": item.get("path"),
                    "subtitle_exists": item.get("subtitle_exists"),
                    "provider": item.get("provider"),
                    "score_raw": item.get("score_raw"),
                    "score_percent": item.get("score_percent"),
                    "matches": item.get("matches") or [],
                    "downloaded_at": item.get("downloaded_at"),
                    "bad_sync": bool(item.get("bad_sync", False)),
                    "record_id": None,
                }
                for subtitle_path, raw_provenance in provenance.items():
                    if normalize_fs_path(str(subtitle_path or "")) == normalize_fs_path(str(item.get("path") or "")) and isinstance(raw_provenance, dict):
                        item["record_id"] = str(raw_provenance.get("record_id") or "").strip().lower() or None
                        break
                evidence.append(item)
            row["current_subtitles"] = evidence
        enriched.append(row)
    with inventory_mutation_lock:
        operation_reason = _runtime_operation_reason_locked()
    busy = bool(operation_reason)
    for row in enriched:
        row["can_download"] = bool(row.get("can_download")) and not busy
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "total": queried["total"],
        "offset": offset,
        "limit": limit,
        "desired_languages": desired,
        "facets": queried["facets"],
        "operation": {"busy": busy, "reason": operation_reason},
        "policy": {
            "backoff_enabled": bool(getattr(settings, "automation_download_backoff_enabled", True)),
            "replace_if_better_score": bool(getattr(settings, "automation_replace_if_better_score", True)),
            "upgrade_until_score_percent": int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0),
            "download_min_score_percent": int(getattr(settings, "download_min_score_percent", 60) or 0),
            "release_max_age_years": int(getattr(settings, "automation_download_release_max_age_years", 0) or 0),
            "provider_cooldown_minutes": int(getattr(settings, "provider_cooldown_minutes", 0) or 0),
        },
        "provider_cooldowns": _worklist_cooldowns(settings, now_ts),
        "items": enriched,
    }


def _worklist_error(status_code: int, code: str, detail: str, targets: Optional[Sequence[Dict[str, str]]] = None) -> JSONResponse:
    payload: Dict[str, Any] = {"detail": detail, "code": code}
    if targets is not None:
        payload["targets"] = list(targets)
    return JSONResponse(status_code=status_code, content=payload)


def _worklist_selection_rows(
    settings: AppSettings,
    *,
    include_upgrades: bool = True,
) -> Tuple[List[str], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    rows, media_by_target, _ = _worklist_projection_rows(
        settings,
        [item for item in library_manager.get_all() if isinstance(item, dict)],
        now_ts=time.time(),
        include_upgrades=include_upgrades,
    )
    return [str(row.get("target_id") or "") for row in rows], {str(row.get("target_id")): row for row in rows}, media_by_target


def _worklist_validate_ids(request: WorklistSelectionRequest, rows_by_id: Mapping[str, Dict[str, Any]]) -> Tuple[List[str], Optional[JSONResponse]]:
    try:
        target_ids, unknown = validate_worklist_selection(request.target_ids, rows_by_id)
    except ValueError as exc:
        return [], _worklist_error(400, "invalid_selection", str(exc))
    if unknown:
        return [], _worklist_error(409, "selection_stale", "One or more subtitle targets changed; refresh the worklist.", unknown)
    return target_ids, None


@app.post("/api/subtitles/worklist/download")
def download_subtitle_worklist(request: WorklistSelectionRequest) -> Response:
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry", "provider_runtime")
    settings = settings_manager.get()
    _, rows_by_id, _ = _worklist_selection_rows(settings, include_upgrades=True)
    target_ids, error = _worklist_validate_ids(request, rows_by_id)
    if error is not None:
        return error
    reason_map = {"blocked_backoff": "retry_backoff", "blocked_age": "release_age_limit", "retired": "retry_retired"}
    batch_id = uuid.uuid4().hex[:8]
    if not _try_start_manual_download(batch_id):
        return _worklist_error(409, "worklist_busy", "Another scan or download operation is active.")
    skipped_targets: List[Dict[str, str]] = []
    try:
        # Rebuild the complete projection only after admission.  This closes
        # the validation-to-admission gap: a target changed by an actor that
        # arrived before this reservation is rejected all-or-none, before any
        # staging directory or provider call is created.
        current_settings = settings_manager.get()
        _, fresh_rows_by_id, _ = _worklist_selection_rows(current_settings, include_upgrades=True)
        fresh_target_ids, fresh_error = _worklist_validate_ids(request, fresh_rows_by_id)
        if fresh_error is not None:
            return fresh_error
        settings = current_settings
        target_ids = fresh_target_ids
        rows_by_id = fresh_rows_by_id
        stale: List[Dict[str, str]] = []
        for target_id in target_ids:
            row = rows_by_id.get(target_id)
            if not isinstance(row, dict):
                stale.append({"target_id": target_id, "reason": "target_changed"})
            elif str(row.get("status") or "") != "eligible":
                stale.append({"target_id": target_id, "reason": reason_map.get(str(row.get("status") or ""), "target_changed")})
        if stale:
            return _worklist_error(409, "selection_stale", "One or more selected subtitle targets are no longer eligible.", stale)

        grouped: Dict[Tuple[str, ...], List[str]] = {}
        desired = normalize_requested_languages(settings.languages)
        submitted: List[str] = []
        by_path: Dict[str, Set[str]] = {}
        display_path: Dict[str, str] = {}
        for target_id in target_ids:
            row = rows_by_id[target_id]
            path_key = normalize_fs_path(str(row.get("media_path") or ""))
            by_path.setdefault(path_key, set()).add(str(row.get("language") or ""))
            display_path[path_key] = str(row.get("media_path") or "")
        for path_key, languages in by_path.items():
            language_tuple = tuple(lang for lang in desired if lang in languages)
            if language_tuple:
                grouped.setdefault(language_tuple, []).append(display_path[path_key])
        initial_groups = list(grouped.items())
        selected_requested = [
            language for language in desired
            if any(str(rows_by_id[target_id].get("language") or "") == language for target_id in target_ids)
        ]

        def group_preflight(languages: Tuple[str, ...], paths: List[str]) -> Tuple[Any, ...]:
            current_settings = settings_manager.get()
            _, fresh_rows, _ = _worklist_selection_rows(current_settings, include_upgrades=True)
            current_target_ids: List[str] = []
            for path in paths:
                path_key = normalize_fs_path(path)
                current_target_ids.extend(
                    target_id for target_id in target_ids
                    if normalize_fs_path(str(rows_by_id[target_id].get("media_path") or "")) == path_key
                    and str(rows_by_id[target_id].get("language") or "") in languages
                )
            stale_group: List[Dict[str, str]] = []
            for target_id in current_target_ids:
                current = fresh_rows.get(target_id)
                if not current:
                    stale_group.append({"target_id": target_id, "reason": "target_changed"})
                elif str(current.get("status") or "") != "eligible":
                    stale_group.append({"target_id": target_id, "reason": reason_map.get(str(current.get("status") or ""), "target_changed")})
            if stale_group:
                # A changed group stops the batch. Remaining targets were never
                # submitted and must be represented explicitly.
                seen = {item["target_id"] for item in stale_group}
                for remaining_target in target_ids:
                    if remaining_target not in seen and remaining_target not in submitted:
                        skipped_targets.append({"target_id": remaining_target, "reason": "target_changed"})
                return False, stale_group
            return True, paths, languages, current_settings

        def group_submitted(languages: Tuple[str, ...], paths: List[str]) -> None:
            path_keys = {normalize_fs_path(path) for path in paths}
            for target_id in target_ids:
                row = rows_by_id.get(target_id) or {}
                if (
                    normalize_fs_path(str(row.get("media_path") or "")) in path_keys
                    and str(row.get("language") or "") in languages
                    and target_id not in submitted
                ):
                    submitted.append(target_id)

        result = _execute_manual_download_groups(
            grouped=initial_groups,
            settings=settings,
            normalized_requested=selected_requested,
            batch_id=batch_id,
            conflict_session_id=uuid.uuid4().hex[:16],
            group_preflight=group_preflight,
            on_group_submitted=group_submitted,
        )
        for target_id in target_ids:
            if target_id not in submitted and not any(item.get("target_id") == target_id for item in skipped_targets):
                skipped_targets.append({"target_id": target_id, "reason": "cancelled" if result.get("cancelled") else "target_changed"})
        result["worklist"] = {
            "selected_target_ids": target_ids,
            "submitted_target_ids": submitted,
            "skipped_targets": skipped_targets,
        }
        return JSONResponse(status_code=200, content=result)
    finally:
        _finish_manual_download()


@app.post("/api/subtitles/worklist/reset-retry")
def reset_subtitle_worklist_retry(request: WorklistSelectionRequest) -> Response:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    settings = settings_manager.get()
    _, rows_by_id, _ = _worklist_selection_rows(settings, include_upgrades=True)
    target_ids, error = _worklist_validate_ids(request, rows_by_id)
    if error is not None:
        return error
    if not _try_start_inventory_mutation("reset"):
        return _worklist_error(409, "worklist_busy", "Another scan or download operation is active.")
    reset_count = 0
    unchanged_count = 0
    try:
        # Re-resolve under the shared reservation so a state change between
        # the initial validation and admission cannot reset the wrong target.
        current_settings = settings_manager.get()
        _, fresh_rows_by_id, _ = _worklist_selection_rows(current_settings, include_upgrades=True)
        fresh_stale = [
            {"target_id": target_id, "reason": "target_changed"}
            for target_id in target_ids
            if target_id not in fresh_rows_by_id
        ]
        if fresh_stale:
            return _worklist_error(409, "selection_stale", "One or more subtitle targets changed; refresh the worklist.", fresh_stale)
        rows_by_id = fresh_rows_by_id
        with inventory_mutation_lock:
            with automation_retry_lock:
                for target_id in target_ids:
                    row = rows_by_id[target_id]
                    path_key = normalize_fs_path(str(row.get("media_path") or ""))
                    item = (automation_retry_state.get("items") or {}).get(path_key)
                    languages = item.get("languages") if isinstance(item, dict) and isinstance(item.get("languages"), dict) else None
                    state = languages.get(str(row.get("language") or "")) if isinstance(languages, dict) else None
                    if not isinstance(state, dict):
                        unchanged_count += 1
                        continue
                    changed = any([
                        int(state.get("attempt_count", 0) or 0) != 0,
                        float(state.get("next_eligible_at", 0.0) or 0.0) != 0.0,
                        str(state.get("last_result") or "") != "",
                        state.get("retired_at") is not None,
                        state.get("retire_reason") is not None,
                    ])
                    if not changed:
                        unchanged_count += 1
                        continue
                    state["attempt_count"] = 0
                    state["next_eligible_at"] = 0.0
                    state["last_result"] = ""
                    state["retired_at"] = None
                    state["retire_reason"] = None
                    reset_count += 1
                if reset_count:
                    try:
                        save_automation_retry_state_locked()
                    except StorageUnavailableError:
                        # The store normally restores this snapshot itself;
                        # keep the handler safe when the save seam is fault
                        # injected or wrapped by a caller.
                        durable = copy.deepcopy(automation_retry_durable_snapshot)
                        automation_retry_state.clear()
                        automation_retry_state.update(durable)
                        raise
        return JSONResponse(status_code=200, content={
            "success": True,
            "reset_count": reset_count,
            "unchanged_count": unchanged_count,
            "target_ids": target_ids,
            "message": f"Retry state reset for {reset_count} subtitle targets.",
        })
    finally:
        _finish_inventory_mutation("reset")


@app.get("/api/media/details")
def get_media_details(path: str) -> Dict[str, Any]:
    """Get detailed subtitle/download diagnostics for a single media item."""
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    # Capture the raw library row and authoritative correction under the
    # documented inventory -> retry lock order.  The nested media projection
    # and top-level metadata must be derived from this one snapshot.
    with inventory_mutation_lock:
        media_item = require_library_media_item(path)
        correction_envelope = get_search_override_for_path_readonly(str(media_item.get("path") or ""))
        search_metadata = build_search_metadata(media_item, correction_envelope)
        effective_media_item = project_effective_media(media_item, correction_envelope)
        effective_media_item["search_metadata"] = copy.deepcopy(search_metadata)
    media_for_response = with_subtitle_bad_sync_defaults(effective_media_item)

    settings = settings_manager.get()
    requested_languages = normalize_requested_languages(settings.languages)
    details_now_ts = time.time()
    eligibility_projection = _evaluate_download_eligibility(
        media=effective_media_item,
        settings=settings,
        requested=requested_languages,
        now_ts=details_now_ts,
        backoff_enabled=bool(getattr(settings, "automation_download_backoff_enabled", True)),
        replace_if_better_score=bool(getattr(settings, "automation_replace_if_better_score", True)),
        upgrade_until_score_percent=int(getattr(settings, "automation_upgrade_until_score_percent", 80) or 0),
    ) or {
        "age_policy": compute_media_age_policy(effective_media_item, settings, now_ts=details_now_ts),
        "_retry_eligibility": {},
    }
    age_policy = dict(eligibility_projection.get("age_policy") or {})
    retry_eligibility = eligibility_projection.get("_retry_eligibility") or {}
    automation_backoff, last_download, subtitle_provenance = build_automation_backoff_payload(
        str(media_item.get("path") or ""),
        requested_languages,
        media=media_item,
        retry_eligibility=retry_eligibility,
        now_ts=details_now_ts,
    )
    subtitle_inventory = build_subtitle_inventory(media_for_response, subtitle_provenance)
    rules = settings.subtitle_coverage
    media_for_response["coverage_status"] = coverage_status(media_for_response, requested_languages, rules)
    for row in subtitle_inventory:
        if row.get("track"):
            row["coverage"] = asdict(embedded_coverage(row["track"], rules))
        elif row.get("path"):
            row["coverage"] = asdict(external_coverage(row, rules))
    next_auto_attempt = build_next_auto_attempt_payload(
        media=media_item,
        settings=settings,
        age_policy=age_policy,
        automation_backoff=automation_backoff,
        retry_eligibility=retry_eligibility,
        now_ts=details_now_ts,
    )

    return {
        "media": media_for_response,
        "search_metadata": search_metadata,
        "subtitle_inventory": subtitle_inventory,
        "rejection_counts": {
            language: len(rows) for language, rows in
            ((_get_retry_item_for_path_readonly(path) or {}).get("rejected_subtitles") or {}).items() if rows
        },
        "last_download": last_download,
        "automation_backoff": automation_backoff,
        "next_auto_attempt": next_auto_attempt,
        "age_policy": age_policy,
    }


def _search_metadata_error(status_code: int, detail: str, code: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"detail": detail, "code": code})


def _find_visible_library_media(path_value: str) -> Optional[Dict[str, Any]]:
    candidate = library_manager.get_by_path(path_value)
    if candidate is not None and not ignored_manager.is_ignored(str(candidate["path"]).strip()):
        return candidate
    return None


def _mutate_search_metadata(
    *,
    path_value: str,
    expected_revision: str,
    values: Optional[Dict[str, Any]],
) -> JSONResponse | Dict[str, Any]:
    """Persist one correction/reset and its exact-path retry reset atomically."""
    with inventory_mutation_lock:
        raw_media = _find_visible_library_media(path_value)
        if raw_media is None:
            return _search_metadata_error(404, "Media item not found", "media_not_found")
        with automation_retry_lock:
            normalized_path = normalize_fs_path(str(raw_media.get("path") or path_value))
            items = automation_retry_state.setdefault("items", {})
            existing_item = items.get(normalized_path)
            current_envelope = normalize_search_override_envelope(
                existing_item.get("search_overrides") if isinstance(existing_item, dict) else None
            )
            current_metadata = build_search_metadata(raw_media, current_envelope)
            if str(expected_revision).strip().lower() != str(current_metadata.get("revision") or ""):
                return _search_metadata_error(409, "Media details changed; reload before saving.", "search_metadata_stale")

            current_values = current_envelope.get("values") if current_envelope else None
            if values is None:
                changed = current_envelope is not None and current_values is not None
            else:
                changed = current_envelope is None or current_values != values
            if not changed:
                return {
                    "success": True,
                    "changed": False,
                    "path": str(raw_media.get("path") or path_value),
                    "search_metadata": current_metadata,
                    "retry_reset": {"languages": [], "reset_count": 0},
                    "download_started": False,
                    "message": "Search corrections reset to detected values. No download was started." if values is None else "Search corrections saved. No download was started.",
                }

            before_state = copy.deepcopy(automation_retry_state)
            before_durable = copy.deepcopy(automation_retry_durable_snapshot)
            item = ensure_retry_item_locked(str(raw_media.get("path") or path_value))
            previous_revision = int(current_envelope.get("revision", 0) or 0) if current_envelope else 0
            item["search_overrides"] = {
                "version": 1,
                "revision": previous_revision + 1,
                "values": copy.deepcopy(values),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            changed_languages, reset_count = _clear_retry_languages_locked(item)
            try:
                save_automation_retry_state_locked()
            except Exception:
                # Keep the in-memory candidate and the durable snapshot aligned
                # even when a test or storage adapter fails before its own
                # rollback seam runs.
                automation_retry_state.clear()
                automation_retry_state.update(before_state)
                automation_retry_durable_snapshot.clear()
                automation_retry_durable_snapshot.update(before_durable)
                raise
            updated_metadata = build_search_metadata(raw_media, item.get("search_overrides"))
            return {
                "success": True,
                "changed": True,
                "path": str(raw_media.get("path") or path_value),
                "search_metadata": updated_metadata,
                "retry_reset": {"languages": changed_languages, "reset_count": reset_count},
                "download_started": False,
                "message": "Search corrections reset to detected values. No download was started." if values is None else "Search corrections saved. No download was started.",
            }


@app.put("/api/media/search-metadata", response_model=None)
async def save_search_metadata(request: SearchMetadataMutationRequest) -> Response | Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    if not _try_start_inventory_mutation("search_metadata"):
        return _search_metadata_error(409, "Another scan or download operation is active.", "search_metadata_busy")
    try:
        values = canonicalize_override_values(request.overrides.model_dump())
        return _mutate_search_metadata(
            path_value=request.path,
            expected_revision=request.expected_revision,
            values=values,
        )
    finally:
        _finish_inventory_mutation("search_metadata")


@app.delete("/api/media/search-metadata", response_model=None)
async def reset_search_metadata(request: SearchMetadataResetRequest) -> Response | Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    if not _try_start_inventory_mutation("search_metadata"):
        return _search_metadata_error(409, "Another scan or download operation is active.", "search_metadata_busy")
    try:
        return _mutate_search_metadata(
            path_value=request.path,
            expected_revision=request.expected_revision,
            values=None,
        )
    finally:
        _finish_inventory_mutation("search_metadata")


@app.get("/api/ignored")
async def get_ignored_items() -> List[Dict[str, str]]:
    """Get currently found ignored items."""
    require_storage_ready("ignored")
    return ignored_manager.get_existing_items()


@app.post("/api/ignored")
async def add_ignored_item(request: IgnoreRequest) -> Dict[str, Any]:
    """Ignore a media path and remove it from tracked library."""
    require_storage_ready("ignored", "library")
    if not _try_start_inventory_mutation("ignored"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
    try:
        ignored_manager.add(request.path)
        library_manager.remove_file(request.path)
        return {"success": True, "path": request.path}
    finally:
        _finish_inventory_mutation("ignored")


@app.delete("/api/ignored")
async def remove_ignored_item(request: IgnoreRequest) -> Dict[str, Any]:
    """Remove a media path from ignored list."""
    require_storage_ready("settings", "ignored", "library")
    if not _try_start_inventory_mutation("ignored"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
    try:
        ignored_manager.remove(request.path)
        settings = settings_manager.get()
        enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
        rescan_result = run_scan_script(
            [request.path],
            batch_size=settings.scan_batch_size,
            ignored_paths=ignored_manager.get_all_paths(),
            excluded_paths=enabled_excluded_paths,
            embedded_subtitle_detection_enabled=settings.embedded_subtitle_detection_enabled,
            embedded_subtitle_parser_mode=settings.embedded_subtitle_parser_mode,
            detect_subdir_external_subtitles=settings.detect_subdir_external_subtitles,
            copy_subdir_subtitles_next_to_media=settings.copy_subdir_subtitles_next_to_media,
            desired_languages=settings.languages,
            coverage_rules=settings.subtitle_coverage,
            scan_metadata_cache_enabled=settings.scan_metadata_cache_enabled,
            scan_cache_ttl_days=settings.scan_cache_ttl_days,
            force_refresh_metadata=True,
            max_timeout_seconds=settings.scan_timeout_deep_seconds,
            stall_timeout_seconds=settings.scan_stall_timeout_seconds,
        )
        if rescan_result.get("success") and rescan_result.get("files"):
            update_library_batch_preserving_bad_sync(rescan_result.get("files", []))
        return {"success": True, "path": request.path}
    finally:
        _finish_inventory_mutation("ignored")


@app.get("/api/ignored/view", response_class=PlainTextResponse)
async def get_ignored_text_view() -> str:
    """Get editable plain-text ignored list."""
    require_storage_ready("ignored")
    return ignored_manager.to_simple_text()


@app.put("/api/ignored/view")
async def update_ignored_text_view(request: IgnoredTextUpdate) -> Dict[str, Any]:
    """Replace ignored list from plain-text lines."""
    require_storage_ready("ignored", "library")
    if not _try_start_inventory_mutation("ignored"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
    try:
        ignored_manager.replace_from_text(request.text)
        ignored_paths = ignored_manager.get_all_paths()
        library_manager.remove_paths(ignored_paths)
        return {"success": True, "count": len(ignored_paths)}
    finally:
        _finish_inventory_mutation("ignored")


@app.delete("/api/ignored/view/item")
async def remove_ignored_view_item(request: IgnoreRequest) -> Dict[str, Any]:
    """Remove a single ignored item from plain-text viewer."""
    require_storage_ready("settings", "ignored", "library")
    if not _try_start_inventory_mutation("ignored"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
    try:
        ignored_manager.remove(request.path)
        settings = settings_manager.get()
        enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
        rescan_result = run_scan_script(
            [request.path],
            batch_size=settings.scan_batch_size,
            ignored_paths=ignored_manager.get_all_paths(),
            excluded_paths=enabled_excluded_paths,
            embedded_subtitle_detection_enabled=settings.embedded_subtitle_detection_enabled,
            embedded_subtitle_parser_mode=settings.embedded_subtitle_parser_mode,
            detect_subdir_external_subtitles=settings.detect_subdir_external_subtitles,
            copy_subdir_subtitles_next_to_media=settings.copy_subdir_subtitles_next_to_media,
            desired_languages=settings.languages,
            coverage_rules=settings.subtitle_coverage,
            scan_metadata_cache_enabled=settings.scan_metadata_cache_enabled,
            scan_cache_ttl_days=settings.scan_cache_ttl_days,
            force_refresh_metadata=True,
            max_timeout_seconds=settings.scan_timeout_deep_seconds,
            stall_timeout_seconds=settings.scan_stall_timeout_seconds,
        )
        if rescan_result.get("success") and rescan_result.get("files"):
            update_library_batch_preserving_bad_sync(rescan_result.get("files", []))
        return {"success": True, "path": request.path}
    finally:
        _finish_inventory_mutation("ignored")


@app.get("/api/languages")
async def get_languages() -> List[Dict[str, str]]:
    """Return supported language codes for manual subtitle assignment."""
    return get_supported_languages()


@app.post("/api/subtitles/preview")
async def subtitle_preview(request: SubtitlePreviewRequest) -> Dict[str, Any]:
    """Return a plain text subtitle preview snippet."""
    return read_subtitle_preview(request.subtitle_path, request.max_lines)


@app.post("/api/subtitles/sync-intent")
async def create_subtitle_sync_intent(request: SubtitleSyncIntentRequest) -> Dict[str, Any]:
    """Record a non-mutating subtitle sync intent for future synchronization workflow."""
    require_storage_ready("library", "ignored")
    media_item = require_library_media_item(request.video_path)
    subtitle_entry = find_external_subtitle_for_media(media_item, request.subtitle_path)
    if not subtitle_entry:
        raise HTTPException(status_code=404, detail="Subtitle not found for media item")

    media_path = str(media_item.get("path") or "").strip()
    subtitle_path = str(subtitle_entry.get("path") or "").strip()
    if not subtitle_path or not os.path.exists(subtitle_path):
        raise HTTPException(status_code=404, detail="Subtitle file not found")
    if not os.path.isfile(subtitle_path):
        raise HTTPException(status_code=400, detail="Target subtitle path is not a file")

    media_label = media_label_from_file_entry(media_item)
    subtitle_name = Path(subtitle_path).name
    source = str(subtitle_entry.get("source") or "local").strip().lower() or "local"
    log_api.activity(
        f"Subtitle sync intent recorded: media={media_label}, subtitle={subtitle_name}, source={source}."
    )
    log_api.info(
        "Subtitle sync intent requested "
        f"video_path={media_path} subtitle_path={subtitle_path} source={source}"
    )
    return {
        "success": True,
        "message": "Subtitle sync intent recorded",
        "video_path": media_path,
        "subtitle_path": subtitle_path,
        "source": source,
    }


@app.post("/api/subtitles/rejections/clear")
def clear_subtitle_rejections(request: ClearRejectionsRequest) -> Dict[str, Any]:
    require_storage_ready("library", "automation_retry")
    if not _try_start_inventory_mutation("clear_rejections"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active.")
    try:
        with inventory_mutation_lock:
            media = require_library_media_item(request.video_path)
            with automation_retry_lock:
                item = automation_retry_state["items"].get(normalize_fs_path(media["path"])) or {}
                history = item.get("rejected_subtitles", {})
                removed = history.pop(request.language, [])
                if removed:
                    save_automation_retry_state_locked()
                return {"success": True, "cleared": len(removed)}
    finally:
        _finish_inventory_mutation("clear_rejections")


@app.post("/api/subtitles/bad-sync")
async def set_subtitle_bad_sync(request: SubtitleBadSyncRequest) -> Dict[str, Any]:
    """Toggle persistent bad-sync metadata for an external subtitle entry."""
    require_storage_ready("library", "automation_retry")
    media_item = require_library_media_item(request.video_path)
    subtitle_entry = find_subtitle_for_media(media_item, request.subtitle_path)
    if not subtitle_entry:
        raise HTTPException(status_code=404, detail="Subtitle not found for media item")
    source = str(subtitle_entry.get("source") or "local").strip().lower() or "local"
    if not is_external_subtitle_source(source):
        raise HTTPException(status_code=400, detail="Bad sync toggle is supported only for external subtitle files")

    subtitle_path = str(subtitle_entry.get("path") or "").strip()
    if not subtitle_path:
        raise HTTPException(status_code=400, detail="Subtitle path is required")

    next_value = bool(request.bad_sync)
    subtitle_ops = SubtitleFileOperations(
        library=library_manager,
        canonical_language=canonical_language,
        subtitle_extensions=SUBTITLE_EXTENSIONS,
    )
    if not _try_start_inventory_mutation("bad_sync"):
        raise HTTPException(status_code=409, detail="A scan or download operation is active; retry after it finishes.")
    try:
        with inventory_mutation_lock:
            language = canonical_language(subtitle_entry.get("language"))
            digest = ""
            if next_value and language and not is_unresolved_language(language):
                digest = subtitle_file_fingerprint(subtitle_path, language)
            if not subtitle_ops.set_bad_sync(str(media_item.get("path") or ""), subtitle_path, next_value, digest):
                raise HTTPException(status_code=404, detail="Subtitle not found for media item")

            if digest:
                with automation_retry_lock:
                    item = ensure_retry_item_for_media_locked(media_item, persist=False)
                    history = item.setdefault("rejected_subtitles", {})
                    history[language] = [digest, *[x for x in history.get(language, []) if x != digest][:19]]
                    provenance = (item.get("subtitle_provenance") or {}).get(normalize_fs_path(subtitle_path)) or {}
                    save_automation_retry_state_locked()
                if provenance.get("published_digest"):
                    try:
                        if provenance["published_digest"] == subtitle_recovery.digest(subtitle_path):
                            _record_provider_outcomes([("reported", provenance, media_item.get("type"))])
                    except OSError:
                        log_download.warning("Cannot verify subtitle for provider attribution.")

        media_label = media_label_from_file_entry(media_item)
        subtitle_name = Path(subtitle_path).name or subtitle_path
        action_label = "marked bad sync" if next_value else "cleared bad sync"
        sync_store.update_queue(remove=[health_checks.item_key(media_item["path"], subtitle_path)])
        _refresh_health_target(media_item["path"], subtitle_path, "mark")
        log_storage.activity(f"Subtitle {action_label} for {media_label}: {subtitle_name}.")
        log_api.info(
            f"Subtitle bad-sync updated video_path={str(media_item.get('path') or '').strip()} "
            f"subtitle_path={subtitle_path} bad_sync={next_value}"
        )

        return {
            "success": True,
            "video_path": str(media_item.get("path") or "").strip(),
            "subtitle_path": subtitle_path,
            "bad_sync": next_value,
            "remembered": bool(digest),
        }
    finally:
        _finish_inventory_mutation("bad_sync")


@app.get("/api/fs/root")
async def get_fs_root() -> Dict[str, Any]:
    """Return media root for folder browsing in container mode."""
    require_storage_ready("settings")
    media_root = ensure_container_mode()
    return {"media_root": media_root}


@app.get("/api/fs/access")
def check_folder_access(path: str) -> Dict[str, Any]:
    """Check a selected root without creating files or changing scan history."""
    require_storage_ready("settings")
    root = normalize_media_root(settings_manager.get().media_root)
    folder = validate_path_for_mode(path, get_effective_path_mode(), root, "Scan")
    try:
        with os.scandir(folder) as entries:
            next(entries, None)
    except OSError as exc:
        return {"readable": False, "writable": None, "error": exc.strerror}
    if not os.access(folder, os.X_OK):
        return {"readable": False, "writable": None, "error": "Cannot traverse folder"}
    return {"readable": True, "writable": os.access(folder, os.W_OK)}


@app.get("/api/fs/list")
def list_fs_dirs(path: Optional[str] = None) -> Dict[str, Any]:
    """List subdirectories under media root."""
    require_storage_ready("settings")
    media_root = ensure_container_mode()
    normalized = validate_browse_path(path, media_root)
    real_path = os.path.normpath(normalized)

    if not os.path.isdir(real_path):
        raise HTTPException(status_code=404, detail="Folder not found")

    entries: List[Dict[str, Any]] = []
    try:
        for entry in os.scandir(real_path):
            if not entry.is_dir():
                continue
            if entry.name.startswith("."):
                continue
            child_path = posixpath.normpath(posixpath.join(normalized, entry.name))
            has_children = False
            try:
                with os.scandir(entry.path) as child_scan:
                    for child in child_scan:
                        if child.is_dir() and not child.name.startswith("."):
                            has_children = True
                            break
            except Exception:
                has_children = False
            entries.append({
                "name": entry.name,
                "path": child_path,
                "has_children": has_children
            })
    except PermissionError:
        raise HTTPException(status_code=403, detail="Permission denied")

    entries.sort(key=lambda item: item["name"].lower())
    return {"path": normalized, "entries": entries}


@app.get("/api/settings")
async def get_settings() -> Dict[str, Any]:
    """Get current application settings."""
    require_storage_ready("settings")
    settings = settings_manager.get()
    return build_settings_response(settings)


@app.get("/api/providers/catalog")
async def get_provider_catalog() -> Dict[str, Any]:
    """Get available subtitle providers and provider metadata."""
    require_storage_ready("settings")
    settings = settings_manager.get()
    return build_provider_catalog_payload(settings)


@app.get("/api/providers/statistics")
def get_provider_statistics(period: int = Query(30, ge=1, le=90),
                            language: str = Query("*", max_length=12),
                            media: Literal["all", "movie", "episode", "video"] = "all"):
    require_storage_ready("settings", "provider_runtime")
    settings = settings_manager.get()
    with provider_runtime_lock:
        return provider_statistics.report(provider_runtime_state.get("statistics", {}), period,
                                          language.lower(), media, alerts=settings.provider_statistics_alerts)


@app.get("/api/providers/status")
async def get_provider_status() -> Dict[str, Any]:
    """Get runtime provider diagnostics for Settings UI."""
    require_storage_ready("settings", "provider_runtime")
    settings = settings_manager.get()
    return build_provider_status_payload(settings)


@app.post("/api/providers/test")
def test_provider(request: ProviderTestRequest) -> Dict[str, Any]:
    """Run a bounded provider search probe without downloading or saving subtitles."""
    require_storage_ready("settings", "library", "ignored", "automation_retry", "provider_runtime")
    provider = str(request.provider or "").strip().lower()
    if not provider:
        raise HTTPException(status_code=400, detail="provider is required")
    if provider in RETIRED_PROVIDERS:
        raise HTTPException(410, "Podnapisi has retired. Switch to Slo-Podnapisi in Settings.")
    if provider not in set(get_available_providers_runtime()):
        raise HTTPException(status_code=400, detail="Unknown or unavailable provider")
    media_item = require_library_media_item(request.path)
    media_path = str(media_item.get("path") or "").strip()
    if not media_path or not os.path.exists(media_path):
        raise HTTPException(status_code=404, detail="Media file not found")
    if not os.path.isfile(media_path):
        raise HTTPException(status_code=400, detail="Target media path is not a file")

    raw_languages = settings_manager.get().languages if request.languages is None else request.languages
    if not isinstance(raw_languages, list) or not raw_languages:
        raise HTTPException(status_code=400, detail="At least one language is required")
    normalized_languages: List[str] = []
    for raw_language in raw_languages:
        resolved, _ = resolve_language_input(str(raw_language or "").strip())
        normalized = canonical_language(resolved or str(raw_language or "").strip())
        if not resolved or not normalized:
            raise HTTPException(status_code=400, detail=f"Invalid language code: {raw_language}")
        if normalized not in normalized_languages:
            normalized_languages.append(normalized)
    if not normalized_languages:
        raise HTTPException(status_code=400, detail="At least one valid language is required")

    batch_id = f"provider-test-{uuid.uuid4().hex[:8]}"
    if not _try_start_manual_download(batch_id):
        raise HTTPException(status_code=409, detail="Another provider test or manual download is already running")
    try:
        settings = settings_manager.get()
        credentials = settings.provider_credentials.get(provider, {}) if isinstance(settings.provider_credentials, dict) else {}
        with provider_runtime_lock:
            runtime_entry = (provider_runtime_state.get("providers") or {}).get(provider) or {}
            cooldown_remaining = int(max(
                0.0,
                float(runtime_entry.get("cooldown_until", 0.0) or 0.0) - time.time(),
            ))
        config = build_download_config(
            [media_path],
            normalized_languages,
            settings,
            max_items=1,
            batch_id=batch_id,
            mode="test",
        )
        config.update({
            "action": "search_only",
            "search_only": True,
            "providers": [provider],
            "provider_credentials": {provider: dict(credentials)} if isinstance(credentials, dict) else {},
            "strict_provider_selection": True,
        })
        result = run_download_script(config)
        if not isinstance(result, dict):
            return {
                "success": False,
                "search_only": True,
                "diagnostics_version": DIAGNOSTICS_VERSION,
                "provider": provider,
                "path": media_path,
                "requested_languages": normalized_languages,
                "outcome": "error",
                "error": "Provider test returned an invalid result",
            }
        if result.get("cancelled"):
            result["success"] = False
            result["outcome"] = "cancelled"
        if not str(result.get("provider") or "").strip():
            result["provider"] = provider
        if cooldown_remaining > 0:
            result.setdefault("cooldown_remaining_seconds", cooldown_remaining)
            if result.get("outcome") in {None, "unsupported"} and not result.get("diagnostics"):
                result["success"] = True
                result["outcome"] = "cooldown"
        result.setdefault("search_only", True)
        result.setdefault("diagnostics_version", DIAGNOSTICS_VERSION)
        result.setdefault("provider", provider)
        result.setdefault("path", media_path)
        result.setdefault("requested_languages", normalized_languages)
        result.setdefault("outcome", "error" if result.get("error") else "no_matches")
        return result
    finally:
        _finish_manual_download()


@app.put("/api/settings")
async def update_settings(updates: SettingsUpdate) -> Dict[str, Any]:
    """Update application settings."""
    require_storage_ready("settings", "automation_retry")
    effective_mode = get_effective_path_mode()
    settings = settings_manager.get()
    update_dict = normalize_settings_update(
        updates,
        settings,
        effective_mode=effective_mode,
    )

    previous_signatures = build_settings_automation_signatures(settings)
    with inventory_mutation_lock:
        updated = settings_manager.update(**update_dict)
    logger.configure_from_settings(updated)
    provider_config_changed = (
        normalize_provider_tokens(settings.providers) != normalize_provider_tokens(updated.providers)
        or normalize_provider_credentials_map(settings.provider_credentials) != normalize_provider_credentials_map(updated.provider_credentials)
        or normalize_provider_strategy(settings.provider_strategy) != normalize_provider_strategy(updated.provider_strategy)
        or settings.language_policies != updated.language_policies
    )
    if provider_config_changed:
        reset_automation_retry_backoff("provider configuration change")
    updated_signatures = build_settings_automation_signatures(updated)
    changed_domains = {
        domain
        for domain in ("scan", "download", "health", "sync")
        if previous_signatures.get(domain) != updated_signatures.get(domain)
    }
    if changed_domains:
        update_scheduler(changed_domains=changed_domains, emit_logs=True)
    log_api.info("Settings updated")
    return build_settings_response(updated)


@app.post("/api/scan")
async def scan_media(request: ScanRequest) -> Dict[str, Any]:
    """Scan for media files."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    settings = settings_manager.get()
    enabled_scan_paths = extract_paths(settings.scan_paths, enabled_only=True)
    paths = request.paths
    
    if not paths:
        paths = enabled_scan_paths
    
    if not paths:
        raise HTTPException(status_code=400, detail="No paths provided")

    effective_mode = get_effective_path_mode()
    media_root = normalize_media_root(settings.media_root)
    paths = validate_paths_for_mode(paths, effective_mode, media_root, "Scan")

    if not _try_start_inventory_mutation("scan"):
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Scan or download operation is already running",
                "code": "worklist_busy",
            },
        )
    route_owns_admission = True
    try:
        if scan_status['running']:
            return JSONResponse(
                status_code=409,
                content={"detail": "Scan already running", "code": "worklist_busy"},
            )

        # Admission precedes all job/progress state changes.  The scan worker
        # receives this reservation and releases it on its normal/error paths.
        scan_status['job_id'] = f"sync-{uuid.uuid4().hex[:8]}"
        clear_scan_cancel_flag()
        write_scan_progress(get_scan_progress_path(), {
            "job_id": scan_status["job_id"],
            "stage": "queued",
            "processed": 0,
            "total": 0,
            "current_path": None,
            "error": None
        })
        result = execute_scan_job(
            paths=paths,
            batch_size=settings.scan_batch_size,
            remove_missing=bool(request.paths),
            prune_paths=None if request.paths else enabled_scan_paths,
            force_refresh_metadata=bool(request.force_refresh_metadata),
            admission_reserved=True,
        )
        route_owns_admission = False
    finally:
        # Normally execute_scan_job has already released the transferred
        # reservation.  This covers setup failures before it can do so.
        if route_owns_admission:
            _finish_inventory_mutation("scan")

    if 'error' in result:
        raise HTTPException(status_code=500, detail=result['error'])

    log_api.info(
        f"/api/scan completed: files={result.get('count', 0)} "
        f"reused={result.get('cached_reused', 0)} relinked={result.get('relinked_count', 0)} "
        f"rescanned={result.get('rescanned', 0)} parse_fallback={result.get('parse_fallback_count', 0)} "
        f"parse_fallback_with_subtitles={result.get('parse_fallback_with_subtitles', 0)}"
    )
    return result


@app.post("/api/scan/start")
async def start_scan(request: ScanRequest, background_tasks: BackgroundTasks) -> Dict[str, Any]:
    """Start an asynchronous media scan job."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    settings = settings_manager.get()
    enabled_scan_paths = extract_paths(settings.scan_paths, enabled_only=True)
    paths = request.paths

    if not paths:
        paths = enabled_scan_paths

    if not paths:
        raise HTTPException(status_code=400, detail="No paths provided")

    effective_mode = get_effective_path_mode()
    media_root = normalize_media_root(settings.media_root)
    paths = validate_paths_for_mode(paths, effective_mode, media_root, "Scan")

    if scan_status['running']:
        raise HTTPException(status_code=409, detail="Scan already running")

    if not _try_start_inventory_mutation("scan"):
        raise HTTPException(status_code=409, detail="Scan or download operation is already running")

    job_id = uuid.uuid4().hex[:8]
    clear_scan_cancel_flag()
    scan_status.update({
        "running": True,
        "job_id": job_id,
        "stage": "queued",
        "processed": 0,
        "total": 0,
        "found_count": 0,
        "error_count": 0,
        "current_path": None,
        "error": None,
        "cached_reused": 0,
        "rescanned": 0,
        "embedded_refined": 0,
        "embedded_probe_attempted": 0,
        "embedded_probe_success": 0,
        "embedded_probe_failed": 0,
        "embedded_probe_fallback": 0,
        "embedded_probe_unavailable": 0,
        "embedded_probe_skipped": 0,
        "scan_video_seconds": 0.0,
        "embedded_probe_seconds": 0.0,
        "embedded_refine_seconds": 0.0,
        "parse_fallback_count": 0,
        "parse_fallback_with_subtitles": 0,
        "parse_fallback_samples": [],
        "scan_error_samples": [],
        "last_summary": None
    })
    write_scan_progress(get_scan_progress_path(), {
        "job_id": job_id,
        "stage": "queued",
        "processed": 0,
        "total": 0,
        "current_path": None,
        "error": None
    })

    background_tasks.add_task(
        execute_scan_job,
        paths,
        settings.scan_batch_size,
        bool(request.paths),
        None if request.paths else enabled_scan_paths,
        bool(request.force_refresh_metadata),
        "manual",
        True,
    )

    log_api.info(f"/api/scan/start queued job_id={job_id} paths={len(paths)}")
    return {"job_id": job_id, "running": True}


@app.post("/api/scan/stop")
async def stop_scan() -> Dict[str, Any]:
    """Request cancellation of the active scan job."""
    if not scan_status['running']:
        return {"running": False, "message": "No scan running"}

    try:
        get_scan_cancel_path().write_text("cancel", encoding="utf-8")
        scan_status["stage"] = "cancelling"
        log_api.info("Scan stop requested")
    except Exception:
        pass

    return {"running": True, "message": "Stop requested"}


@app.get("/api/scan/sources")
def get_scan_sources():
    """Return recorded scan outcomes without touching media mounts."""
    return {"sources": scan_health.sources(settings_manager.settings_file, settings_manager.get().scan_paths)}


@app.get("/api/scan/status")
async def get_scan_status() -> Dict[str, Any]:
    """Get current scan job status and progress."""
    status = dict(scan_status)
    if status["running"] and status["stage"] != "cancelling":
        progress = read_scan_progress(get_scan_progress_path())
        if progress.get("job_id") == status["job_id"]:
            status.update(progress)
    return status


class CandidateSearch(BaseModel):
    path: str


class CandidateChoice(CandidateSearch):
    token: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["preview", "download"]


# Only accessed while manual admission is held. Never accept provider IDs or URLs from a client.
_candidate_choices: Dict[str, Dict[str, Any]] = {}


def _candidate_version(path):
    if not os.path.isfile(path) or Path(path).is_symlink():
        raise HTTPException(409, "Media unavailable. Search again.")
    return (video_fingerprint(path), settings_manager.revision(),
            build_search_metadata_config([path]).get(path, {}).get("revision"))


@app.post("/api/subtitles/candidates")
def search_candidates(request: CandidateSearch):
    require_storage_ready("settings", "library", "ignored", "automation_retry", "provider_runtime")
    batch_id = "search-" + uuid.uuid4().hex[:8]
    if not _try_start_manual_download(batch_id):
        raise HTTPException(409, "Another scan or download is running.")
    try:
        path = require_library_media_item(request.path)["path"]
        version = _candidate_version(path)
        settings = settings_manager.get()
        grouped, _, _ = group_download_targets([path], settings.languages, include_external_existing=False, rules=settings.subtitle_coverage)
        if not grouped:
            raise HTTPException(409, "All requested languages are embedded.")
        if not set(settings.providers).difference(RETIRED_PROVIDERS):
            raise HTTPException(409, "Enable an available provider in Settings first.")
        config = build_download_config([path], next(iter(grouped)), settings, batch_id=batch_id, mode="test")
        config.update(action="search_only", include_candidates=True, strict_provider_selection=True)
        result = run_download_script(config)
        if version != _candidate_version(path):
            raise HTTPException(409, "Media or settings changed. Search again.")
        if result.get("cancelled") or not result.get("success"):
            raise HTTPException(502, "Provider search failed or stopped. Check provider diagnostics.")
        now = time.monotonic()
        for token, item in list(_candidate_choices.items()):
            if item["expires"] <= now:
                del _candidate_choices[token]
        rows = []
        for record in result.get("candidates") or []:
            row = dict(record)
            identifier = row.pop("identifier")
            if row["provider"] not in settings.providers or row["language"] not in config["languages"]:
                continue
            token = uuid.uuid4().hex
            _candidate_choices[token] = {
                "path": path, "version": version, "expires": now + 600,
                "language": row["language"], "provider": row["provider"], "identifier": identifier,
            }
            rows.append({**row, "token": token})
        while len(_candidate_choices) > 1000:
            del _candidate_choices[next(iter(_candidate_choices))]
        return {"candidates": rows, "outcome": result["outcome"], "evidence": result.get("video_evidence"),
                "counts": result.get("candidates_by_language"), "eligible": result.get("eligible_by_language")}
    finally:
        _finish_manual_download()


@app.post("/api/subtitles/candidates/choose")
def choose_candidate(request: CandidateChoice):
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry", "provider_runtime")
    batch_id = "choice-" + uuid.uuid4().hex[:8]
    if not _try_start_manual_download(batch_id):
        raise HTTPException(409, "Another scan or download is running.")
    try:
        media = require_library_media_item(request.path)
        path = media["path"]
        choice = _candidate_choices.get(request.token)
        if (not choice or choice["expires"] <= time.monotonic() or choice["path"] != path
                or choice["version"] != _candidate_version(path)):
            raise HTTPException(409, "Selection expired or changed. Search again.")
        provider, language = choice["provider"], choice["language"]
        settings = settings_manager.get()
        grouped, _, _ = group_download_targets([path], [language], include_external_existing=False, rules=settings.subtitle_coverage)
        if not grouped or provider not in settings.providers:
            raise HTTPException(409, "Provider or language unavailable. Search again.")
        settings = settings.model_copy(update={"providers": [provider]})
        selected = [provider, choice["identifier"]]
        if request.action == "download":
            return _execute_manual_download_groups(
                grouped=grouped, settings=settings, normalized_requested=[language], batch_id=batch_id,
                selected_candidate=selected, expected_video_version=choice["version"][0],
            )
        config = build_download_config([path], [language], settings, batch_id=batch_id, mode="test")
        config.update(preview_only=True, selected_candidate=selected, expected_video_version=choice["version"][0])
        result = run_download_script(config)
        preview = next((row.get("preview") for row in result.get("results", []) if row.get("preview")), None)
        if not preview:
            raise HTTPException(409, "Candidate unavailable, identical or rejected by content checks. Search again.")
        current = None
        target = next((row.get("target_path") for row in result["results"] if row.get("preview")), None)
        if target and find_external_subtitle_for_media(media, target) and not Path(target).is_symlink():
            try:
                validate_subtitle_for_video(path, target)
                current = "\n".join(_subtitle_operations_for_current_library().snippet(target)["lines"])
            except HTTPException:
                # A missing or unsuitable comparison track does not invalidate the sample.
                pass
        return {"candidate": preview, "current": current}
    finally:
        _finish_manual_download()


@app.post("/api/download")
def download_subtitles(request: DownloadRequest) -> Dict[str, Any]:
    """Download subtitles for specified files."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry", "provider_runtime")
    cleanup_expired_manual_conflict_sessions()
    settings = settings_manager.get()
    enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
    overwrite_existing = bool(request.overwrite_existing)
    overwrite_paths = normalize_path_list(request.overwrite_paths)
    batch_id = uuid.uuid4().hex[:8]
    batch_started = time.monotonic()
    conflict_session_id = uuid.uuid4().hex[:16]
    conflict_stage_dir: Optional[Path] = None
    allowed_paths = [path for path in request.paths if not ignored_manager.is_ignored(path)]

    if not allowed_paths:
        return {
            "success": True,
            "message": "All selected files are ignored",
            "processed": 0,
            "successful": 0,
            "partial": 0,
            "failed": 0,
            "results": [],
            "skipped_embedded": 0,
            "skipped_paths": [],
            "requested_languages": normalize_requested_languages(request.languages or settings.languages),
            "batch_id": batch_id,
            "elapsed_seconds": round(time.monotonic() - batch_started, 3),
            "provider_summary": {},
            "provider_timing_summary": {},
            "timed_out_count": 0,
            "provider_skipped_cooldown_count": 0,
            "strategy_used": normalize_provider_strategy(getattr(settings, "provider_strategy", "balanced")),
            "group_summaries": [],
            "conflict_count": 0,
            "conflicted_target_paths": [],
            "requires_overwrite_confirmation": False,
            "conflicts": [],
            "conflict_resolution": None,
            "timestamp": datetime.now().isoformat(),
        }

    if request.max_items:
        allowed_paths = allowed_paths[:request.max_items]

    requested_languages = request.languages or settings.languages
    grouped, skipped_paths, normalized_requested = group_download_targets(
        allowed_paths,
        requested_languages,
        include_external_existing=request.missing_only,
        rules=settings.subtitle_coverage,
    )

    if not grouped:
        return {
            "success": True,
            "message": "All selected items already have the requested subtitles.",
            "processed": 0,
            "successful": 0,
            "partial": 0,
            "failed": 0,
            "results": [],
            "skipped_embedded": len(skipped_paths),
            "skipped_paths": skipped_paths,
            "requested_languages": normalized_requested,
            "batch_id": batch_id,
            "elapsed_seconds": round(time.monotonic() - batch_started, 3),
            "provider_summary": {},
            "provider_timing_summary": {},
            "timed_out_count": 0,
            "provider_skipped_cooldown_count": 0,
            "strategy_used": normalize_provider_strategy(getattr(settings, "provider_strategy", "balanced")),
            "group_summaries": [],
            "conflict_count": 0,
            "conflicted_target_paths": [],
            "requires_overwrite_confirmation": False,
            "conflicts": [],
            "conflict_resolution": None,
            "timestamp": datetime.now().isoformat(),
        }

    if not _try_start_manual_download(batch_id):
        raise HTTPException(status_code=409, detail="Manual subtitle download already running")

    try:
        merged_result = _execute_manual_download_groups(
            grouped=grouped,
            settings=settings,
            normalized_requested=normalized_requested,
            batch_id=batch_id,
            overwrite_existing=overwrite_existing,
            overwrite_paths=overwrite_paths,
            conflict_session_id=conflict_session_id,
        )
        log_api.info(
            f"/api/download completed: batch_id={batch_id} processed={merged_result.get('processed', 0)} "
            f"successful={merged_result.get('successful', 0)} partial={merged_result.get('partial', 0)} "
            f"failed={merged_result.get('failed', 0)} "
            f"skipped_embedded={merged_result.get('skipped_embedded', 0)} "
            f"cancelled={str(bool(merged_result.get('cancelled'))).lower()} "
            f"elapsed_seconds={merged_result.get('elapsed_seconds', 0.0):.3f}"
        )

        return merged_result
    finally:
        _finish_manual_download()


@app.post("/api/download/stop")
async def stop_manual_download() -> Dict[str, Any]:
    """Request cancellation of the active manual download."""
    if not _is_manual_download_running():
        return {"running": False, "message": "No manual download running"}
    requested = _request_manual_download_stop()
    if not requested:
        return {"running": False, "message": "No manual download running"}
    log_api.info("Manual download stop requested")
    return {"running": True, "message": "Manual download stop requested"}


def _checked_conflict_files(manifest, conflict):
    video = conflict["video_path"]
    target = conflict["target_path"]
    staged = conflict.get("staged_file")
    media = require_library_media_item(video)
    if marked := conflict.get("marked_fingerprint"):
        entry = find_subtitle_for_media(media, target)
        if (not entry or not entry.get("bad_sync")
                or subtitle_file_fingerprint(target, conflict["language"]) != marked):
            raise HTTPException(409, "Bad Sync target changed. Search again.")
    if not os.path.isfile(video) or conflict.get("video_version") != video_fingerprint(video):
        raise HTTPException(409, "Video changed or disappeared. Search again.")
    validate_subtitle_for_video(video, target)
    expected = Path(manifest["_session_dir"]) / (conflict["conflict_id"] + ".sub")
    if not staged or Path(staged) != expected or not re.fullmatch(r"[a-f0-9]{16}", conflict["conflict_id"]):
        raise HTTPException(409, "Candidate unavailable. Start a fresh download.")
    for path, key in ((target, "current_version"), (staged, "candidate_version")):
        if Path(path).is_symlink() or not Path(path).is_file() or _conflict_file_version(path) != conflict.get(key):
            raise HTTPException(409, "Subtitle changed or disappeared. Start a fresh download.")
    return target, staged


@app.post("/api/download/conflicts/preview")
def preview_download_conflict(request: ConflictPreviewRequest):
    require_storage_ready("library", "ignored")
    manifest = load_manual_conflict_session(request.session_id)
    if not manifest:
        raise HTTPException(404, "Conflict session not found or expired")
    conflict = next((c for c in manifest["conflicts"] if c["conflict_id"] == request.conflict_id), None)
    if not conflict:
        raise HTTPException(404, "Conflict not found")
    current, candidate = _checked_conflict_files(manifest, conflict)
    operations = _subtitle_operations_for_current_library()
    return {"current": operations.snippet(current), "candidate": operations.snippet(candidate)}


async def _resolve_download_conflicts_impl(request: ResolveDownloadConflictsRequest) -> Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    cleanup_expired_manual_conflict_sessions()
    session_id = str(request.session_id or "").strip()
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id is required")

    manifest = load_manual_conflict_session(session_id)
    if not manifest:
        raise HTTPException(status_code=404, detail="Conflict session not found or expired")

    accepted_set = {
        str(conflict_id or "").strip()
        for conflict_id in (request.accepted_conflict_ids or [])
        if str(conflict_id or "").strip()
    }
    conflicts = manifest.get("conflicts") if isinstance(manifest.get("conflicts"), list) else []
    approved_targets = set()
    # Validate every selected candidate before copying the first staged file.
    # A correction or reset after the originating download makes the whole
    # acceptance stale while preserving the staged session for a fresh run.
    for conflict in conflicts:
        if not isinstance(conflict, dict) or str(conflict.get("conflict_id") or "").strip() not in accepted_set:
            continue
        video_path = str(conflict.get("video_path") or "").strip()
        target, _ = _checked_conflict_files(manifest, conflict)
        target_key = normalize_fs_path(os.path.realpath(target))
        if target_key in approved_targets:
            raise HTTPException(409, "Choose only one replacement for each subtitle path")
        approved_targets.add(target_key)
        expected_generation = int(conflict.get("search_metadata_revision", 0) or 0)
        current_override = get_search_override_for_path_readonly(video_path)
        current_generation = int((current_override or {}).get("revision", 0) or 0)
        if expected_generation != current_generation:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "Search metadata changed; start a fresh download before accepting staged subtitles.",
                    "code": "search_metadata_stale",
                },
            )
    total_conflicts = len(conflicts)
    accepted_count = 0
    rejected_count = 0
    failed_count = 0
    resolved_video_paths: List[str] = []
    resolved_target_paths: List[str] = []
    details_by_video: Dict[str, List[Dict[str, Any]]] = {}

    for conflict in conflicts:
        if not isinstance(conflict, dict):
            continue
        conflict_id = str(conflict.get("conflict_id") or "").strip()
        target_path = str(conflict.get("target_path") or "").strip()
        video_path = str(conflict.get("video_path") or "").strip()
        staged_file = str(conflict.get("staged_file") or "").strip()
        if not conflict_id or conflict_id not in accepted_set:
            rejected_count += 1
            continue

        if not target_path or not staged_file or not os.path.isfile(staged_file):
            failed_count += 1
            continue
        detail = {
            "path": target_path,
            "language": canonical_language(conflict.get("language")) or str(conflict.get("language") or "").strip().lower() or None,
            "provider": str(conflict.get("provider") or "").strip().lower() or None,
            "score_raw": normalize_conflict_score_value(conflict.get("candidate_score_raw")),
            "score_percent": normalize_conflict_score_value(conflict.get("candidate_score_percent")),
            "matches": [
                str(item).strip()
                for item in (conflict.get("matches") or [])
                if str(item).strip()
            ],
            "subtitle_id": str(conflict.get("subtitle_id") or "").strip() or None,
            "hearing_impaired": bool(conflict.get("hearing_impaired")) if conflict.get("hearing_impaired") is not None else None,
        }
        try:
            subtitle_recovery.publish_subtitle(
                staged_file, target_path, video_path=video_path, detail=detail, mode="manual", replace=True,
                backup=_subtitle_backup_metadata(video_path, target_path),
                recheck=lambda: _checked_conflict_files(manifest, conflict),
            )
        except Exception:
            failed_count += 1
            continue

        accepted_count += 1
        if video_path:
            resolved_video_paths.append(video_path)
        resolved_target_paths.append(target_path)
        details_by_video.setdefault(video_path, []).append(detail)

    resolve_batch_id = str(manifest.get("batch_id") or f"resolve-{session_id[:8]}").strip()
    resolved_items = [
        build_manual_conflict_resolve_result_item(video_path=path, details=details)
        for path, details in details_by_video.items() if path and details
    ]
    update_retry_state_from_group_results(
        mode="manual", batch_id=resolve_batch_id, requested_languages=[],
        group_results=[{"results": resolved_items}], apply_backoff=False,
    )

    unique_rescan_paths = list(dict.fromkeys(path for path in resolved_video_paths if path))
    settings = settings_manager.get()
    enabled_excluded_paths = extract_paths(settings.excluded_scan_paths, enabled_only=True)
    if unique_rescan_paths:
        rescan_result = run_scan_script(
            unique_rescan_paths,
            batch_size=settings.scan_batch_size,
            ignored_paths=ignored_manager.get_all_paths(),
            excluded_paths=enabled_excluded_paths,
            embedded_subtitle_detection_enabled=settings.embedded_subtitle_detection_enabled,
            embedded_subtitle_parser_mode=settings.embedded_subtitle_parser_mode,
            detect_subdir_external_subtitles=settings.detect_subdir_external_subtitles,
            copy_subdir_subtitles_next_to_media=settings.copy_subdir_subtitles_next_to_media,
            desired_languages=settings.languages,
            coverage_rules=settings.subtitle_coverage,
            scan_metadata_cache_enabled=settings.scan_metadata_cache_enabled,
            scan_cache_ttl_days=settings.scan_cache_ttl_days,
            force_refresh_metadata=True,
            max_timeout_seconds=settings.scan_timeout_deep_seconds,
            stall_timeout_seconds=settings.scan_stall_timeout_seconds,
        )
        if rescan_result.get("success"):
            update_library_batch_preserving_bad_sync(rescan_result.get("files", []))

    delete_manual_conflict_session(session_id)
    return {
        "success": failed_count == 0,
        "session_id": session_id,
        "total_conflicts": total_conflicts,
        "accepted_count": accepted_count,
        "rejected_count": rejected_count,
        "failed_count": failed_count,
        "resolved_video_paths": list(dict.fromkeys(resolved_video_paths)),
        "resolved_target_paths": list(dict.fromkeys(resolved_target_paths)),
    }


@app.post("/api/download/conflicts/resolve")
async def resolve_download_conflicts(request: ResolveDownloadConflictsRequest) -> Dict[str, Any]:
    """Resolve staged conflicts under the shared metadata mutation admission."""
    if not _try_start_inventory_mutation("conflict"):
        # Keep the staged session intact so the caller can retry the same
        # explicit decision after the competing reservation clears.
        return JSONResponse(
            status_code=409,
            content={
                "detail": "A scan or download operation is active; retry after it finishes.",
                "code": "worklist_busy",
            },
        )
    try:
        return await _resolve_download_conflicts_impl(request)
    finally:
        _finish_inventory_mutation("conflict")


@app.post("/api/subtitles/timing/analyze")
def analyze_timing(request: SubtitleSyncIntentRequest):
    require_storage_ready("settings", "library", "ignored")
    with _runtime_mutation_reservation("sync") as acquired:
        if not acquired:
            raise HTTPException(409, "Another operation is running.")
        row, raw = _timing_source(request)
        sync_store.stop.clear()
        sync_store.status = {"running": True, "mode": "manual", "total": 1, "done": 0}
        try:
            proposal = sync_store.analyze(row, raw, resolve_ffprobe_status().get("path"),
                                          getattr(settings_manager.get(), "sync_timeout_seconds", 120))
            sync_store.status["done"] = 1
            return proposal
        except TimeoutError as exc:
            raise HTTPException(504, "Timing analysis timed out.") from exc
        except OSError as exc:
            raise HTTPException(409, "Analysis stopped or media unavailable.") from exc
        except ValueError as exc:
            raise HTTPException(422, f"No safe timing proposal. {exc}") from exc
        finally:
            sync_store.status["running"] = False


class TimingApply(SubtitleSyncIntentRequest):
    use_analysis: bool = False
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    offset_ms: StrictInt = Field(ge=-300000, le=300000)


def _timing_source(request):
    media = require_library_media_item(request.video_path)
    video = media["path"]
    entry = find_external_subtitle_for_media(media, request.subtitle_path)
    if not entry or entry.get("source", "local") != "local":
        raise HTTPException(409, "Timing edits require a local subtitle beside the video.")
    validate_subtitle_for_video(video, entry["path"])
    try:
        row, raw = subtitle_timing.snapshot(video, entry)
        if subtitle_edits.source_bytes(row, settled=False) != raw:
            raise ValueError("Changed file")
        return row, raw
    except (OSError, ValueError):
        raise HTTPException(409, "Subtitle unavailable or changed. Reopen the player.")


@app.post("/api/subtitles/timing")
def prepare_timing(request: SubtitleSyncIntentRequest):
    require_storage_ready("library", "ignored")
    row, raw = _timing_source(request)
    try:
        subtitle_timing.transform(raw, row, 0)
    except ValueError as exc:
        raise HTTPException(422, f"Timing unavailable. {exc}") from exc
    return {"version": row["version"]}


@app.post("/api/subtitles/timing/apply")
def apply_timing(request: TimingApply):
    require_storage_ready("library", "ignored", "automation_retry")
    with _runtime_mutation_reservation("file_mutation") as acquired:
        if not acquired:
            raise HTTPException(409, "Another operation is running.")
        row, raw = _timing_source(request)
        if row["version"] != request.version:
            raise HTTPException(409, "Video or subtitle changed. Reopen the player.")
        try:
            if request.use_analysis:
                proposal = sync_store.cached(row)
                if not proposal or proposal.get("offset_ms") != request.offset_ms:
                    raise HTTPException(409, "Analyze this subtitle again before applying.")
                output = subtitle_sync.verified_output(row, raw, proposal)
            else:
                output = subtitle_timing.transform(raw, row, request.offset_ms)
            backup = _subtitle_backup_metadata(row["video"], row["path"])
            subtitle_edits.publish(row, output, backup, "sync")
        except ValueError as exc:
            raise HTTPException(422, f"Cannot apply timing. {exc}") from exc
        except OSError as exc:
            raise HTTPException(409, "Could not back up or publish the timing change.") from exc
    if subtitle_recovery_failed:
        raise HTTPException(503, "Timing saved. Metadata recovery pending.")
    return {"success": True}


@app.get("/api/subtitles/backups")
def get_subtitle_backups():
    with inventory_mutation_lock:
        if not runtime_admission_state.get("owner"):
            subtitle_backups.prune()
    return {
        "backups": subtitle_backups.listing(),
        "max_count": subtitle_backups.MAX_COUNT,
        "max_age_days": subtitle_backups.MAX_AGE_DAYS,
        "replace_existing": subtitle_backups.REPLACE_EXISTING,
    }


@app.post("/api/subtitles/backups/restore")
def restore_subtitle_backup(request: RestoreBackupRequest):
    require_storage_ready("library", "ignored", "automation_retry")
    with _runtime_mutation_reservation("file_mutation") as acquired:
        if not acquired:
            raise HTTPException(409, "A scan or download is active or recovery is pending.")
        subtitle_backups.prune()
        return _restore_backup(request.id, replace_existing=subtitle_backups.REPLACE_EXISTING)


def _restore_backup(token, *, replace_existing):
    try:
        with subtitle_backups.stage(token) as (row, staged):
            video = row["video_path"]
            target = Path(row["original_path"])
            require_library_media_item(video)
            validate_subtitle_extension(str(target))
            if not Path(video).is_file() or not target.parent.is_dir():
                raise HTTPException(409, "The original media location is unavailable")
            if target.is_symlink() or not target.resolve().is_relative_to(Path(video).resolve().parent):
                raise HTTPException(409, "The original subtitle location has changed")
            if (row.get("entry") or {}).get("source") != "subdir":
                validate_subtitle_for_video(video, str(target))
            with inventory_mutation_lock:
                backup = _subtitle_backup_metadata(video, str(target))
                if not backup["entry"] and (row.get("entry") or {}).get("source") == "subdir":
                    # An external replacement may predate the next library scan.
                    backup["entry"] = {"path": str(target), "source": "subdir"}
                operation = subtitle_recovery.restore_subtitle(
                    row, staged, replace_existing=replace_existing, backup=backup,
                )
                _restore_subtitle_metadata(video, str(target), row["entry"], row["provenance"], operation)
                _refresh_health_target(video, str(target), "restore")
                subtitle_recovery.acknowledge(operation)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Backup or original location not found") from exc
    except FileExistsError as exc:
        raise HTTPException(409, "A subtitle already exists at the original path") from exc
    except (ValueError, KeyError, TypeError, BadZipFile, OSError) as exc:
        log_storage.error(f"Subtitle restore failed for {token}: {exc}")
        raise HTTPException(409, "Unable to restore the subtitle. Check the backup and media location.") from exc
    log_storage.activity(f"Restored subtitle {target.name} for {humanize_media_label(video)}.")
    return {"success": True, "original_path": str(target)}


@app.delete("/api/subtitles")
@_admit_file_mutation
async def delete_subtitle(request: DeleteSubtitleRequest):
    """Delete a specific subtitle file."""
    require_storage_ready("library", "automation_retry")
    video_path = request.video_path
    subtitle_path = request.subtitle_path
    language = request.language

    if not find_external_subtitle_for_media(require_library_media_item(video_path), subtitle_path):
        raise HTTPException(404, "Subtitle not found for media item")
    validate_subtitle_extension(subtitle_path)
    if not os.path.exists(subtitle_path):
        log_storage.error(f"Subtitle file not found for deletion: {subtitle_path}")
        raise HTTPException(status_code=404, detail="Subtitle file not found")

    try:
        with inventory_mutation_lock:
            operation = _subtitle_operations_for_current_library().delete_subtitle(
                video_path, subtitle_path
            )
        library_updated = bool(operation.get("library_updated"))
        log_storage.info(f"Deleted subtitle file for {video_path} language {language}: {subtitle_path}")
        log_storage.activity(
            f"Subtitle file removed for {humanize_media_label(video_path)} ({str(language).strip().upper() or 'UNK'})."
        )
        if not library_updated:
            log_storage.warning(f"Subtitle deleted but library entry was not updated in-place: {subtitle_path}")

        return {"success": True, "message": f"Deleted {language} subtitle", "library_updated": library_updated}

    except StorageUnavailableError:
        raise
    except Exception as e:
        log_storage.error(f"Error deleting subtitle: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/subtitles/copy-subdir")
@_admit_file_mutation
async def copy_subdir_subtitle(request: CopySubdirSubtitleRequest) -> Dict[str, Any]:
    """Copy a detected subdirectory subtitle next to the media item."""
    require_storage_ready("settings", "library", "automation_retry")
    video_path = request.video_path
    subtitle_path = request.subtitle_path

    if not os.path.exists(video_path):
        raise HTTPException(status_code=404, detail="Video file not found")
    if not os.path.isfile(video_path):
        raise HTTPException(status_code=400, detail="Video path is not a file")
    if not os.path.exists(subtitle_path):
        raise HTTPException(status_code=404, detail="Subdirectory subtitle file not found")
    if not os.path.isfile(subtitle_path):
        raise HTTPException(status_code=400, detail="Subtitle path is not a file")
    validate_subtitle_extension(subtitle_path)

    settings = settings_manager.get()
    if not bool(settings.detect_subdir_external_subtitles):
        raise HTTPException(status_code=400, detail="Subdirectory subtitle detection is disabled")

    subdir_entry = find_subdir_subtitle_entry(video_path, subtitle_path)
    if not subdir_entry:
        raise HTTPException(status_code=400, detail="Subtitle is not a detected subdirectory subtitle for this media item")

    language_hint = (
        subdir_entry.get("normalized_lang")
        or subdir_entry.get("language")
        or request.language
    )
    normalized_lang = normalize_language_code_for_template(language_hint)
    if not normalized_lang:
        raise HTTPException(status_code=400, detail="Unable to resolve subtitle language")

    target_path = "<unresolved>"
    try:
        with inventory_mutation_lock:
            operation = _subtitle_operations_for_current_library().copy_subdir_subtitle(
                video_path=video_path,
                source_path=subtitle_path,
                source_entry=subdir_entry,
                normalized_lang=normalized_lang,
            )
        target_path = str(operation.get("target_path") or "")
        library_updated = bool(operation.get("library_updated"))
    except HTTPException:
        raise
    except StorageUnavailableError:
        raise
    except Exception as exc:
        log_storage.error(f"Error copying subdirectory subtitle {subtitle_path} -> {target_path}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))

    log_storage.info(f"Copied subdirectory subtitle {subtitle_path} -> {target_path}")
    log_storage.activity(f"Subdirectory subtitle copied: {target_path}.")
    if not library_updated:
        log_storage.warning(f"Subdirectory subtitle copied but library entry was not updated in-place: {target_path}")

    return {
        "success": True,
        "source_path": subtitle_path,
        "target_path": target_path,
        "language": normalized_lang,
        "library_updated": library_updated,
    }


@app.post("/api/subtitles/rename-language")
@_admit_file_mutation
async def rename_subtitle_language(request: RenameLanguageSubtitleRequest) -> Dict[str, Any]:
    """Rename a subtitle file with a manually selected language."""
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    video_path = request.video_path
    subtitle_path = request.subtitle_path

    if not os.path.exists(video_path):
        raise HTTPException(status_code=404, detail="Video file not found")
    if not os.path.exists(subtitle_path):
        raise HTTPException(status_code=404, detail="Subtitle file not found")
    if not os.path.isfile(subtitle_path):
        raise HTTPException(status_code=400, detail="Target subtitle path is not a file")

    validate_subtitle_for_video(video_path, subtitle_path)

    if is_unresolved_language(request.language_input):
        raise HTTPException(status_code=400, detail="Language input is unresolved")

    resolved_lang, resolved_name = resolve_language_input(request.language_input)
    normalized_lang = normalize_language_code_for_template(resolved_lang)
    if not normalized_lang:
        raise HTTPException(status_code=400, detail="Unable to resolve language input")

    old_path = subtitle_path
    normalized_name = sanitize_language_label(resolved_name)
    try:
        with inventory_mutation_lock:
            operation = _subtitle_operations_for_current_library().rename_subtitle(
                video_path=video_path,
                subtitle_path=old_path,
                normalized_lang=normalized_lang,
                normalized_language_name=normalized_name,
                normalized_flags=None,
            )
    except HTTPException:
        raise
    except StorageUnavailableError:
        raise
    except Exception as exc:
        log_storage.error(f"Error renaming subtitle {old_path}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
    new_path = str(operation.get("new_path") or "")
    conflict_resolved = bool(operation.get("conflict_resolved"))
    library_updated = bool(operation.get("library_updated"))
    if operation.get("changed"):
        log_storage.info(f"Renamed subtitle {old_path} -> {new_path} (conflict_resolved={conflict_resolved})")
        log_storage.activity(
            f"Subtitle file renamed/normalized for {humanize_media_label(video_path)} "
            f"({str(normalized_lang).strip().upper() or 'UNK'})."
        )
    else:
        log_storage.info(f"Subtitle already matches manual language naming: {old_path}")
    if not library_updated:
        log_storage.info(
            "Subtitle rename fallback: triggering rescan because in-place library update was not possible "
            f"for {humanize_media_label(video_path)} ({old_path} -> {new_path})."
        )

    return {
        "success": True,
        "old_path": old_path,
        "new_path": new_path,
        "resolved_lang": normalized_lang,
        "resolved_name": resolved_name or normalized_lang.upper(),
        "conflict_resolved": conflict_resolved,
    }


@app.post("/api/subtitles/rename-normalized")
@_admit_file_mutation
async def rename_subtitle_normalized(request: RenameNormalizedSubtitleRequest) -> Dict[str, Any]:
    """Rename a subtitle file using normalized language template."""
    require_storage_ready("settings", "library", "ignored", "automation_retry")
    video_path = request.video_path
    subtitle_path = request.subtitle_path

    if not os.path.exists(video_path):
        raise HTTPException(status_code=404, detail="Video file not found")
    if not os.path.exists(subtitle_path):
        raise HTTPException(status_code=404, detail="Subtitle file not found")
    if not os.path.isfile(subtitle_path):
        raise HTTPException(status_code=400, detail="Target subtitle path is not a file")

    validate_subtitle_for_video(video_path, subtitle_path)

    normalized_lang = normalize_language_code_for_template(request.normalized_lang)
    if not normalized_lang:
        raise HTTPException(status_code=400, detail="Invalid normalized language")

    old_path = subtitle_path
    normalized_name = sanitize_language_label(request.normalized_language_name)
    normalized_flags = sanitize_rename_flags(request.normalized_flags)
    try:
        with inventory_mutation_lock:
            operation = _subtitle_operations_for_current_library().rename_subtitle(
                video_path=video_path,
                subtitle_path=old_path,
                normalized_lang=normalized_lang,
                normalized_language_name=normalized_name,
                normalized_flags=normalized_flags,
            )
    except HTTPException:
        raise
    except StorageUnavailableError:
        raise
    except Exception as exc:
        log_storage.error(f"Error renaming subtitle {old_path}: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))
    new_path = str(operation.get("new_path") or "")
    conflict_resolved = bool(operation.get("conflict_resolved"))
    library_updated = bool(operation.get("library_updated"))
    if operation.get("changed"):
        log_storage.info(f"Renamed subtitle {old_path} -> {new_path} (conflict_resolved={conflict_resolved})")
        log_storage.activity(
            f"Subtitle file renamed/normalized for {humanize_media_label(video_path)} "
            f"({str(normalized_lang).strip().upper() or 'UNK'})."
        )
    else:
        log_storage.info(f"Subtitle already matches normalized naming: {old_path}")
    if not library_updated:
        log_storage.info(
            "Subtitle normalize fallback: triggering rescan because in-place library update was not possible "
            f"for {humanize_media_label(video_path)} ({old_path} -> {new_path})."
        )

    return {
        "success": True,
        "old_path": old_path,
        "new_path": new_path,
        "conflict_resolved": conflict_resolved,
    }


def read_dashboard_summary_cache() -> Dict[str, Any]:
    snapshot = dashboard_summary_cache.read(time.time())
    if snapshot is None:
        raise HTTPException(status_code=503, detail="Dashboard summary is not available yet; retry shortly.")
    return snapshot


@app.get("/api/dashboard/summary")
def get_dashboard_summary() -> Dict[str, Any]:
    """Return the last complete library, queue, and worklist summary."""
    return read_dashboard_summary_cache()


def build_automation_status_payload() -> Dict[str, Any]:
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    settings = settings_manager.get()
    summary_snapshot = read_dashboard_summary_cache()
    download_queue_summary = summary_snapshot["queue"]
    return {
        "library_scan": {key: scan_status[key] for key in ("running", "last_run")},
        "scan": {
            "enabled": bool(settings.automation_scan_enabled),
            "running": bool(automation_scan_status.get("running")),
            "last_run": automation_scan_status.get("last_run"),
            "last_result": automation_scan_status.get("last_result"),
            "next_runs": extract_next_run_times("automation_scan_"),
        },
        "download": {
            "enabled": bool(settings.automation_download_enabled),
            "running": bool(automation_download_status.get("running")),
            "last_run": automation_download_status.get("last_run"),
            "last_result": automation_download_status.get("last_result"),
            "next_runs": extract_next_run_times("automation_download_"),
            "queue_summary": download_queue_summary,
            "queue_summary_generated_at": summary_snapshot["generated_at"],
            "queue_summary_stale": summary_snapshot["stale"],
        },
    }


@app.post("/api/automation/scan/trigger")
async def trigger_automation_scan(background_tasks: BackgroundTasks):
    """Manually trigger automation scan worker."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    background_tasks.add_task(run_automation_scan)
    log_api.info("Manual automation scan trigger requested")
    return {"message": "Automation scan triggered"}


@app.get("/api/automation/download/preview")
def preview_automation_download() -> Dict[str, Any]:
    """Estimate the next batch without applying retry lifecycle or advancing the cursor."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    settings = settings_manager.get()
    media = library_manager.get_all()
    records, requested = _collect_download_queue_records(settings, media_items=media)
    limit = settings.automation_download_max_items_per_run
    eligible, selected, _ = _plan_download_batch(records, copy.deepcopy(automation_state_durable_snapshot), limit)
    skipped = {"outside_queue": len(media) - len(records), "run_limit": len(eligible) - len(selected),
               "blocked_age": 0, "blocked_backoff": 0, "retired": 0}
    for row in records:
        bucket = row["eligibility_bucket"]
        if bucket != "eligible":
            skipped[bucket] += 1
    items = []
    for path in selected:
        row = eligible[path]
        languages = row["eligible_languages"]
        items.append({
            "path": path,
            "languages": languages,
            "upgrade_languages": [lang for lang in languages if lang in row["upgrade_languages"]],
        })
    return {"limit": limit, "requested_languages": requested, "eligible_count": len(eligible),
            "skipped": skipped, "items": items}


@app.post("/api/automation/download/trigger")
async def trigger_automation_download(background_tasks: BackgroundTasks):
    """Manually trigger automation download worker."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry", "provider_runtime")
    background_tasks.add_task(run_automation_download)
    log_api.info("Manual automation download trigger requested")
    return {"message": "Automation download triggered"}


@app.post("/api/automation/stop")
async def stop_automation() -> Dict[str, Any]:
    """Request cancellation of currently active automation worker."""
    scan_running = bool(automation_scan_status.get("running") or _is_runtime_running("scan"))
    download_running = bool(automation_download_status.get("running") or _is_runtime_running("download"))

    if not scan_running and not download_running:
        return {"running": False, "message": "No automation worker running"}

    _request_automation_stop()
    if scan_running:
        try:
            get_scan_cancel_path().write_text("cancel", encoding="utf-8")
            scan_status["stage"] = "cancelling"
        except Exception:
            pass

    log_api.info(
        f"Automation stop requested: scan_running={str(scan_running).lower()} "
        f"download_running={str(download_running).lower()}"
    )
    return {
        "running": True,
        "scan_running": scan_running,
        "download_running": download_running,
        "message": "Automation stop requested",
    }


@app.get("/api/automation/status")
async def get_automation_status() -> Dict[str, Any]:
    """Get split automation status."""
    require_storage_ready("settings", "library", "ignored", "automation", "automation_retry")
    return build_automation_status_payload()


@app.get("/api/logs")
def get_logs(
    limit: int = 50,
    level: Optional[str] = None,
    domain: Optional[str] = None,
    domains: Optional[str] = None,
    include_rotated: bool = False
):
    """Retrieve application logs."""
    requested_limit = max(1, min(int(limit or 50), 1000))
    domain_tokens: List[str] = []
    if domains:
        domain_tokens.extend(
            token.strip().lower()
            for token in str(domains).split(",")
            if token and token.strip()
        )
    if domain:
        domain_tokens.append(str(domain).strip().lower())
    unique_domains = list(dict.fromkeys(domain_tokens))

    entries = logger.get_logs(
        limit=requested_limit,
        level=level,
        domains=unique_domains or None,
        include_rotated=include_rotated,
    )
    return sign_log_entries(entries)


def log_export_redactor() -> LogRedactor:
    require_storage_ready("settings")
    return LogRedactor(settings_manager.get().provider_credentials)


@app.post("/api/logs/download/shown", response_class=PlainTextResponse)
def download_shown_logs(entries: List[Dict[str, str]]):
    redactor = log_export_redactor()
    try:
        text = "".join(redactor.line(line) for line in shown_log_lines(entries))
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Refresh the log viewer before downloading.") from exc
    return PlainTextResponse(text, headers={"Cache-Control": "no-store"})


@app.get("/api/logs/download", response_class=StreamingResponse)
def download_all_logs(redact: bool = True):
    """Download all retained application logs, independent of viewer filters."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    chunks = logger.iter_log_download()
    if redact:
        chunks = log_export_redactor().stream(chunks)
        stamp = f"redacted-{stamp}"
    name = f"subtitlemanager-all-logs-{stamp}"
    return StreamingResponse(
        stream_log_zip(chunks, f"{name}.txt"),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.zip"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/logs/files")
def get_log_files() -> Dict[str, Any]:
    """Retrieve retained log file metadata for the expanded history view."""
    return logger.get_log_files_manifest()


@app.get("/api/logs/history")
def get_log_history(
    limit: int = 300,
    level: Optional[str] = None,
    domain: Optional[str] = None,
    domains: Optional[str] = None,
    loaded_files: Optional[str] = None,
    cursor: Optional[str] = None,
    query: Optional[str] = None,
    search_mode: str = "loaded",
) -> Dict[str, Any]:
    """Retrieve paged log history for the expanded history view."""
    requested_limit = max(1, min(int(limit or 300), 1000))
    domain_tokens: List[str] = []
    if domains:
        domain_tokens.extend(
            token.strip().lower()
            for token in str(domains).split(",")
            if token and token.strip()
        )
    if domain:
        domain_tokens.append(str(domain).strip().lower())
    unique_domains = list(dict.fromkeys(domain_tokens))
    file_ids: List[str] = []
    if loaded_files:
        file_ids = [
            token.strip()
            for token in str(loaded_files).split(",")
            if token and token.strip()
        ]
    try:
        page = logger.get_log_history_page(
            limit=requested_limit,
            level=level,
            domains=unique_domains or None,
            loaded_files=file_ids or None,
            cursor=cursor,
            query=query,
            search_mode=search_mode,
        )
        sign_log_entries(page["entries"])
        return page
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# Compatibility adapters keep the historical symbols patchable for callers and
# tests while the process lifecycle, result decoding, and subtitle mutations
# live behind their owning modules.
def _run_scan_script_via_process_runner(
    paths: List[str],
    progress_path: Optional[Path] = None,
    batch_size: Optional[int] = None,
    job_id: Optional[str] = None,
    cancel_path: Optional[Path] = None,
    min_size_bytes: Optional[int] = None,
    ignored_paths: Optional[List[str]] = None,
    excluded_paths: Optional[List[str]] = None,
    embedded_subtitle_detection_enabled: bool = True,
    embedded_subtitle_parser_mode: str = "AUTO",
    detect_subdir_external_subtitles: bool = False,
    copy_subdir_subtitles_next_to_media: bool = False,
    desired_languages: Optional[List[str]] = None,
    scan_metadata_cache_enabled: bool = True,
    scan_cache_ttl_days: int = 180,
    force_refresh_metadata: bool = False,
    max_timeout_seconds: int = 1200,
    stall_timeout_seconds: int = 480,
    capture_all_scan_errors: bool = False,
    coverage_rules: CoverageRules = CoverageRules(),
) -> Dict[str, Any]:
    """Build the scan payload and delegate process lifecycle to the runner module."""
    try:
        script_path = Path(__file__).parent.parent / "execution" / "scan_media.py"
        ffprobe_status = resolve_ffprobe_status()
        parser_mode = normalize_embedded_parser_mode(embedded_subtitle_parser_mode)
        if parser_mode == "FFPROBE" and not ffprobe_status.get("available"):
            parser_mode = "AUTO"
        payload = {
            "paths": paths,
            "progress_path": str(progress_path) if progress_path else None,
            "batch_size": batch_size,
            "job_id": job_id,
            "cancel_path": str(cancel_path) if cancel_path else None,
            "min_size_bytes": min_size_bytes,
            "ignored_paths": ignored_paths or [],
            "excluded_paths": excluded_paths or [],
            "embedded_subtitle_detection_enabled": embedded_subtitle_detection_enabled,
            "embedded_subtitle_parser_mode": parser_mode,
            "detect_subdir_external_subtitles": bool(detect_subdir_external_subtitles),
            "copy_subdir_subtitles_next_to_media": bool(
                copy_subdir_subtitles_next_to_media and detect_subdir_external_subtitles
            ),
            "desired_languages": normalize_requested_languages(desired_languages or []),
            "coverage_rules": asdict(coverage_rules),
            "ffprobe_path": ffprobe_status.get("path"),
            "scan_metadata_cache_enabled": scan_metadata_cache_enabled,
            "scan_cache_ttl_days": max(0, min(3650, int(scan_cache_ttl_days or 0))),
            "force_refresh_metadata": force_refresh_metadata,
            "capture_all_scan_errors": bool(capture_all_scan_errors),
        }
        log_scan.debug(
            f"[scan_worker] start paths={len(paths or [])} batch_size={batch_size} "
            f"parser={parser_mode} force_refresh={bool(force_refresh_metadata)}"
        )

        def handle_scan_stdout(line: str) -> None:
            message = str(line or "").strip()
            if message:
                log_scan.debug(f"[scan_worker] stdout {message[:500]}")

        def handle_scan_stderr(line: str) -> None:
            message = str(line or "").strip()
            if message:
                log_scan.warning(f"[scan_worker] stderr {message[:500]}")

        command = [sys.executable, str(script_path), json.dumps(payload)]
        result = ProcessRunner().run_scan(
            command,
            progress_path=progress_path,
            max_timeout_seconds=max_timeout_seconds,
            stall_timeout_seconds=stall_timeout_seconds,
            progress_reader=read_scan_progress,
            on_stdout_line=handle_scan_stdout,
            on_stderr_line=handle_scan_stderr,
        )
        result.pop("elapsed_seconds", None)
        log_scan.info(
            f"[scan_worker] end success={bool(result.get('success'))} files={len(result.get('files') or [])} "
            f"error={str(result.get('error') or '')[:240]}"
        )
        for key, label in (
            ("cached_reused", "cache_reused"),
            ("rescanned", "rescanned"),
            ("embedded_refined", "embedded_refined"),
            ("parse_fallback_count", "parse_fallback"),
            ("parse_fallback_with_subtitles", "parse_fallback_with_subtitles"),
        ):
            if key in result:
                log_scan.debug(f"[scan_worker] {label}={result.get(key)}")
        for sample in (result.get("parse_fallback_samples") or [])[:5]:
            log_scan.warning(f"[scan_worker] parser fallback sample={str(sample)[:500]}")
        error_samples = result.get("errors") or result.get("error_samples") or result.get("scan_error_samples") or []
        if not isinstance(error_samples, list):
            error_samples = [error_samples]
        if capture_all_scan_errors:
            for sample in error_samples:
                log_scan.error(f"[scan_worker] error sample={str(sample)[:1000]}")
        else:
            for sample in error_samples[:5]:
                log_scan.warning(f"[scan_worker] error sample={str(sample)[:500]}")
        return result
    except Exception as exc:
        log_scan.error(f"[scan_worker] failed before result decoding: {exc}")
        return {"success": False, "error": str(exc) or "Scan process failed"}


def _run_download_script_via_process_runner(config: Dict[str, Any]) -> Dict[str, Any]:
    """Prepare the download payload while delegating worker lifecycle to ``ProcessRunner``."""
    script_path = Path(__file__).parent.parent / "execution" / "download_subtitles.py"
    payload: Dict[str, Any] = dict(config or {})
    batch_id = str(payload.get("batch_id") or uuid.uuid4().hex[:8])
    mode = str(payload.get("mode") or "manual").strip().lower()
    requested_provider_tokens = normalize_provider_tokens(payload.get("providers") or [])
    strategy_used = normalize_provider_strategy(payload.get("provider_strategy"))
    cooldown_minutes = max(0, int(payload.get("provider_cooldown_minutes", 0) or 0))
    effective_provider_tokens = list(requested_provider_tokens)
    cooldown_skipped: Dict[str, float] = {}
    cooldown_prefiltered_tokens: Set[str] = set()
    if requested_provider_tokens:
        effective_provider_tokens, cooldown_skipped = apply_provider_cooldown_filter(
            requested_provider_tokens, cooldown_minutes
        )
        cooldown_prefiltered_tokens = set(cooldown_skipped)
        if (
            mode == "test"
            and str(payload.get("action") or "").strip().lower() == "search_only"
            and cooldown_skipped
        ):
            # Keep the named provider in the probe so the worker can report an
            # explicit cooldown outcome instead of an empty provider selection.
            payload["provider_cooldowns"] = dict(cooldown_skipped)
            effective_provider_tokens = list(requested_provider_tokens)
            cooldown_prefiltered_tokens.clear()
        payload["providers"] = effective_provider_tokens
        payload["strict_provider_selection"] = True
    payload.update({
        "provider_strategy": strategy_used,
        "provider_skipped_cooldown_count": len(cooldown_skipped),
        "batch_id": batch_id,
        "mode": mode,
    })
    credentials = normalize_provider_credentials_map(payload.get("provider_credentials"))
    if payload.get("providers") is not None:
        credentials = {name: credentials[name] for name in effective_provider_tokens if name in credentials}
    payload["provider_credentials"] = credentials
    secrets = sorted({value for fields in credentials.values() for value in fields.values()}, key=len, reverse=True)
    item_timeout_seconds = max(0, int(payload.get("download_item_timeout_seconds", 0) or 0))
    path_count = len(payload.get("paths") or [])
    search_only = payload.get("search_only") or payload.get("action") == "search_only"
    pacing = max(0.0, float(payload.get("delay_seconds", 1.0))) * max(0, path_count - 1)
    timeout_seconds = max(60, item_timeout_seconds * path_count + int(pacing) + 30) if item_timeout_seconds else 600
    log_download.debug(
        f"[download_batch] START batch_id={batch_id} mode={mode} paths={path_count} "
        f"providers={','.join(requested_provider_tokens) or 'default'}"
    )
    stop_requested = _is_automation_stop_requested if mode == "auto" else _is_manual_download_stop_requested
    if payload.pop("health_job", False):
        stop_requested = health_store.stop.is_set
    rate_limited_providers: Set[str] = set()
    observed_events: List[Dict[str, Any]] = []

    def redact_errors(data: Any) -> None:
        # Keep structured identifiers and file paths intact, even for short usernames.
        if isinstance(data, dict):
            for key, value in data.items():
                if key in {"error", "last_error", "message"} and isinstance(value, str):
                    data[key] = redact_text(value, secrets)
                elif isinstance(value, (dict, list)):
                    redact_errors(value)
        elif isinstance(data, list):
            for item in data:
                redact_errors(item)

    def handle_stderr(line: str) -> None:
        event = parse_diagnostic_event(line)
        if event is not None:
            redact_errors(event)
            observed_events.append(event)
            if str(event.get("kind") or "").strip().lower() == "rate_limit":
                provider_token = normalize_provider_tokens([event.get("provider")])
                rate_limited_providers.update(provider_token)
            return
        log_subprocess_stderr_line("[download_subtitles]", redact_text(line, secrets))

    def log_download_item_activity(summary: Dict[str, Any]) -> None:
        status = summary["status"]
        media_name = summary["media_name"]
        if status == "success":
            message = f"Downloaded subtitles for {media_name}: {summary['languages']} ({summary['providers']})."
        elif status == "partial":
            message = (
                f"Partially downloaded subtitles for {media_name}: {summary['languages']}; "
                f"missing {summary['missing_languages']}."
            )
        elif status == "no_result":
            message = f"No subtitles found for {media_name} ({summary['requested_languages']})."
        else:
            message = f"Subtitle download failed for {media_name}: {summary['error'] or status}."
        log_download.activity(message)

    def run_worker(worker_config, **callbacks):
        return ProcessRunner().run_download(
            [sys.executable, str(script_path), "-"],
            stdin_text=json.dumps(worker_config),
            timeout_seconds=timeout_seconds,
            stop_requested=stop_requested,
            on_process=_set_manual_download_process if mode in {"manual", "test"} else None,
            on_stderr_line=handle_stderr,
            **callbacks,
        )

    try:
        result = run_worker(payload) if search_only else run_download_with_progress(
            payload, run_worker, observed_events, stop_requested
        )
        redact_errors(result)
    except Exception as exc:
        error = redact_text(exc, secrets) or "Download process failed"
        log_download.error(f"[download_batch] ERROR batch_id={batch_id}: {error}")
        return {
            "error": error,
            "batch_id": batch_id,
            "elapsed_seconds": 0.0,
            "results": [],
        }
    elapsed_seconds = float(result.get("elapsed_seconds", 0.0) or 0.0)
    result["batch_id"] = batch_id
    result["elapsed_seconds"] = elapsed_seconds
    final_diagnostics = result.get("provider_diagnostics")
    if isinstance(final_diagnostics, dict):
        provider_diagnostics = final_diagnostics
        provider_summary = result.get("provider_summary") if isinstance(result.get("provider_summary"), dict) else {}
        provider_timing_summary = result.get("provider_timing_summary") if isinstance(result.get("provider_timing_summary"), dict) else {}
    else:
        observed = diagnostics_from_events(observed_events)
        provider_diagnostics = observed.get("provider_diagnostics") or {}
        provider_summary = observed.get("provider_summary") or {}
        provider_timing_summary = observed.get("provider_timing_summary") or {}
        result["provider_summary"] = provider_summary
        result["provider_timing_summary"] = provider_timing_summary
        result["provider_diagnostics"] = provider_diagnostics
        result["provider_events"] = list(observed_events)
        result["diagnostics_version"] = DIAGNOSTICS_VERSION
    if cooldown_prefiltered_tokens:
        for token in cooldown_prefiltered_tokens:
            details = normalize_provider_diagnostics(provider_diagnostics.get(token))
            details["skipped_cooldown"] += 1
            details["last_outcome"] = "cooldown"
            details["cooldown_until"] = max(
                float(details.get("cooldown_until", 0.0) or 0.0),
                cooldown_skipped[token],
            )
            provider_diagnostics[token] = details
            provider_summary.setdefault(token, {
                "attempted": 0,
                "downloaded": 0,
                "failed": 0,
                "no_result": 0,
                "successful": 0,
                "content_downloaded": 0,
                "rate_limited": 0,
                "skipped_cooldown": 0,
            })["skipped_cooldown"] += 1
            provider_timing_summary.setdefault(token, {
                "attempted": 0,
                "timed_out": 0,
                "total_seconds": 0.0,
                "avg_seconds": 0.0,
                "timing_sample_count": 0,
                "stage_seconds": {"initialize": 0.0, "search": 0.0, "download": 0.0},
            })
    provider_summary = result.get("provider_summary")
    result["provider_summary"] = provider_summary if isinstance(provider_summary, dict) else {}
    result["provider_diagnostics"] = provider_diagnostics if isinstance(provider_diagnostics, dict) else {}
    result["provider_timing_summary"] = provider_timing_summary if isinstance(provider_timing_summary, dict) else {}
    result.setdefault("diagnostics_version", DIAGNOSTICS_VERSION)
    result["provider_skipped_cooldown_count"] = int(
        result.get("provider_skipped_cooldown_count", len(cooldown_skipped)) or 0
    )
    result["strategy_used"] = normalize_provider_strategy(result.get("strategy_used") or strategy_used)
    result["partial"] = int(result.get("partial", 0) or 0)
    result.setdefault("results", [])
    result_items = result.get("results") if isinstance(result.get("results"), list) else []
    result["provider_timing_summary"] = provider_timing_summary
    result["timed_out_count"] = int(
        result.get("timed_out_count", 0)
        or sum(int((stats or {}).get("timed_out", 0) or 0) for stats in provider_timing_summary.values())
    )
    if str(result.get("error") or "").strip() and not provider_timing_summary and is_timeout_error_text(result.get("error")):
        result["timed_out_count"] = max(1, int(result.get("timed_out_count", 0) or 0))
    provider_errors = {
        token: str(details.get("last_error") or "").strip()
        for token, details in (provider_diagnostics or {}).items()
        if isinstance(details, dict) and str(details.get("last_error") or "").strip()
    }
    # A worker can hit a rate limit and then succeed later in the same batch.
    # The recorder keeps the last error for diagnostics, so use its ordered
    # outcome before carrying a rate-limit event into runtime status.
    for token, details in (provider_diagnostics or {}).items():
        if not isinstance(details, dict):
            continue
        provider_token = str(token).strip().lower()
        error_kind = str(details.get("last_error_kind") or "").strip().lower()
        latest_outcome = str(details.get("last_outcome") or "").strip().lower()
        if error_kind == "rate_limit" and latest_outcome in {"", "error"}:
            rate_limited_providers.add(provider_token)
        elif error_kind == "dns" or latest_outcome in {"healthy", "no_matches", "unsupported", "cooldown"}:
            rate_limited_providers.discard(provider_token)
    # A resumed worker reports only its suffix. Use the complete event stream once.
    events = list(observed_events or result.get("provider_events") or [])
    for token in cooldown_prefiltered_tokens:
        events.append({"provider": token, "stage": "search", "outcome": "cooldown_skip",
                       "languages": payload.get("languages") or []})
    operation = ("preview" if payload.get("preview_only") else
                 "browse" if payload.get("include_candidates") else
                 "probe" if search_only or mode == "test" else "normal")
    update_provider_runtime_after_download(
        statistics_batch=(events, "batch:" + batch_id, operation) if events else None,
        strategy_used=str(result.get("strategy_used") or strategy_used),
        provider_summary=provider_summary if isinstance(provider_summary, dict) else {},
        provider_timing_summary=provider_timing_summary,
        provider_errors=provider_errors,
        cooldown_skipped=cooldown_skipped,
        rate_limited_providers=sorted(rate_limited_providers),
        cooldown_minutes=cooldown_minutes,
        provider_diagnostics=provider_diagnostics,
    )
    if result.get("cancelled"):
        result["error"] = "Automation stop requested" if mode == "auto" else "Manual download stop requested"
        result["message"] = result["error"]
        log_download.warning(f"[download_batch] CANCELLED batch_id={batch_id} elapsed_seconds={elapsed_seconds:.3f}")
        return result
    for item in result_items:
        if isinstance(item, dict):
            summary = summarize_download_item(item)
            if not payload.get("preview_only"):
                log_download_item_activity(summary)
            log_download.debug(
                f"[download_item] batch_id={batch_id} path={str(item.get('path') or '')[:240]} "
                f"status={str(item.get('status') or item.get('result') or 'unknown')} "
                f"provider={item.get('provider') or summary['providers']}"
            )
    log_download.info(
        f"[download_batch] END batch_id={batch_id} processed={result.get('processed', 0)} "
        f"successful={result.get('successful', 0)} partial={result.get('partial', 0)} "
        f"failed={result.get('failed', 0)} timed_out={result.get('timed_out_count', 0)} "
        f"elapsed_seconds={elapsed_seconds:.3f}"
    )
    return result


def run_scan_script(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Compatibility adapter for the historical scan worker symbol."""
    return _run_scan_script_via_process_runner(*args, **kwargs)


def run_download_script(config: Dict[str, Any]) -> Dict[str, Any]:
    """Compatibility adapter for the historical download worker symbol."""
    targets = config.get("recovery_targets") or {}
    recovery = (config.get("mode") == "auto" and config.get("automation_replace_if_better_score")
                and targets)
    if recovery:
        # Invalidate any previous authorization before contacting providers.
        keys = [health_checks.item_key(video, target["path"])
                for video, languages in targets.items() for target in languages.values()]
        sync_store.update_queue(remove=keys)
        versions = {}
        for video in targets:
            try:
                versions[video] = subtitle_health.identity(video)
            except OSError:
                continue
    result = _run_download_script_via_process_runner(config)
    if recovery:
        _queue_sync_after_search(config, result, versions)
    return result


def _restore_subtitle_metadata(video, target, entry, provenance, token):
    if not library_manager.get_by_path(video):
        raise ValueError("Restored subtitle has no library item")
    _subtitle_operations_for_current_library().update_library_after_restore(video, target, entry, provenance)
    if not provenance:
        remove_subtitle_provenance_path(video, target)
        return
    with automation_retry_lock:
        item = ensure_retry_item_locked(video)
        records = item.setdefault("subtitle_provenance", {})
        key = normalize_fs_path(target)
        # A renamed copy may still own the old inventory ID. Use the restore
        # operation's stable ID so replay is idempotent and both rows are unique.
        restored = normalize_subtitle_provenance_entry(dict(provenance, record_id=token))
        if records.get(key) != restored:
            records[key] = restored
            save_automation_retry_state_locked()


def _repair_subtitle_metadata(intent, token):
    video, source, target = intent["video"], intent["source"], intent["target"]
    kind = intent["kind"]
    operations = _subtitle_operations_for_current_library()
    if kind in {"restore", "edit"}:
        _restore_subtitle_metadata(video, target, intent["entry"], intent["provenance"], token)
    elif kind == "delete":
        operations.update_library_after_delete(video, source)
        remove_subtitle_provenance_path(video, source)
    elif kind == "rename":
        operations.update_library_after_rename(video, source, target, intent["language"])
        rename_subtitle_provenance_path(video, source, target, intent["language"])
    else:
        detail = intent.get("detail", {})
        language = intent.get("language") or detail.get("language") or "und"
        media = library_manager.get_by_path(video)
        key = normalize_fs_path(target)
        if media and not any(normalize_fs_path(s.get("path", "")) == key
                             for s in media.get("subtitles") or []):
            operations.update_library_after_copy(video, intent.get("entry", {}), target, language)
        if kind == "publish":
            previous = find_subtitle_for_media(media, target) if media else None
            if previous and previous.get("bad_sync"):
                operations.set_bad_sync(video, target, False)
            with automation_retry_lock:
                entry = ensure_retry_item_locked(video)
                existing = (entry.get("subtitle_provenance") or {}).get(key) or {}
                if existing.get("record_id") != token:
                    upsert_subtitle_provenance_from_result_item(
                        entry=entry, result_item={"details": [dict(detail, _pending_operation=token)]},
                        batch_id="recovered", mode=intent["mode"], downloaded_at=intent["created"],
                    )
                    save_automation_retry_state_locked()


def _record_provider_outcomes(outcomes):
    """Deduplicate by publication ID. Diagnostics failure must never block subtitle recovery."""
    try:
        if not outcomes or not settings_manager.get().provider_statistics_enabled:
            return
        with provider_runtime_lock:
            stats = provider_runtime_state.setdefault("statistics", {})
            changed = False
            for stage, record, media in outcomes:
                if not record.get("provider") or not record.get("record_id"):
                    continue
                event = dict(stage=stage, provider=record["provider"], media=media,
                             languages=[record.get("language") or "und"])
                changed |= provider_statistics.accumulate(stats, [event], stage + ":" + record["record_id"])
            if changed:
                save_provider_runtime_state_locked()
    except (StorageUnavailableError, OSError, TypeError, ValueError, AttributeError) as exc:
        log_download.warning("Could not record provider statistics (%s)", type(exc).__name__)


def _recover_subtitles():
    """Run only at startup or while still owning the writer reservation."""
    global subtitle_recovery_failed
    try:
        root = subtitle_recovery.directory()
        if not root.exists():
            return
        outcomes = []
        processed = []
        for path in sorted(root.iterdir()):
            if path.suffix != ".json":
                continue
            try:
                intent = json.loads(path.read_text(encoding="utf-8"))
                if subtitle_recovery.applied(intent):
                    _repair_subtitle_metadata(intent, path.stem)
                    if intent["kind"] in {"publish", "edit", "restore"}:
                        _refresh_health_target(intent["video"], intent["target"], intent.get("operation", intent["kind"]))
                    if intent["kind"] == "publish" and intent.get("detail", {}).get("provider"):
                        media = library_manager.get_by_path(intent["video"]) or {}
                        outcomes.append(("published", dict(intent["detail"], record_id=path.stem), media.get("type")))
                processed.append(path.stem)
            except Exception as exc:
                subtitle_recovery_failed = True
                log_storage.error(f"Subtitle repair pending for {path.name}: {exc}")
        _record_provider_outcomes(outcomes)
        for operation in processed:
            subtitle_recovery.acknowledge(operation)
    except OSError as exc:
        subtitle_recovery_failed = True
        log_storage.error(f"Unable to read pending subtitle operations: {exc}")


def _subtitle_backup_metadata(video, path):
    key = normalize_fs_path(path)
    media = library_manager.get_by_path(video) or {}
    return {
        "entry": find_external_subtitle_for_media(media, path),
        "provenance": collect_existing_provenance_by_target_path([video]).get(key),
    }


def _journal_subtitle_change(kind, video, source, *args, **kwargs):
    backup = _subtitle_backup_metadata(video, source) if kind in {"delete", "rename"} else None
    return subtitle_recovery.file_operation(kind, video, source, *args, backup=backup, **kwargs)


def _subtitle_operations_for_current_library() -> SubtitleFileOperations:
    return SubtitleFileOperations(
        library=library_manager,
        canonical_language=canonical_language,
        subtitle_extensions=SUBTITLE_EXTENSIONS,
        build_renamed_path=build_renamed_subtitle_path,
        remove_provenance=remove_subtitle_provenance_path,
        rename_provenance=rename_subtitle_provenance_path,
        rescan_media=rescan_video_and_update_library,
        journal=_journal_subtitle_change,
    )


# Pure policy symbols stay available from ``backend.main`` for compatibility;
# their implementation and tests live in the import-safe automation module.
parse_schedule_string = parse_policy_schedule_string
normalize_schedule_text = normalize_policy_schedule_text
canonical_schedule_entry = canonical_policy_schedule_entry
build_automation_schedule_signature = build_policy_schedule_signature
build_settings_automation_signatures = build_policy_settings_automation_signatures
evaluate_retry_eligibility = evaluate_policy_retry_eligibility


# Serve frontend static files at root
@app.get("/", include_in_schema=False)
@app.get("/setup", include_in_schema=False)
async def dashboard_page(request: Request):
    if request.url.path == "/" and "setup" not in request.query_params and is_first_setup():
        return RedirectResponse("/setup")
    return FileResponse("frontend/index.html")


app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=get_server_host(), port=get_server_port())
