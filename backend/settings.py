"""
Settings management for SubtitleManager.
Handles persistent configuration using JSON file storage.
"""
import os
import re
import copy
import posixpath
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.storage import JsonStore
from execution.subtitle_coverage import CoverageRules


class CopyPathMapping(BaseModel):
    """User-defined mapping from source media path prefix to copy target prefix."""
    source_prefix: str = Field(default="", description="Source path prefix")
    target_prefix: str = Field(default="", description="Target path prefix used for copy action")
    enabled: bool = Field(default=True, description="Whether this mapping is active")


class ScanPathEntry(BaseModel):
    """Scan path entry with enable toggle."""
    path: str = Field(default="", description="Scan or excluded path")
    enabled: bool = Field(default=True, description="Whether this path is active")


class LanguagePolicy(BaseModel, extra="forbid"):
    min_score_percent: Optional[int] = Field(None, ge=0, le=100)
    upgrade_until_score_percent: Optional[int] = Field(None, ge=0, le=100)
    hearing_impaired: Literal["any", "prefer", "avoid"] = "any"
    allow_machine_translated: bool = True
    provider_strategy: Optional[Literal["balanced", "fast_first"]] = None
    provider_priority: List[str] = Field(default_factory=list, max_length=50)

    @field_validator("provider_priority")
    @classmethod
    def validate_priority(cls, providers):
        if any(not re.fullmatch(r"[a-z0-9_-]{1,60}", name) for name in providers):
            raise ValueError("Invalid provider name")
        return list(dict.fromkeys(providers))


LanguagePolicies = Dict[Literal["sl", "en"], LanguagePolicy]


