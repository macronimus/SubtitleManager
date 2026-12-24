"""Automation policy and runtime coordination.

This module deliberately contains no application singletons.  FastAPI wires
the concrete storage, logger, and scheduler adapters in ``main``; policy
functions and the small runtime coordinator remain safe to import in tests.
"""

from __future__ import annotations

import re
import copy
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException
from apscheduler.triggers.cron import CronTrigger


SCHEDULE_TIME_PATTERN = re.compile(r"^(?P<hour>\d{1,2}):(?P<minute>\d{2})$")
SCHEDULE_EVERY_PATTERN = re.compile(r"^(?P<count>\d+)\s*(?P<unit>[mhdMHD])$")
DEFAULT_BACKOFF_LADDER_HOURS = (0, 6, 24, 72, 168, 336, 720)
RETRY_RETIRE_FAILURE_RESULTS = frozenset({
    "partial",
    "missing",
    "failed",
    "timeout",
    "no_result",
})


def parse_schedule_string(schedule_text: str, field_name: str) -> List[Dict[str, Any]]:
    """Parse the supported automation schedule syntax."""
    raw = str(schedule_text or "").strip()
    if not raw:
        return []

    tokens = [str(token).strip() for token in re.split(r"[,\n;]+", raw) if str(token).strip()]
    entries: List[Dict[str, Any]] = []
    for token in tokens:
        time_match = SCHEDULE_TIME_PATTERN.fullmatch(token)
        if time_match:
            hour = int(time_match.group("hour"))
            minute = int(time_match.group("minute"))
            if hour > 23 or minute > 59:
                raise HTTPException(status_code=422, detail=f"{field_name}: invalid time token '{token}'")
            entries.append({"kind": "time", "hour": hour, "minute": minute, "token": token})
            continue

        if token.lower().startswith("cron:"):
            expr = token.split(":", 1)[1].strip()
            if not expr:
                raise HTTPException(status_code=422, detail=f"{field_name}: missing cron expression in '{token}'")
            try:
                CronTrigger.from_crontab(expr)
            except Exception as exc:
                raise HTTPException(status_code=422, detail=f"{field_name}: invalid cron token '{token}'") from exc
            entries.append({"kind": "cron", "expr": expr, "token": token})
            continue

        if token.lower().startswith("every:"):
            body = token.split(":", 1)[1].strip()
            every_match = SCHEDULE_EVERY_PATTERN.fullmatch(body)
            if not every_match:
                raise HTTPException(status_code=422, detail=f"{field_name}: invalid interval token '{token}'")
            count = int(every_match.group("count"))
            unit = every_match.group("unit").lower()
            if count <= 0:
                raise HTTPException(status_code=422, detail=f"{field_name}: invalid interval token '{token}'")
            minutes = count
            if unit == "h":
                minutes = count * 60
            elif unit == "d":
                minutes = count * 24 * 60
            entries.append({"kind": "every", "minutes": minutes, "token": f"every:{count}{unit}"})
            continue

        raise HTTPException(status_code=422, detail=f"{field_name}: unsupported token '{token}'")

    return entries


def normalize_schedule_text(schedule_text: str) -> str:
    tokens = [
        str(token).strip()
        for token in re.split(r"[,\n;]+", str(schedule_text or ""))
        if str(token).strip()
    ]
    return ", ".join(tokens)


def canonical_schedule_entry(entry: Dict[str, Any]) -> str:
    kind = str(entry.get("kind") or "").strip().lower()
    if kind == "time":
        hour = max(0, int(entry.get("hour", 0) or 0))
        minute = max(0, int(entry.get("minute", 0) or 0))
        return f"time:{hour:02d}:{minute:02d}"
    if kind == "cron":
        expr = " ".join(str(entry.get("expr") or "").strip().split()).lower()
        return f"cron:{expr}"
    if kind == "every":
        minutes = max(1, int(entry.get("minutes", 0) or 0))
        return f"every:{minutes}"
    return "unknown:"