class AppSettings(BaseModel):
    """Application settings model."""
    path_mode: str = Field(default="container", description="Path handling mode (auto/runtime-aware)")
    media_root: str = Field(default="/media", description="Container media root for Docker path mode")
    scan_paths: List[ScanPathEntry] = Field(default_factory=list, description="Paths to scan for media")
    excluded_scan_paths: List[ScanPathEntry] = Field(default_factory=list, description="Folder paths to exclude from scanning")
    languages: List[str] = Field(default=['en'], description="Preferred subtitle languages")
    # Split automation fields.
    health_incremental: bool = True
    health_repair_enabled: bool = False
    sync_apply_enabled: bool = False
    sync_timeout_seconds: int = Field(default=300, ge=1, le=1800)
    automation_sync_enabled: bool = False
    automation_sync_schedule: str = "04:00"
    automation_sync_max_items: int = Field(default=10, ge=1, le=100)
    automation_health_enabled: bool = False
    automation_health_schedule: str = "cron:0 3 * * 0"
    automation_health_max_items: int = Field(default=100, ge=1, le=1000)
    automation_scan_enabled: bool = Field(default=False, description="Enable media scan automation")
    automation_scan_schedule: str = Field(default="every:6h", description="Schedule string for media scan automation")
    automation_download_enabled: bool = Field(default=False, description="Enable subtitle download automation")
    automation_download_schedule: str = Field(default="every:6h", description="Schedule string for subtitle download automation")
    automation_download_max_items_per_run: int = Field(default=10, ge=1, le=100, description="Maximum items to process per automated download run")
    automation_download_max_age_days: int = Field(default=0, ge=0, le=3650, description="Deprecated media modified-time age filter; kept for compatibility")
    automation_retire_min_age_days: int = Field(default=30, ge=0, le=3650, description="Minimum days a media item must be known before automation can retire missing subtitle retries")
    automation_retire_min_attempts: int = Field(default=8, ge=1, le=100, description="Minimum automation attempts per language before missing subtitle retries can be retired")
    automation_download_release_max_age_years: int = Field(default=0, ge=0, le=200, description="Maximum media release age (years) for automated download; 0 disables release-year filtering")
    automation_download_backoff_enabled: bool = Field(default=True, description="Enable per-item/language progressive retry backoff for automation downloads")
    automation_replace_if_better_score: bool = Field(default=True, description="Allow automation to replace existing subtitles only when a better known score is found")
    automation_upgrade_until_score_percent: int = Field(default=80, ge=0, le=100, description="Stop automation upgrade checks once existing subtitles reach this score percent")
    automation_download_dry_run: bool = Field(default=False, description="Dry-run mode for automated subtitle download")
    delay_between_downloads: float = Field(default=1.0, ge=0.0, le=60.0, description="Delay in seconds between downloads")
    scan_batch_size: int = Field(default=10, ge=0, le=100, description="Batch size for scanning; 0 scans per scan path")
    scan_timeout_normal_seconds: int = Field(default=1200, ge=60, le=21600, description="Maximum runtime for regular scan jobs (seconds)")
    scan_timeout_deep_seconds: int = Field(default=7200, ge=60, le=21600, description="Maximum runtime for deep scan jobs (seconds)")
    scan_stall_timeout_seconds: int = Field(default=480, ge=30, le=3600, description="Timeout for stalled scans without progress heartbeat (seconds)")
    min_video_size_mb: int = Field(default=100, ge=0, description="Ignore videos smaller than this size (MB); 0 disables")
    embedded_subtitle_detection_enabled: bool = Field(default=True, description="Detect embedded subtitle tracks during scan")
    embedded_subtitle_parser_mode: str = Field(default="AUTO", description="Embedded subtitle parser mode (AUTO, ENZYME, FFPROBE, SUBLIMINAL)")
    scan_metadata_cache_enabled: bool = Field(default=True, description="Reuse unchanged scan metadata from library cache")
    scan_cache_ttl_days: int = Field(default=180, ge=0, le=3650, description="Retain scan metadata cache entries for this many days; 0 disables age purge")
    providers: List[str] = Field(default=["opensubtitles", "addic7ed"], description="Subtitle providers to use")
    provider_credentials: Dict[str, Dict[str, str]] = Field(default_factory=dict, description="Provider credential map keyed by provider name")
    language_policies: LanguagePolicies = Field(default_factory=dict)
    subtitle_coverage: CoverageRules = Field(default_factory=CoverageRules)
    provider_statistics_enabled: bool = True
    provider_statistics_alerts: bool = True
    provider_strategy: str = Field(default="balanced", description="Provider selection strategy (balanced or fast_first)")
    download_item_timeout_seconds: int = Field(default=120, ge=0, le=1800, description="Per-item subtitle download timeout in seconds; 0 disables timeout")
    provider_cooldown_minutes: int = Field(default=15, ge=0, le=1440, description="Provider cooldown after rate-limit/temporary failures; 0 disables cooldown")
    download_min_score_percent: int = Field(default=60, ge=0, le=100, description="Minimum subtitle score threshold as percent of Subliminal max score")
    download_skip_wrong_fps: bool = Field(default=True, description="Skip subtitle candidates whose FPS mismatches the target video")
    subtitle_encoding: str = Field(default="utf-8-sig", description="Encoding to use when writing subtitle files")
    enable_delete_feature: bool = Field(default=False, description="Whether to show delete buttons for subtitles")
    show_subtitle_rename_button: bool = Field(default=False, description="Show rename button for normalized subtitle languages")
    detect_subdir_external_subtitles: bool = Field(default=False, description="Detect external subtitles in subdirectories during scan")
    copy_subdir_subtitles_next_to_media: bool = Field(default=False, description="Copy detected subdirectory subtitles next to media files")
    ignore_leading_the: bool = Field(default=False, description="Whether to ignore leading 'The' when sorting alphabetically")
    copy_path_mappings: List[CopyPathMapping] = Field(default_factory=list, description="Manual source->target prefix mappings for copy path action")
    max_path_display_chars: int = Field(default=150, ge=50, le=500, description="Maximum displayed path length in UI")
    log_limit: int = Field(default=100, ge=10, le=500, description="Maximum number of log entries to keep")
    log_refresh_interval_seconds: int = Field(default=3, ge=1, le=10, description="Interval in seconds to refresh log display")
    time_display_format: str = Field(default="locale", description="UI time display format (locale, 24h, 12h)")
    log_level: str = Field(default="INFO", description="Application log level (DEBUG, INFO, WARNING, ERROR)")
    log_max_file_mb: int = Field(default=5, ge=1, le=100, description="Maximum size per log file before rotation (MB)")
    log_backup_count: int = Field(default=5, ge=1, le=10, description="Total rotated log files to retain")
    log_flush_interval_seconds: int = Field(default=0, ge=0, le=60, description="Buffered log flush interval in seconds; 0 = auto")

    @staticmethod
    def _normalize_scan_path_entries(value: Any) -> List[dict]:
        return normalize_scan_path_entries(value)

    @field_validator("scan_paths", "excluded_scan_paths", mode="before")
    @classmethod
    def normalize_scan_path_entries(cls, value: Any) -> List[dict]:
        return cls._normalize_scan_path_entries(value)

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: Any) -> str:
        normalized = str(value or "INFO").strip().upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            return "INFO"
        return normalized

    @field_validator("time_display_format", mode="before")
    @classmethod
    def normalize_time_display_format(cls, value: Any) -> str:
        normalized = str(value or "locale").strip().lower()
        if normalized not in {"locale", "24h", "12h"}:
            return "locale"
        return normalized

    @field_validator("embedded_subtitle_parser_mode", mode="before")
    @classmethod
    def normalize_embedded_subtitle_parser_mode(cls, value: Any) -> str:
        return normalize_embedded_parser_mode(value)

    @field_validator("automation_scan_schedule", "automation_download_schedule", "automation_health_schedule", "automation_sync_schedule", mode="before")
    @classmethod
    def normalize_automation_schedule(cls, value: Any) -> str:
        text = str(value or "").strip()
        return re.sub(r"[;\n\r]+", ",", text)

    @field_validator("providers", mode="before")
    @classmethod
    def normalize_providers(cls, value: Any) -> List[str]:
        tokens: List[str] = []
        if isinstance(value, str):
            value = re.split(r"[,;\n\r]+", value)
        for item in value or []:
            token = str(item or "").strip().lower()
            if token and token not in tokens:
                tokens.append(token)
        return tokens

    @field_validator("provider_strategy", mode="before")
    @classmethod
    def normalize_provider_strategy(cls, value: Any) -> str:
        token = str(value or "balanced").strip().lower()
        if token not in {"balanced", "fast_first"}:
            return "balanced"
        return token

    @field_validator("provider_credentials", mode="before")
    @classmethod
    def normalize_provider_credentials(cls, value: Any) -> Dict[str, Dict[str, str]]:
        if not isinstance(value, dict):
            return {}

        normalized: Dict[str, Dict[str, str]] = {}
        for provider_name, credentials in value.items():
            provider_token = str(provider_name or "").strip().lower()
            if not provider_token or not isinstance(credentials, dict):
                continue

            cleaned_credentials: Dict[str, str] = {}
            for key, raw_value in credentials.items():
                key_token = str(key or "").strip().lower()
                if not key_token:
                    continue
                text_value = str(raw_value or "").strip()
                if text_value:
                    cleaned_credentials[key_token] = text_value

            if cleaned_credentials:
                normalized[provider_token] = cleaned_credentials

        return normalized

    def model_post_init(self, __context: Any) -> None:
        if not self.detect_subdir_external_subtitles and self.copy_subdir_subtitles_next_to_media:
            self.copy_subdir_subtitles_next_to_media = False