def build_automation_schedule_signature(enabled: bool, entries: Sequence[Dict[str, Any]]) -> str:
    if not enabled:
        return "enabled:0"
    tokens = sorted(canonical_schedule_entry(entry) for entry in entries)
    return f"enabled:1|{'|'.join(tokens)}"


def build_settings_automation_signatures(settings: Any) -> Dict[str, str]:
    """Build stable signatures used to avoid resetting interval anchors."""
    result: Dict[str, str] = {}
    domains = (
        (
            "sync",
            bool(getattr(settings, "automation_sync_enabled", False)),
            str(getattr(settings, "automation_sync_schedule", "") or "").strip(),
            "automation_sync_schedule",
        ),
        (
            "health",
            bool(getattr(settings, "automation_health_enabled", False)),
            str(getattr(settings, "automation_health_schedule", "") or "").strip(),
            "automation_health_schedule",
        ),
        (
            "scan",
            bool(getattr(settings, "automation_scan_enabled", False)),
            str(getattr(settings, "automation_scan_schedule", "") or "").strip(),
            "automation_scan_schedule",
        ),
        (
            "download",
            bool(getattr(settings, "automation_download_enabled", False)),
            str(getattr(settings, "automation_download_schedule", "") or "").strip(),
            "automation_download_schedule",
        ),
    )
    for key, enabled, schedule_text, field_name in domains:
        entries = parse_schedule_string(schedule_text, field_name) if enabled else []
        result[key] = build_automation_schedule_signature(enabled, entries)
    return result


def select_download_batch(
    candidates: Sequence[str],
    state: Dict[str, Any],
    max_items: int,
) -> Tuple[List[str], Dict[str, Any]]:
    """Select priority paths first, then continue with a stable round-robin cursor."""
    dedup_candidates = list(dict.fromkeys(str(path).strip() for path in candidates if str(path).strip()))
    if not dedup_candidates:
        state["download_cursor"] = 0
        return [], state

    limit = max(1, int(max_items or 1))
    selected: List[str] = []
    priority_paths = [str(path).strip() for path in state.get("priority_paths", []) if str(path).strip()]
    candidate_set = set(dedup_candidates)
    priority_candidates = [path for path in priority_paths if path in candidate_set]
    selected.extend(priority_candidates[:limit])

    remaining_limit = max(0, limit - len(selected))
    selected_set = set(selected)
    remaining_candidates = [path for path in dedup_candidates if path not in selected_set]
    cursor = max(0, int(state.get("download_cursor", 0) or 0))
    if remaining_candidates and remaining_limit > 0:
        offset = cursor % len(remaining_candidates)
        ordered = remaining_candidates[offset:] + remaining_candidates[:offset]
        rr_selected = ordered[:remaining_limit]
        selected.extend(rr_selected)
        selected_set.update(rr_selected)
        state["download_cursor"] = (offset + len(rr_selected)) % len(remaining_candidates)
    else:
        state["download_cursor"] = 0 if not remaining_candidates else cursor % len(remaining_candidates)

    state["priority_paths"] = [path for path in priority_paths if path not in selected_set]
    return selected, state


def normalize_retry_language_entry(value: Any) -> Dict[str, Any]:
    """Return the stable, persisted shape used by retry lifecycle state."""
    raw = dict(value) if isinstance(value, dict) else {}
    attempt_count = max(0, int(raw.get("attempt_count", 0) or 0))
    last_attempt_at = str(raw.get("last_attempt_at") or "").strip() or None
    next_eligible_at = max(0.0, float(raw.get("next_eligible_at", 0.0) or 0.0))
    last_result = str(raw.get("last_result") or "").strip().lower()
    if last_result not in {"success", "partial", "missing", "failed", "timeout", "no_result", "skipped", ""}:
        last_result = "failed"
    normalized = copy.deepcopy(raw)
    normalized.update({
        "attempt_count": attempt_count,
        "last_attempt_at": last_attempt_at,
        "next_eligible_at": next_eligible_at,
        "last_result": last_result,
        "retired_at": str(raw.get("retired_at") or "").strip() or None,
        "retire_reason": str(raw.get("retire_reason") or "").strip().lower() or None,
    })
    return normalized