class SettingsUpdate(BaseModel):
    """Partial settings payload accepted by the HTTP API.

    Field types intentionally mirror the long-standing route model.  The
    complete, cross-field normalization is provided by
    :func:`normalize_settings_update` so it can be tested without importing
    the FastAPI application.
    """

    path_mode: Optional[str] = None
    media_root: Optional[str] = None
    scan_paths: Optional[List[ScanPathEntry]] = None
    excluded_scan_paths: Optional[List[ScanPathEntry]] = None
    languages: Optional[List[str]] = None
    health_incremental: Optional[bool] = None
    health_repair_enabled: Optional[bool] = None
    sync_apply_enabled: Optional[bool] = None
    sync_timeout_seconds: Optional[int] = Field(default=None, ge=1, le=1800)
    automation_sync_enabled: Optional[bool] = None
    automation_sync_schedule: Optional[str] = None
    automation_sync_max_items: Optional[int] = Field(default=None, ge=1, le=100)
    automation_health_enabled: Optional[bool] = None
    automation_health_schedule: Optional[str] = None
    automation_health_max_items: Optional[int] = Field(default=None, ge=1, le=1000)
    automation_scan_enabled: Optional[bool] = None
    automation_scan_schedule: Optional[str] = None
    automation_download_enabled: Optional[bool] = None
    automation_download_schedule: Optional[str] = None
    automation_download_max_items_per_run: Optional[int] = None
    automation_download_max_age_days: Optional[int] = None
    automation_retire_min_age_days: Optional[int] = None
    automation_retire_min_attempts: Optional[int] = None
    automation_download_release_max_age_years: Optional[int] = None
    automation_download_backoff_enabled: Optional[bool] = None
    automation_replace_if_better_score: Optional[bool] = None
    automation_upgrade_until_score_percent: Optional[int] = None
    automation_download_dry_run: Optional[bool] = None
    delay_between_downloads: Optional[float] = None
    scan_batch_size: Optional[int] = None
    scan_timeout_normal_seconds: Optional[int] = None
    scan_timeout_deep_seconds: Optional[int] = None
    scan_stall_timeout_seconds: Optional[int] = None
    min_video_size_mb: Optional[int] = None
    embedded_subtitle_detection_enabled: Optional[bool] = None
    embedded_subtitle_parser_mode: Optional[str] = None
    scan_metadata_cache_enabled: Optional[bool] = None
    scan_cache_ttl_days: Optional[int] = None
    providers: Optional[List[str]] = None
    provider_credentials: Optional[Dict[str, Dict[str, str]]] = None
    clear_provider_credentials: Optional[List[str]] = None
    language_policies: Optional[LanguagePolicies] = None
    subtitle_coverage: Optional[Dict[str, bool]] = None
    provider_statistics_enabled: Optional[bool] = None
    provider_statistics_alerts: Optional[bool] = None
    provider_strategy: Optional[str] = None
    download_item_timeout_seconds: Optional[int] = None
    provider_cooldown_minutes: Optional[int] = None
    download_min_score_percent: Optional[int] = None
    download_skip_wrong_fps: Optional[bool] = None
    subtitle_encoding: Optional[str] = None
    enable_delete_feature: Optional[bool] = None
    show_subtitle_rename_button: Optional[bool] = None
    detect_subdir_external_subtitles: Optional[bool] = None
    copy_subdir_subtitles_next_to_media: Optional[bool] = None
    ignore_leading_the: Optional[bool] = None
    copy_path_mappings: Optional[List[CopyPathMapping]] = None
    max_path_display_chars: Optional[int] = None
    log_refresh_interval_seconds: Optional[int] = None
    time_display_format: Optional[str] = None
    log_level: Optional[str] = None
    log_max_file_mb: Optional[int] = None
    log_backup_count: Optional[int] = None
    log_flush_interval_seconds: Optional[int] = None


def is_windows_drive_path(path: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", str(path or "")))


def is_unc_path(path: str) -> bool:
    value = str(path or "")
    return value.startswith("\\\\") or value.startswith("//")


def normalize_media_root(media_root: Optional[str]) -> str:
    root = str(media_root or "/media").strip()
    if not root.startswith("/"):
        root = "/" + root
    normalized = posixpath.normpath(root)
    if normalized == ".":
        normalized = "/media"
    return normalized


def normalize_input_path(path: str, mode: str) -> str:
    value = str(path or "").strip()
    if mode == "container":
        return posixpath.normpath(value)
    return os.path.normpath(value)


def path_is_under_media_root(path_value: str, media_root: str) -> bool:
    normalized_path = posixpath.normpath(path_value)
    normalized_root = normalize_media_root(media_root)
    return normalized_path == normalized_root or normalized_path.startswith(normalized_root + "/")


def validate_path_for_mode(path_value: str, mode: str, media_root: str, field_name: str) -> str:
    value = str(path_value or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail=f"{field_name} path cannot be empty")

    if mode == "container":
        if is_windows_drive_path(value) or is_unc_path(value):
            raise HTTPException(status_code=400, detail=f"{field_name} path must be a container path under {media_root}")
        if not value.startswith("/"):
            raise HTTPException(status_code=400, detail=f"{field_name} path must be absolute (example: {media_root}/movies)")
        normalized = normalize_input_path(value, mode)
        if not path_is_under_media_root(normalized, media_root):
            raise HTTPException(status_code=400, detail=f"{field_name} path must be under {media_root}")
        return normalized

    if mode == "windows":
        if is_windows_drive_path(value) or is_unc_path(value):
            return normalize_input_path(value, mode)
        raise HTTPException(status_code=400, detail=f"{field_name} path must be a Windows drive path or UNC share")

    return normalize_input_path(value, mode)


def validate_paths_for_mode(paths: Optional[List[str]], mode: str, media_root: str, field_name: str) -> List[str]:
    return [validate_path_for_mode(path_value, mode, media_root, field_name) for path_value in paths or []]


def normalize_scan_path_entries(entries: Optional[List[Any]]) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    for item in entries or []:
        if isinstance(item, str):
            path = item.strip()
            if path:
                normalized.append({"path": path, "enabled": True})
            continue
        if isinstance(item, dict):
            path = str(item.get("path") or "").strip()
            enabled = bool(item.get("enabled", True))
        else:
            path = str(getattr(item, "path", "") or "").strip()
            enabled = bool(getattr(item, "enabled", True))
        if path:
            normalized.append({"path": path, "enabled": enabled})
    return normalized


def sanitize_scan_path_entries(
    entries: Optional[List[Any]],
    mode: str,
    media_root: str,
    field_name: str,
) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    for entry in normalize_scan_path_entries(entries):
        normalized_path = validate_path_for_mode(entry["path"], mode, media_root, field_name)
        enabled = bool(entry.get("enabled", True))
        key = (normalized_path.lower(), enabled)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"path": normalized_path, "enabled": enabled})
    return cleaned