def get_backoff_delay_hours(attempt_count: int, ladder: Sequence[int] = DEFAULT_BACKOFF_LADDER_HOURS) -> int:
    count = max(0, int(attempt_count or 0))
    if not ladder:
        return 0
    return int(ladder[min(count, len(ladder) - 1)])


def iso_to_unix_timestamp(value: Any) -> Optional[float]:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def get_item_known_age_days(item: Dict[str, Any], now_ts: Optional[float] = None) -> Optional[float]:
    first_seen_ts = iso_to_unix_timestamp(item.get("first_seen_at") if isinstance(item, dict) else None)
    if first_seen_ts is None:
        return None
    current_ts = float(now_ts if now_ts is not None else time.time())
    return max(0.0, (current_ts - first_seen_ts) / 86400.0)


def should_retire_retry_language(
    *,
    item: Dict[str, Any],
    language_state: Dict[str, Any],
    settings: Optional[Any] = None,
    min_age_days: int = 30,
    min_attempts: int = 8,
    now_ts: Optional[float] = None,
) -> bool:
    if settings is not None:
        min_age_days = getattr(settings, "automation_retire_min_age_days", min_age_days)
        min_attempts = getattr(settings, "automation_retire_min_attempts", min_attempts)
    known_age_days = get_item_known_age_days(item, now_ts=now_ts)
    return (
        known_age_days is not None
        and known_age_days >= float(max(0, int(min_age_days or 0)))
        and max(0, int(language_state.get("attempt_count", 0) or 0)) >= max(1, int(min_attempts or 1))
    )


def get_next_retry_retirement_at(
    *,
    item: Dict[str, Any],
    language_states: Dict[str, Dict[str, Any]],
    settings: Optional[Any] = None,
    now_ts: Optional[float] = None,
) -> Optional[float]:
    """Return when an active retry first crosses the existing retirement policy."""
    first_seen_ts = iso_to_unix_timestamp(item.get("first_seen_at") if isinstance(item, dict) else None)
    if first_seen_ts is None:
        return None
    minimum_age_days = getattr(settings, "automation_retire_min_age_days", 30) if settings is not None else 30
    retirement_ts = first_seen_ts + max(0, int(minimum_age_days or 0)) * 86400
    current_ts = float(now_ts if now_ts is not None else time.time())
    if retirement_ts <= current_ts:
        return None
    for raw_state in (language_states or {}).values():
        state = normalize_retry_language_entry(raw_state)
        if state.get("retired_at") or str(state.get("last_result") or "").strip().lower() not in RETRY_RETIRE_FAILURE_RESULTS:
            continue
        if should_retire_retry_language(
            item=item,
            language_state=state,
            settings=settings,
            now_ts=retirement_ts,
        ):
            return retirement_ts
    return None


def get_next_release_age_transition_at(
    release_year: Optional[int],
    maximum_age_years: int,
    now_ts: Optional[float] = None,
) -> Optional[float]:
    """Return local January 1 when a release-year cap first becomes exceeded."""
    maximum_age = max(0, int(maximum_age_years or 0))
    if release_year is None or maximum_age == 0:
        return None
    current_ts = float(now_ts if now_ts is not None else time.time())
    transition_ts = datetime(int(release_year) + maximum_age + 1, 1, 1).timestamp()
    return transition_ts if transition_ts > current_ts else None


def clear_retry_retirement(language_state: Dict[str, Any]) -> None:
    language_state["retired_at"] = None
    language_state["retire_reason"] = None


def maybe_retire_retry_language(
    *,
    item: Dict[str, Any],
    language_state: Dict[str, Any],
    settings: Optional[Any] = None,
    min_age_days: int = 30,
    min_attempts: int = 8,
    now_ts: Optional[float] = None,
    now_iso: Optional[str] = None,
) -> bool:
    if language_state.get("retired_at"):
        return False
    if str(language_state.get("last_result") or "").strip().lower() not in {
        "partial", "missing", "failed", "timeout", "no_result"
    }:
        return False
    if not should_retire_retry_language(
        item=item,
        language_state=language_state,
        settings=settings,
        min_age_days=min_age_days,
        min_attempts=min_attempts,
        now_ts=now_ts,
    ):
        return False
    language_state["retired_at"] = now_iso or datetime.now().isoformat()
    language_state["retire_reason"] = "min_age_and_attempts"
    language_state["next_eligible_at"] = 0.0
    return True


def evaluate_retry_eligibility(
    language_states: Dict[str, Dict[str, Any]],
    *,
    item: Optional[Dict[str, Any]] = None,
    settings: Optional[Any] = None,
    now_ts: Optional[float] = None,
    backoff_enabled: bool = True,
) -> Dict[str, Any]:
    """Evaluate retry states without mutating or persisting them.

    When ``item`` is supplied, retirement is projected from the lifecycle
    policy before backoff evaluation.  This keeps read-only callers aligned
    with explicit lifecycle processing while leaving the persisted state
    unchanged until that processing runs.
    """
    current_ts = float(now_ts if now_ts is not None else time.time())
    eligible: List[str] = []
    blocked: Dict[str, float] = {}
    retired: List[str] = []
    for language, raw_state in language_states.items():
        state = normalize_retry_language_entry(raw_state)
        projected_retired = bool(state.get("retired_at"))
        if not projected_retired and isinstance(item, dict):
            projected_retired = (
                str(state.get("last_result") or "").strip().lower()
                in RETRY_RETIRE_FAILURE_RESULTS
                and should_retire_retry_language(
                    item=item,
                    language_state=state,
                    settings=settings,
                    now_ts=current_ts,
                )
            )
        if projected_retired:
            retired.append(language)
            continue
        next_eligible_at = float(state.get("next_eligible_at", 0.0) or 0.0)
        if backoff_enabled and next_eligible_at > current_ts:
            blocked[language] = next_eligible_at
        else:
            eligible.append(language)
    if eligible:
        bucket = "eligible"
    elif blocked:
        bucket = "blocked_backoff"
    elif retired:
        bucket = "retired"
    else:
        bucket = "none"
    return {
        "eligible_languages": eligible,
        "blocked_languages": blocked,
        "retired_languages": retired,
        "eligibility_bucket": bucket,
    }