def extract_paths(entries: Optional[List[Any]], enabled_only: bool = False) -> List[str]:
    return [
        entry["path"]
        for entry in normalize_scan_path_entries(entries)
        if not enabled_only or entry.get("enabled", True)
    ]


def collect_path_warnings(
    scan_paths: List[Any],
    excluded_paths: List[Any],
    mode: str,
    media_root: str,
) -> List[str]:
    warnings: List[str] = []
    for path_value in extract_paths(scan_paths, enabled_only=False):
        try:
            validate_path_for_mode(path_value, mode, media_root, "Scan")
        except HTTPException:
            warnings.append(f"Scan path does not match {mode} mode: {path_value}")
    for path_value in extract_paths(excluded_paths, enabled_only=False):
        try:
            validate_path_for_mode(path_value, mode, media_root, "Excluded")
        except HTTPException:
            warnings.append(f"Excluded path does not match {mode} mode: {path_value}")
    return warnings


def sanitize_copy_path_mappings(mappings: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    seen = set()
    for mapping in mappings or []:
        if isinstance(mapping, dict):
            source = str(mapping.get("source_prefix") or "").strip()
            target = str(mapping.get("target_prefix") or "").strip()
            enabled = bool(mapping.get("enabled", True))
        else:
            source = str(getattr(mapping, "source_prefix", "") or "").strip()
            target = str(getattr(mapping, "target_prefix", "") or "").strip()
            enabled = bool(getattr(mapping, "enabled", True))
        if not source or not target:
            continue
        key = (source.lower(), target.lower(), enabled)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"source_prefix": source, "target_prefix": target, "enabled": enabled})
    return cleaned