class AutomationRetryCoordinator:
    """Coordinate persisted retry lifecycle through explicit application seams.

    The coordinator owns lifecycle sequencing and policy evaluation.  Storage,
    media identity, and result-specific helpers are injected by the backend so
    this module remains import-safe and does not create application singletons.
    """

    def __init__(self, state: Dict[str, Any], lock: threading.Lock) -> None:
        self.state = state
        self.lock = lock

    def initialize(
        self,
        load_state: Callable[[], Dict[str, Any]],
        durable_snapshot: Callable[[Dict[str, Any]], None],
    ) -> None:
        loaded = load_state()
        with self.lock:
            self.state.clear()
            self.state.update(loaded)
            durable_snapshot(loaded)

    def reconcile_media(
        self,
        media: Dict[str, Any],
        *,
        normalize_path: Callable[[str], str],
        build_identity: Callable[[Dict[str, Any], str], str],
        ensure_empty_item: Callable[[str], Dict[str, Any]],
        save_state: Callable[[], None],
        touch_seen: bool = False,
        persist: bool = True,
    ) -> Dict[str, Any]:
        """Reconcile a media entry's path and lifecycle identity under the lock."""
        path_value = str((media or {}).get("path") or "").strip()
        normalized_path = normalize_path(path_value)
        if not normalized_path:
            return ensure_empty_item(path_value)

        items = self.state.setdefault("items", {})
        identity_key = build_identity(media, path_value)
        now_iso = datetime.now().isoformat()
        item = items.get(normalized_path)
        changed = False
        # A lifecycle identity is useful for grouping and diagnostics, but it
        # is not evidence that a media file moved.  Cross-path migration is
        # performed only by the scan/repair reconciliation seam after a
        # complete scan proves the old files are absent and a unique candidate
        # exists.  Keeping this lookup exact-path prevents a present copy from
        # stealing another path's retry history.

        if not isinstance(item, dict):
            item = {
                "path": path_value,
                "identity_key": identity_key,
                "first_seen_at": now_iso,
                "last_seen_at": now_iso,
                "languages": {},
                "last_download": None,
                "subtitle_provenance": {},
            }
            items[normalized_path] = item
            changed = True
        if str(item.get("path") or "") != path_value:
            item["path"] = path_value
            changed = True
        if identity_key and str(item.get("identity_key") or "") != identity_key:
            item["identity_key"] = identity_key
            changed = True
        if not str(item.get("first_seen_at") or "").strip():
            item["first_seen_at"] = now_iso
            changed = True
        if touch_seen or not str(item.get("last_seen_at") or "").strip():
            item["last_seen_at"] = now_iso
            changed = True
        if not isinstance(item.get("languages"), dict):
            item["languages"] = {}
            changed = True
        if not isinstance(item.get("subtitle_provenance"), dict):
            item["subtitle_provenance"] = {}
            changed = True
        if changed and persist:
            save_state()
        return item

    def sync_seen(
        self,
        media_items: Sequence[Dict[str, Any]],
        *,
        reconcile_media: Callable[..., Dict[str, Any]],
        media_languages: Callable[..., Set[str]],
        normalize_state: Callable[[Any], Dict[str, Any]],
        clear_retirement: Callable[[Dict[str, Any]], None],
        save_state: Callable[[], None],
    ) -> int:
        touched = 0
        with self.lock:
            for media_item in media_items:
                if not isinstance(media_item, dict) or not str(media_item.get("path") or "").strip():
                    continue
                item = reconcile_media(media_item, touch_seen=True, persist=False)
                present_languages = media_languages(media_item, include_external=True)
                languages_payload = item.get("languages") if isinstance(item.get("languages"), dict) else {}
                for lang in present_languages:
                    state = normalize_state(languages_payload.get(lang))
                    if state.get("retired_at"):
                        clear_retirement(state)
                        if state.get("last_result") != "success":
                            state["last_result"] = "success"
                        state["next_eligible_at"] = 0.0
                        languages_payload[lang] = state
                touched += 1
            # Every reconciled item gets a fresh last_seen_at timestamp.
            if touched:
                save_state()
        return touched

    def apply_backoff_updates_locked(
        self,
        *,
        result_item: Dict[str, Any],
        settings: Any,
        ensure_item: Callable[[str], Dict[str, Any]],
        normalize_languages: Callable[[Any], List[str]],
        canonical_language: Callable[[Any], Optional[str]],
        is_timeout: Callable[[str], bool],
        now_ts: Optional[float] = None,
        now_iso: Optional[str] = None,
    ) -> None:
        """Caller holds the retry lock and saves the completed group."""
        path = str(result_item.get("path") or "").strip()
        if not path:
            return
        status = str(result_item.get("status") or ("success" if result_item.get("success") else "error")).strip().lower() or "error"
        error_text = str(result_item.get("error") or "").strip()
        requested = normalize_languages(result_item.get("requested_languages") or [])
        downloaded = set(normalize_languages(result_item.get("languages") or []))
        skipped: Set[str] = set()
        for conflict in result_item.get("conflicts") or []:
            if isinstance(conflict, dict):
                token = canonical_language(conflict.get("language"))
                if token:
                    skipped.add(token)
        current_ts = float(now_ts if now_ts is not None else time.time())
        timestamp = now_iso or datetime.now().isoformat()
        item = ensure_item(path)
        languages = item.setdefault("languages", {})
        for lang in requested:
            token = canonical_language(lang)
            if not token:
                continue
            state = normalize_retry_language_entry(languages.get(token))
            state["last_attempt_at"] = timestamp
            if token in downloaded:
                state["attempt_count"] = 0
                state["next_eligible_at"] = 0.0
                state["last_result"] = "success"
                clear_retry_retirement(state)
            elif token in skipped:
                state["last_result"] = "skipped"
            else:
                state["attempt_count"] = max(0, int(state.get("attempt_count", 0) or 0)) + 1
                delay_hours = get_backoff_delay_hours(state["attempt_count"])
                state["next_eligible_at"] = current_ts + delay_hours * 3600
                if status == "no_result":
                    state["last_result"] = "no_result"
                elif is_timeout(error_text):
                    state["last_result"] = "timeout"
                elif status == "partial":
                    state["last_result"] = "partial"
                elif status == "success":
                    state["last_result"] = "missing"
                else:
                    state["last_result"] = "failed"
                if maybe_retire_retry_language(item=item, language_state=state, settings=settings, now_ts=current_ts, now_iso=timestamp):
                    state["next_eligible_at"] = 0.0
            languages[token] = state

    def evaluate(
        self,
        language_states: Dict[str, Dict[str, Any]],
        *,
        item: Optional[Dict[str, Any]] = None,
        settings: Optional[Any] = None,
        now_ts: Optional[float] = None,
        backoff_enabled: bool = True,
    ) -> Dict[str, Any]:
        return evaluate_retry_eligibility(
            language_states,
            item=item,
            settings=settings,
            now_ts=now_ts,
            backoff_enabled=backoff_enabled,
        )


class AutomationRetryStore:
    """Persistence adapter for retry lifecycle state with injected storage IO."""

    def __init__(
        self,
        *,
        path: Path,
        version: int,
        default_state: Callable[[], Dict[str, Any]],
        normalize_path: Callable[[str], str],
        validate_item: Callable[[Any], None],
        normalize_item: Callable[[Any, str], Dict[str, Any]],
        read_json: Callable[..., Any],
        atomic_write: Callable[..., None],
        storage_error_type: Any,
        validate_state: Optional[Callable[[Any], None]] = None,
    ) -> None:
        self.path = path
        self.version = version
        self.default_state = default_state
        self.normalize_path = normalize_path
        self.validate_item = validate_item
        self.normalize_item = normalize_item
        self.read_json = read_json
        self.atomic_write = atomic_write
        self.storage_error_type = storage_error_type
        self.validate_state = validate_state

    def load(self) -> Tuple[Dict[str, Any], Optional[Exception]]:
        state = self.default_state()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            return state, None
        try:
            payload = self.read_json(self.path, store_name="automation_retry")
        except self.storage_error_type as exc:
            return state, exc
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), dict):
            return state, self.storage_error_type(
                "automation_retry", "the persisted JSON has an invalid schema", self.path
            )
        try:
            payload_version = int(payload.get("version", 1) or 1)
        except (TypeError, ValueError):
            payload_version = -1
        if payload_version > self.version or payload_version < 1:
            return state, self.storage_error_type(
                "automation_retry", "the persisted JSON uses an unsupported schema version", self.path
            )
        if self.validate_state is not None:
            try:
                self.validate_state(payload)
            except (TypeError, ValueError) as exc:
                error = self.storage_error_type(
                    "automation_retry", "the persisted JSON has an invalid schema", self.path
                )
                error.__cause__ = exc
                return self.default_state(), error
        items: Dict[str, Dict[str, Any]] = {}
        try:
            for raw_path, raw_item in payload["items"].items():
                normalized_path = self.normalize_path(str(raw_path or ""))
                if not normalized_path:
                    continue
                self.validate_item(raw_item)
                items[normalized_path] = self.normalize_item(raw_item, str(raw_path or ""))
        except (TypeError, ValueError) as exc:
            error = self.storage_error_type(
                "automation_retry", "the persisted JSON has an invalid schema", self.path
            )
            error.__cause__ = exc
            return self.default_state(), error
        state["items"] = items
        for field_name in ("retained_inventory", "pending_library_repairs"):
            payload_value = payload.get(field_name)
            if not isinstance(payload_value, dict):
                payload_value = {}
            state[field_name] = copy.deepcopy(payload_value)
        state["updated_at"] = payload.get("updated_at")
        return state, None

    def save(
        self,
        state: Dict[str, Any],
        durable_snapshot: Dict[str, Any],
        previous_error: Optional[Exception],
    ) -> Tuple[Dict[str, Any], Optional[Exception]]:
        if previous_error is not None and not getattr(previous_error, "is_write_failure", False):
            restored = copy.deepcopy(durable_snapshot)
            state.clear()
            state.update(restored)
            raise previous_error
        items_payload: Dict[str, Any] = {}
        for normalized_path, item in (state.get("items") or {}).items():
            token = self.normalize_path(str(normalized_path or ""))
            if not token:
                continue
            normalized_item = self.normalize_item(item, str(item.get("path") or ""))
            normalized_item["path"] = str(normalized_item.get("path") or "")
            items_payload[token] = normalized_item
        payload = {
            "version": self.version,
            "items": items_payload,
            "retained_inventory": copy.deepcopy(state.get("retained_inventory") or {}),
            "pending_library_repairs": copy.deepcopy(state.get("pending_library_repairs") or {}),
            "updated_at": datetime.now().isoformat(),
        }
        try:
            self.atomic_write(self.path, payload, store_name="automation_retry")
            return copy.deepcopy(state), None
        except self.storage_error_type as exc:
            restored = copy.deepcopy(durable_snapshot)
            state.clear()
            state.update(restored)
            raise exc