def normalize_embedded_parser_mode(value: Optional[str]) -> str:
    mode = str(value or "AUTO").strip().upper()
    return mode if mode in {"AUTO", "ENZYME", "FFPROBE", "SUBLIMINAL"} else "AUTO"


def normalize_settings_update(
    updates: SettingsUpdate,
    settings: AppSettings,
    *,
    effective_mode: str,
) -> Dict[str, Any]:
    """Normalize and validate a partial settings update against current state."""
    update_dict = {
        key: value
        for key, value in updates.model_dump().items()
        if value is not None
    }
    if "subtitle_coverage" in update_dict:
        # The wizard edits only embedded text. Validate the combined rules.
        rules = {**vars(settings.subtitle_coverage), **update_dict["subtitle_coverage"]}
        try:
            CoverageRules(**rules)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        update_dict["subtitle_coverage"] = rules
    # Credentials are write-only. An empty form means no change. Clear a
    # provider first so a replacement can also omit obsolete fields.
    clear = update_dict.pop("clear_provider_credentials", [])
    changes = AppSettings.normalize_provider_credentials(update_dict.pop("provider_credentials", {}))
    if clear or changes:
        credentials = copy.deepcopy(settings.provider_credentials)
        for provider in clear:
            credentials.pop(provider.strip().lower(), None)
        for provider, fields in changes.items():
            credentials.setdefault(provider, {}).update(fields)
        update_dict["provider_credentials"] = credentials

    media_root = normalize_media_root(update_dict.get("media_root", settings.media_root))

    if "path_mode" in update_dict:
        update_dict["path_mode"] = "container"
    if "media_root" in update_dict:
        update_dict["media_root"] = media_root
    if "scan_paths" in update_dict:
        update_dict["scan_paths"] = sanitize_scan_path_entries(
            update_dict["scan_paths"], effective_mode, media_root, "Scan"
        )
    if "excluded_scan_paths" in update_dict:
        update_dict["excluded_scan_paths"] = sanitize_scan_path_entries(
            update_dict["excluded_scan_paths"], effective_mode, media_root, "Excluded"
        )
    if "copy_path_mappings" in update_dict:
        update_dict["copy_path_mappings"] = sanitize_copy_path_mappings(update_dict["copy_path_mappings"])

    if "detect_subdir_external_subtitles" in update_dict and not bool(update_dict["detect_subdir_external_subtitles"]):
        update_dict["copy_subdir_subtitles_next_to_media"] = False
    if "copy_subdir_subtitles_next_to_media" in update_dict:
        detect_enabled = bool(
            update_dict.get("detect_subdir_external_subtitles", settings.detect_subdir_external_subtitles)
        )
        if not detect_enabled:
            update_dict["copy_subdir_subtitles_next_to_media"] = False

    # Schedule parsing is kept at the settings boundary while reusing the
    # canonical automation grammar and its established HTTP error payloads.
    from backend.automation import normalize_schedule_text, parse_schedule_string

    for field_name in ("automation_scan_schedule", "automation_download_schedule", "automation_health_schedule", "automation_sync_schedule"):
        if field_name in update_dict:
            update_dict[field_name] = normalize_schedule_text(update_dict[field_name])

    for kind in ("health", "sync"):
        name = f"automation_{kind}_schedule"
        toggle = f"automation_{kind}_enabled"
        enabled = update_dict.get(toggle, getattr(settings, toggle))
        if name in update_dict or enabled:
            entries = parse_schedule_string(update_dict.get(name, getattr(settings, name)), name)
            if enabled and not entries:
                raise HTTPException(status_code=422, detail=f"{name}: a schedule is required")

    target_scan_enabled = bool(update_dict.get("automation_scan_enabled", settings.automation_scan_enabled))
    target_scan_schedule = str(
        update_dict.get("automation_scan_schedule", settings.automation_scan_schedule) or ""
    ).strip()
    if "automation_scan_schedule" in update_dict or target_scan_enabled:
        scan_entries = parse_schedule_string(target_scan_schedule, "automation_scan_schedule") if target_scan_schedule else []
        if target_scan_enabled and not scan_entries:
            raise HTTPException(
                status_code=422,
                detail="automation_scan_schedule: at least one schedule token is required when enabled",
            )

    target_download_enabled = bool(
        update_dict.get("automation_download_enabled", settings.automation_download_enabled)
    )
    target_download_schedule = str(
        update_dict.get("automation_download_schedule", settings.automation_download_schedule) or ""
    ).strip()
    if "automation_download_schedule" in update_dict or target_download_enabled:
        download_entries = (
            parse_schedule_string(target_download_schedule, "automation_download_schedule")
            if target_download_schedule
            else []
        )
        if target_download_enabled and not download_entries:
            raise HTTPException(
                status_code=422,
                detail="automation_download_schedule: at least one schedule token is required when enabled",
            )

    return update_dict