class AutomationRuntime:
    """Own in-process automation and manual-download lifecycle state."""

    def __init__(self) -> None:
        self.scan_status: Dict[str, Any] = {
            "running": False,
            "last_run": None,
            "last_result": None,
        }
        self.download_status: Dict[str, Any] = {
            "running": False,
            "last_run": None,
            "last_result": None,
        }
        self.automation_state: Dict[str, Any] = {
            "scan_running": False,
            "download_running": False,
            "scan_pending": False,
            "download_pending": False,
            "stop_requested": False,
        }
        self.automation_lock = threading.Lock()
        self.manual_download_state: Dict[str, Any] = {
            "running": False,
            "stop_requested": False,
            "process": None,
            "batch_id": None,
        }
        self.manual_download_lock = threading.Lock()

    def try_start(self, kind: str) -> bool:
        with self.automation_lock:
            if self.automation_state["scan_running"] or self.automation_state["download_running"]:
                return False
            key = f"{kind}_running"
            if key not in self.automation_state:
                return False
            self.automation_state[key] = True
            return True

    def finish(self, kind: str) -> None:
        with self.automation_lock:
            key = f"{kind}_running"
            if key in self.automation_state:
                self.automation_state[key] = False

    def queue_pending(self, kind: str) -> bool:
        key = f"{kind}_pending"
        with self.automation_lock:
            already_pending = bool(self.automation_state.get(key))
            if key in self.automation_state:
                self.automation_state[key] = True
            return already_pending

    def pop_pending(self, kind: str) -> bool:
        key = f"{kind}_pending"
        with self.automation_lock:
            pending = bool(self.automation_state.get(key))
            if key in self.automation_state:
                self.automation_state[key] = False
            return pending

    def is_running(self, kind: str) -> bool:
        with self.automation_lock:
            return bool(self.automation_state.get(f"{kind}_running"))

    def request_stop(self) -> None:
        with self.automation_lock:
            self.automation_state["stop_requested"] = True
            self.automation_state["scan_pending"] = False
            self.automation_state["download_pending"] = False

    def is_stop_requested(self) -> bool:
        with self.automation_lock:
            return bool(self.automation_state.get("stop_requested"))

    def clear_stop_requested(self) -> None:
        with self.automation_lock:
            self.automation_state["stop_requested"] = False

    def try_start_manual_download(self, batch_id: str) -> bool:
        with self.manual_download_lock:
            if self.manual_download_state["running"]:
                return False
            self.manual_download_state.update(
                running=True,
                stop_requested=False,
                process=None,
                batch_id=str(batch_id or "").strip() or None,
            )
            return True

    def finish_manual_download(self) -> None:
        with self.manual_download_lock:
            self.manual_download_state.update(
                running=False,
                stop_requested=False,
                process=None,
                batch_id=None,
            )

    def set_manual_download_process(self, process: Optional[Any]) -> None:
        with self.manual_download_lock:
            self.manual_download_state["process"] = process

    def is_manual_download_running(self) -> bool:
        with self.manual_download_lock:
            return bool(self.manual_download_state["running"])

    def request_manual_download_stop(self) -> bool:
        with self.manual_download_lock:
            if not self.manual_download_state["running"]:
                return False
            self.manual_download_state["stop_requested"] = True
            return True

    def is_manual_download_stop_requested(self) -> bool:
        with self.manual_download_lock:
            return bool(self.manual_download_state["stop_requested"])

    @staticmethod
    def start_worker(worker_fn: Callable[[], Any], name: str) -> threading.Thread:
        thread = threading.Thread(target=worker_fn, name=name, daemon=True)
        thread.start()
        return thread


class AutomationScheduler:
    """Own scheduler job registration while accepting a concrete scheduler adapter."""

    def __init__(self, scheduler: Any) -> None:
        self.scheduler = scheduler

    def iter_jobs(self, key: str) -> List[Any]:
        prefix = f"automation_{key}_"
        return [job for job in self.scheduler.get_jobs() if str(job.id).startswith(prefix)]

    def remove_jobs(self, key: str) -> None:
        for job in self.iter_jobs(key):
            try:
                self.scheduler.remove_job(job.id)
            except Exception:
                continue

    def register_jobs(
        self,
        *,
        key: str,
        schedule_text: str,
        worker_fn: Callable[[], Any],
        field_name: str,
    ) -> List[Dict[str, Any]]:
        entries = parse_schedule_string(schedule_text, field_name)
        for index, entry in enumerate(entries, start=1):
            job_id = f"automation_{key}_{index:02d}"
            entry_signature = canonical_schedule_entry(entry)
            existing_job = self.scheduler.get_job(job_id)
            if existing_job and str(existing_job.name or "").strip() == entry_signature:
                continue
            if entry["kind"] == "time":
                self.scheduler.add_job(
                    worker_fn,
                    "cron",
                    hour=entry["hour"],
                    minute=entry["minute"],
                    id=job_id,
                    name=entry_signature,
                    replace_existing=True,
                )
            elif entry["kind"] == "cron":
                self.scheduler.add_job(
                    worker_fn,
                    CronTrigger.from_crontab(entry["expr"]),
                    id=job_id,
                    name=entry_signature,
                    replace_existing=True,
                )
            else:
                self.scheduler.add_job(
                    worker_fn,
                    "interval",
                    minutes=max(1, int(entry["minutes"])),
                    id=job_id,
                    name=entry_signature,
                    replace_existing=True,
                )
        return entries

    def configure_key(
        self,
        *,
        key: str,
        enabled: bool,
        schedule_text: str,
        worker_fn: Callable[[], Any],
        field_name: str,
    ) -> int:
        if not enabled:
            self.remove_jobs(key)
            return 0
        entries = self.register_jobs(
            key=key,
            schedule_text=schedule_text,
            worker_fn=worker_fn,
            field_name=field_name,
        )
        expected_ids = {f"automation_{key}_{index:02d}" for index in range(1, len(entries) + 1)}
        for job in self.iter_jobs(key):
            if str(job.id) in expected_ids:
                continue
            try:
                self.scheduler.remove_job(job.id)
            except Exception:
                continue
        return len(entries)