class SettingsManager:
    """Manages application settings with JSON persistence."""
    
    def __init__(self, settings_file: str = None, *, on_change=None):
        if settings_file is None:
            config_dir = os.environ.get("CONFIG_DIR", "config")
            settings_file = os.path.join(config_dir, "settings.json")
            
        self.settings_file = Path(settings_file)
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self._settings: Optional[AppSettings] = None
        self._store = JsonStore(
            self.settings_file,
            store_name="settings",
            default_factory=lambda: AppSettings().model_dump(),
            validator=self._validate_payload,
            on_change=on_change,
        )
        self.load()

    @staticmethod
    def _validate_payload(data: Any) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("settings JSON must contain an object")
        return AppSettings(**data).model_dump()
    
    def load(self) -> AppSettings:
        """Load settings from file or create defaults."""
        with self._store.lock:
            if self._settings is not None:
                return copy.deepcopy(self._settings)

            data = self._store.load()
            self._settings = AppSettings(**data)
            return copy.deepcopy(self._settings)
    
    def save(self, settings: AppSettings) -> None:
        """Save settings to file."""
        with self._store.lock:
            candidate = AppSettings(**settings.model_dump())
            self._store.save(candidate.model_dump())
            self._settings = candidate
    
    def get(self) -> AppSettings:
        """Get current settings."""
        with self._store.lock:
            if self._settings is None:
                self.load()
            error = self._store.error()
            if error is not None:
                raise error
            return copy.deepcopy(self._settings)

    def revision(self) -> int:
        return self._store.revision

    def storage_status(self) -> Dict[str, Any]:
        return {"store": "settings", **self._store.status()}

    def is_available(self) -> bool:
        return self._store.is_available()

    def ensure_available(self) -> None:
        error = self._store.error()
        if error is not None:
            raise error
    
    def update(self, **kwargs) -> AppSettings:
        """Update specific settings fields."""
        with self._store.lock:
            if self._settings is None:
                self.load()
            self.ensure_available()
            current = copy.deepcopy(self._settings)
            updated_data = current.model_dump()
            updated_data.update(kwargs)
            updated = AppSettings(**updated_data)
            self._store.save(updated.model_dump())
            self._settings = updated
            return copy.deepcopy(updated)
