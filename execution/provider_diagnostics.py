"""Measured Subliminal provider calls and safe diagnostic aggregation."""

from __future__ import annotations

import json
import logging
import re
import socket
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Set
from xmlrpc.client import ProtocolError as XmlRpcProtocolError

try:
    import requests
    from requests import exceptions as requests_exceptions
except ImportError:  # pragma: no cover
    requests = None
    requests_exceptions = None

try:
    from urllib3.exceptions import NameResolutionError, ProtocolError, SSLError as Urllib3SSLError
except ImportError:  # pragma: no cover
    NameResolutionError = ()
    ProtocolError = ()
    Urllib3SSLError = ()

try:
    from subliminal.core import (
        ProviderPool, ProviderResult, ProviderResultStatus, provider_manager,
    )
    from subliminal.exceptions import (
        AuthenticationError,
        ConfigurationError,
        DiscardingError,
        DownloadLimitExceeded,
        ProviderError,
        ServiceUnavailable,
    )
    from subliminal.providers.opensubtitles import OpenSubtitlesProvider, checked as check_logout
    from subliminal.subtitle import filter_and_sort_categories
except ImportError:  # pragma: no cover
    ProviderPool = object
    provider_manager = None
    AuthenticationError = ConfigurationError = DiscardingError = DownloadLimitExceeded = ProviderError = ServiceUnavailable = Exception


if __package__:
    from .subtitle_quality import content_rejection, evaluate_candidate, prepare_encoding
else:
    from subtitle_quality import content_rejection, evaluate_candidate, prepare_encoding


DIAGNOSTICS_VERSION = 2
DNS_ERROR_MESSAGE = "DNS lookup failed. Could not resolve the provider hostname."
DIAGNOSTIC_EVENT_PREFIX = "SUBTITLEMANAGER_PROVIDER_EVENT "
ITEM_EVENT_PREFIX = "SUBTITLEMANAGER_DOWNLOAD_ITEM "
MAX_ERROR_CHARS = 220
MAX_EVENTS = 500

_URL_CREDENTIAL_RE = re.compile(r"(?P<scheme>https?://)(?P<userinfo>[^/@\s]+:[^/@\s]+@)", re.IGNORECASE)
_URL_QUERY_SECRET_RE = re.compile(
    r"(?P<prefix>[?&](?:api[_-]?key|apikey|token|access[_-]?token|password|username|auth|authorization)=)"
    r"(?P<value>[^&#\s]+)",
    re.IGNORECASE,
)
_AUTH_HEADER_RE = re.compile(r"(?i)(authorization\s*[:=]\s*)([^\r\n,;]+)")


def _bounded_text(value: Any, limit: int = MAX_ERROR_CHARS) -> str:
    text = str(value or "").replace("\x00", " ").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _provider_token(value: Any) -> str:
    return str(value or "").strip().lower()


def _is_dns_error(error: BaseException) -> bool:
    # requests wraps urllib3's MaxRetryError.reason. Other adapters chain
    # socket errors with a generic connection failure to protect credentials.
    pending = [error]
    seen = set()
    while pending:
        exc = pending.pop()
        if not isinstance(exc, BaseException) or id(exc) in seen:
            continue
        if isinstance(exc, (socket.gaierror, NameResolutionError)):
            return True
        seen.add(id(exc))
        pending.extend((exc.__cause__ or exc.__context__, getattr(exc, "reason", None)))
        pending.extend(arg for arg in exc.args if isinstance(arg, BaseException))
    return False


def classify_provider_error(error: BaseException) -> str:
    """Classify a provider exception without inspecting provider names."""
    response = getattr(error, "response", None)
    try:
        status_code = int(getattr(response, "status_code", 0) or 0)
    except (TypeError, ValueError):
        status_code = 0
    if status_code == 429 or isinstance(error, DownloadLimitExceeded):
        return "rate_limit"
    if status_code in {401, 403}:
        return "authentication"
    if status_code in {408, 504}:
        return "timeout"
    if 500 <= status_code <= 599:
        return "network"
    if isinstance(error, (AuthenticationError, ConfigurationError)):
        return "authentication"
    timeout_types = (TimeoutError, socket.timeout)
    if requests_exceptions is not None:
        timeout_types += (requests_exceptions.Timeout,)
    if isinstance(error, timeout_types):
        return "timeout"
    if _is_dns_error(error):
        return "dns"
    network_types = (ConnectionError, OSError, ServiceUnavailable, ProtocolError, Urllib3SSLError)
    if requests_exceptions is not None:
        network_types += (requests_exceptions.RequestException,)
    if isinstance(error, network_types):
        return "network"
    if isinstance(error, ProviderError):
        return "provider_error"
    return "other"


def redact_text(value: Any, secrets: Iterable[str] = ()) -> str:
    text = str(value or "")
    for secret in secrets:
        token = str(secret or "").strip()
        if token:
            text = re.sub(re.escape(token), "<redacted>", text, flags=re.IGNORECASE)
    text = _URL_CREDENTIAL_RE.sub(r"\g<scheme><redacted>@", text)
    text = _URL_QUERY_SECRET_RE.sub(r"\g<prefix><redacted>", text)
    text = _AUTH_HEADER_RE.sub(r"\g<1><redacted>", text)
    return text


def sanitize_error(
    error: BaseException,
    *,
    stage: str,
    secrets: Iterable[str] = (),
    kind: Optional[str] = None,
) -> Dict[str, str]:
    kind = kind or classify_provider_error(error)
    message = DNS_ERROR_MESSAGE if kind == "dns" else redact_text(error, secrets)
    return {
        "stage": _bounded_text(stage, 32),
        "kind": _bounded_text(kind, 32),
        "error": _bounded_text(message),
    }


class SecretRedactionFilter(logging.Filter):
    """Redact worker logs and summarize expected provider failures before stderr splits them."""

    def __init__(self, secrets: Iterable[str] = (), *, debug: bool = False) -> None:
        super().__init__()
        self.secrets = tuple(sorted({str(item).strip() for item in secrets if str(item).strip()}, key=len, reverse=True))
        self.debug = debug
        self._warnings = Counter()

    def log_repeats(self, logger: logging.Logger) -> None:
        for message, count in self._warnings.items():
            if count > 1:
                logger.warning("%s suppressed=%d", message, count - 1)
        self._warnings.clear()

    def _provider_warning(self, record: logging.LogRecord) -> Optional[str]:
        # Subliminal 2.8 passes the provider context last and omits exc_info for
        # timeouts and HTTP 5xx. Its handler runs inside the active except block.
        if record.name != "subliminal.utils" or record.funcName != "handle_exception" or not record.args:
            return None
        context = str(record.args[-1])
        if not context.startswith(("Provider ", "Discarding provider ", "Failed to download subtitle with provider ")):
            return None
        info = record.exc_info or sys.exc_info()
        error = info[1]
        if error is None:
            return None
        if self.debug:
            record.exc_info = info
            return None
        if isinstance(error, XmlRpcProtocolError):
            return f"{context}: HTTP {error.errcode}"
        kind = classify_provider_error(error)
        if kind == "network" and not isinstance(error, (
            ConnectionError, requests_exceptions.RequestException, ProtocolError, Urllib3SSLError, ServiceUnavailable,
        )):
            # The statistics classifier also groups local OSErrors under network.
            return None
        if kind not in {"dns", "timeout", "network", "rate_limit", "authentication"}:
            return None
        status = getattr(getattr(error, "response", None), "status_code", None)
        reason = f"HTTP {status}" if status else kind
        return f"{context}: {reason} ({type(error).__name__})"

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            warning = self._provider_warning(record)
            if warning:
                warning = redact_text(warning, self.secrets)
                self._warnings[warning] += 1
                record.msg, record.args = warning, ()
                record.levelno, record.levelname = logging.WARNING, "WARNING"
                record.exc_info = record.exc_text = None
                return self._warnings[warning] == 1
            dns = record.exc_info and _is_dns_error(record.exc_info[1])
            if dns:
                # requests includes the complete search URL in its exception.
                record.msg, record.args = DNS_ERROR_MESSAGE, ()
                if not self.debug:
                    record.exc_info = record.exc_text = None
                    return True
            record.msg = redact_text(record.getMessage(), self.secrets)
            record.args = ()
            if record.exc_info:
                record.exc_text = redact_text(
                    "".join(traceback.format_exception(*record.exc_info)), self.secrets
                )
                if dns:
                    record.exc_text = re.sub(r"\?\S+", "?<redacted>", record.exc_text)
                record.exc_info = None
            if record.stack_info:
                record.stack_info = redact_text(record.stack_info, self.secrets)
        except Exception:
            # Never forward a raw exception when formatting or redaction failed.
            record.msg, record.args = "Worker log unavailable after redaction failure", ()
            record.exc_info = record.exc_text = record.stack_info = None
        return True


def install_redaction_filter(secrets: Iterable[str] = (), *, debug: bool = False) -> SecretRedactionFilter:
    filter_instance = SecretRedactionFilter(secrets, debug=debug)
    for logger in (logging.getLogger(), logging.getLogger("subliminal"), logging.getLogger("subliminal.providers")):
        for handler in logger.handlers:
            handler.addFilter(filter_instance)
    return filter_instance


def configure_provider_cache() -> bool:
    """Configure Subliminal's in-memory dogpile region once per worker."""
    try:
        from subliminal.cache import region

        if region.is_configured:
            return True
        region.configure("dogpile.cache.memory")
        return True
    except Exception:
        logging.getLogger(__name__).exception("provider_cache_configuration_failed")
        raise


class ProviderDiagnosticsRecorder:
    """Worker-local recorder shared by all per-item provider pools."""

    def __init__(
        self,
        provider_names: Sequence[str] = (),
        *,
        cooldown_seconds: int = 0,
        secrets: Iterable[str] = (),
        emit_events: bool = True,
        clock: Any = time.time,
    ) -> None:
        self.cooldown_seconds = max(0, int(cooldown_seconds or 0))
        self.secrets = tuple(str(item).strip() for item in secrets if str(item).strip())
        self.emit_events = bool(emit_events)
        self.clock = clock
        self._lock = threading.Lock()
        self._cooldown_until: Dict[str, float] = {}
        self._events: list[Dict[str, Any]] = []
        self._stats: Dict[str, Dict[str, Any]] = {}
        self.media = "video"
        self.requested = []
        self.completed_searches = set()
        self.search_blocked = False
        for provider in provider_names:
            self._ensure(provider)

    def _ensure(self, provider: Any) -> Dict[str, Any]:
        token = _provider_token(provider) or "unknown"
        if token not in self._stats:
            self._stats[token] = {
                "initialize_attempts": 0, "initialize_failures": 0, "initialize_seconds": 0.0,
                "search_attempts": 0, "search_successes": 0, "search_no_matches": 0,
                "search_failures": 0, "search_seconds": 0.0, "download_attempts": 0,
                "content_downloads": 0, "download_failures": 0, "invalid_content": 0,
                "download_seconds": 0.0, "candidate_count": 0, "rejected_score": 0,
                "rejected_fps": 0, "rejection_reasons": {}, "unsupported_media": 0, "unsupported_languages": 0,
                "skipped_cooldown": 0, "saved_count": 0, "last_error": None,
                "last_error_kind": None, "last_error_stage": None, "last_outcome": None,
            }
        return self._stats[token]

    def start_item(self):
        with self._lock:
            self.completed_searches.clear()
            self.search_blocked = False

    def exhausted_languages(self, missing):
        with self._lock:
            return [] if self.search_blocked else sorted(self.completed_searches.intersection(missing))

    def _emit(self, payload: Mapping[str, Any]) -> None:
        event = {"diagnostics_version": DIAGNOSTICS_VERSION, "media": self.media,
                 "languages": self.requested, **dict(payload)}
        with self._lock:
            if event.get("outcome") in {"error", "cooldown_skip"} or event.get("reason") == "cooldown":
                self.search_blocked = True
            if event.get("stage") == "search" and event.get("outcome") == "success":
                self.completed_searches.update(event.get("languages") or [])
            self._events.append(event)
            if len(self._events) > MAX_EVENTS:
                del self._events[: len(self._events) - MAX_EVENTS]
        if self.emit_events:
            try:
                print(DIAGNOSTIC_EVENT_PREFIX + json.dumps(event, separators=(",", ":")), file=sys.stderr, flush=True)
            except Exception:
                pass

    def is_cooling_down(self, provider: Any) -> bool:
        token = _provider_token(provider)
        now = float(self.clock())
        with self._lock:
            until = float(self._cooldown_until.get(token, 0.0) or 0.0)
            if until <= now:
                return False
            stats = self._ensure(token)
            stats["skipped_cooldown"] += 1
            stats["last_outcome"] = "cooldown"
        self._emit({"provider": token, "stage": "search", "outcome": "cooldown_skip", "cooldown_until": until})
        return True

    def set_cooldown_until(self, provider: Any, cooldown_until: float) -> None:
        token = _provider_token(provider) or "unknown"
        try:
            until = float(cooldown_until or 0.0)
        except (TypeError, ValueError):
            until = 0.0
        if until <= 0:
            return
        with self._lock:
            self._ensure(token)
            self._cooldown_until[token] = max(
                float(self._cooldown_until.get(token, 0.0) or 0.0), until
            )

    def _error_payload(self, error: BaseException, stage: str) -> Dict[str, str]:
        return sanitize_error(error, stage=stage, secrets=self.secrets)

    def record_stage(
        self,
        provider: Any,
        stage: str,
        duration_seconds: float,
        *,
        error: Optional[BaseException] = None,
        error_kind: Optional[str] = None,
        candidates: int = 0,
        content_downloaded: bool = False,
        invalid_content: bool = False,
        languages=None, language_counts=None,
    ) -> None:
        token = _provider_token(provider) or "unknown"
        duration = max(0.0, float(duration_seconds or 0.0))
        error_payload: Optional[Dict[str, str]] = None
        cooldown_until = 0.0
        with self._lock:
            stats = self._ensure(token)
            attempts_key = f"{stage}_attempts"
            seconds_key = f"{stage}_seconds"
            stats[attempts_key] = int(stats.get(attempts_key, 0) or 0) + 1
            stats[seconds_key] = float(stats.get(seconds_key, 0.0) or 0.0) + duration
            if candidates:
                stats["candidate_count"] += max(0, int(candidates))
            if stage == "initialize" and error is not None:
                stats["initialize_failures"] += 1
            elif stage == "search":
                if error is None:
                    stats["search_successes"] += 1
                    if int(candidates or 0) == 0:
                        stats["search_no_matches"] += 1
                        stats["last_outcome"] = "no_matches"
                    else:
                        stats["last_outcome"] = "healthy"
                else:
                    stats["search_failures"] += 1
                    stats["last_outcome"] = "error"
            elif stage == "download":
                if error is not None:
                    stats["download_failures"] += 1
                    stats["last_outcome"] = "error"
                elif invalid_content:
                    stats["download_failures"] += 1
                    stats["invalid_content"] += 1
                    stats["last_error"] = "Invalid subtitle content"
                    stats["last_error_kind"] = "invalid_content"
                    stats["last_error_stage"] = stage
                    stats["last_outcome"] = "error"
                elif content_downloaded:
                    stats["content_downloads"] += 1
                    stats["last_outcome"] = "healthy"
            if error is not None:
                error_payload = sanitize_error(error, stage=stage, secrets=self.secrets, kind=error_kind)
                stats["last_error"] = error_payload["error"]
                stats["last_error_kind"] = error_payload["kind"]
                stats["last_error_stage"] = stage
                stats["last_outcome"] = "error"
                if error_payload["kind"] in {"rate_limit", "dns"} and self.cooldown_seconds > 0:
                    cooldown_until = max(
                        float(self._cooldown_until.get(token, 0.0) or 0.0),
                        float(self.clock()) + self.cooldown_seconds,
                    )
                    self._cooldown_until[token] = cooldown_until
        payload: Dict[str, Any] = {
            "provider": token, "stage": stage, "duration_seconds": round(duration, 6),
            "outcome": "error" if error is not None or invalid_content else "success",
        }
        if languages is not None:
            payload["languages"] = sorted(str(lang).lower() for lang in languages)
        if language_counts:
            payload["language_counts"] = dict(language_counts)
        if candidates:
            payload["candidate_count"] = max(0, int(candidates))
        if content_downloaded:
            payload["content_downloaded"] = True
        if invalid_content:
            payload["kind"] = "invalid_content"
        if error_payload:
            payload.update({"kind": error_payload["kind"], "error": error_payload["error"]})
        if cooldown_until > 0:
            payload["cooldown_until"] = cooldown_until
        self._emit(payload)

    def record_skip(self, provider: Any, reason: str, *, count: int = 1) -> None:
        token = _provider_token(provider) or "unknown"
        normalized_reason = str(reason or "").strip().lower()
        amount = max(1, int(count or 1))
        with self._lock:
            stats = self._ensure(token)
            if normalized_reason == "cooldown":
                stats["skipped_cooldown"] += amount
                stats["last_outcome"] = "cooldown"
            else:
                field = "unsupported_media" if normalized_reason == "unsupported_media" else "unsupported_languages"
                stats[field] += amount
                stats["last_outcome"] = "unsupported"
        self._emit({"provider": token, "stage": "search", "outcome": "skipped", "reason": normalized_reason, "count": amount})

    def record_selection(self, counts):
        for (provider, language), values in counts.items():
            eligible = values.pop("eligible", 0)
            if eligible:
                self._emit({"provider": provider, "languages": [language], "stage": "selection",
                            "outcome": "eligible", "eligible": eligible})
            if values:
                self.record_rejections({provider: values}, language=language)

    def record_rejections(self, provider_counts: Mapping[str, Mapping[str, int]], *, language=None) -> None:
        for provider, counts in provider_counts.items():
            token = _provider_token(provider) or "unknown"
            reasons = {k: int(v) for k, v in counts.items() if int(v) > 0}
            if not reasons:
                continue
            with self._lock:
                stats = self._ensure(token)
                stats["rejected_score"] += reasons.get("score", 0)
                stats["rejected_fps"] += reasons.get("fps", 0)
                totals = stats["rejection_reasons"].copy()
                for reason, count in reasons.items():
                    totals[reason] = totals.get(reason, 0) + count
                stats["rejection_reasons"] = totals
            self._emit({"provider": token, "stage": "selection", "outcome": "rejected",
                        "languages": [language] if language else self.requested,
                        "score": reasons.get("score", 0), "fps": reasons.get("fps", 0), "reasons": reasons})

    def record_saved(self, provider: Any, count: int = 1) -> None:
        token = _provider_token(provider) or "unknown"
        saved = max(0, int(count or 0))
        if saved <= 0:
            return
        with self._lock:
            self._ensure(token)["saved_count"] += saved
        self._emit({"provider": token, "stage": "save", "outcome": "saved", "count": saved})

    def events(self) -> list[Dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._events]

    def _events_for_provider(self, token: str) -> list[Dict[str, Any]]:
        return [event for event in self._events if event.get("provider") == token]

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            raw = {token: dict(stats) for token, stats in self._stats.items()}
            cooldowns = dict(self._cooldown_until)
            events = [dict(item) for item in self._events]
        provider_summary: Dict[str, Dict[str, int]] = {}
        timing_summary: Dict[str, Dict[str, Any]] = {}
        diagnostics: Dict[str, Dict[str, Any]] = {}
        for token, stats in raw.items():
            init_failures = int(stats.get("initialize_failures", 0) or 0)
            search_attempts = int(stats.get("search_attempts", 0) or 0)
            search_successes = int(stats.get("search_successes", 0) or 0)
            search_failures = int(stats.get("search_failures", 0) or 0)
            download_failures = int(stats.get("download_failures", 0) or 0)
            attempted = search_attempts + init_failures
            failed = init_failures + search_failures + download_failures
            no_result = int(stats.get("search_no_matches", 0) or 0)
            provider_events = [event for event in events if event.get("provider") == token]
            timed_out = sum(1 for event in provider_events if event.get("kind") == "timeout")
            provider_summary[token] = {
                "attempted": attempted,
                "downloaded": int(stats.get("saved_count", 0) or 0),
                "failed": failed,
                "no_result": no_result,
                "successful": search_successes,
                "content_downloaded": int(stats.get("content_downloads", 0) or 0),
                "rate_limited": sum(1 for event in provider_events if event.get("kind") == "rate_limit"),
                "skipped_cooldown": int(stats.get("skipped_cooldown", 0) or 0),
            }
            init_seconds = float(stats.get("initialize_seconds", 0.0) or 0.0)
            search_seconds = float(stats.get("search_seconds", 0.0) or 0.0)
            download_seconds = float(stats.get("download_seconds", 0.0) or 0.0)
            # Keep the compatibility average tied to provider attempts. Download
            # time remains visible by stage but is not another denominator sample.
            timing_sample_count = attempted
            total_seconds = init_seconds + search_seconds + download_seconds
            timing_summary[token] = {
                "attempted": attempted,
                "timed_out": timed_out,
                "total_seconds": round(total_seconds, 3),
                "avg_seconds": round(total_seconds / timing_sample_count, 3) if timing_sample_count else 0.0,
                "timing_sample_count": timing_sample_count,
                "stage_seconds": {
                    "initialize": round(init_seconds, 3),
                    "search": round(search_seconds, 3),
                    "download": round(download_seconds, 3),
                },
            }
            diagnostics[token] = {
                **stats,
                "cooldown_until": float(cooldowns.get(token, 0.0) or 0.0),
                "attempted": attempted,
                "successful": search_successes,
                "failed": failed,
                "no_matches": no_result,
                "downloaded": int(stats.get("saved_count", 0) or 0),
                "timed_out": timed_out,
                "last_outcome": stats.get("last_outcome"),
            }
        return {
            "diagnostics_version": DIAGNOSTICS_VERSION,
            "provider_summary": provider_summary,
            "provider_timing_summary": timing_summary,
            "provider_diagnostics": diagnostics,
            "provider_events": events,
        }


class _MeasuredProvider:
    """Small delegate that measures actual provider method calls."""

    def __init__(self, provider: Any, name: str, recorder: ProviderDiagnosticsRecorder) -> None:
        self._provider = provider
        self._name = name
        self._recorder = recorder

    def __getattr__(self, name: str) -> Any:
        return getattr(self._provider, name)

    def terminate(self) -> None:
        provider = self._provider
        if not isinstance(provider, OpenSubtitlesProvider):
            return provider.terminate()

        # Subliminal 2.8.0 calls ServerProxy.close(), a remote XML-RPC method.
        # The context manager closes the local transport, including on logout failure.
        try:
            with provider.server as server:
                check_logout(server.LogOut(provider.token))
        finally:
            provider.token = None

    def list_subtitles(self, video: Any, languages: Set[Any]) -> Any:
        started = time.monotonic()
        try:
            subtitles = self._provider.list_subtitles(video, languages)
            self._recorder.record_stage(
                self._name, "search", time.monotonic() - started, candidates=len(subtitles or []),
                languages=languages, language_counts=Counter(str(getattr(s, "language", "und")).lower() for s in subtitles or []),
            )
            return subtitles
        except Exception as exc:
            self._recorder.record_stage(self._name, "search", time.monotonic() - started, error=exc, languages=languages)
            raise

    def download_subtitle(self, subtitle: Any) -> Any:
        started = time.monotonic()
        try:
            result = self._provider.download_subtitle(subtitle)
            try:
                prepare_encoding(subtitle)
                valid = bool(subtitle.is_valid())
            except Exception:
                valid = False
            self._recorder.record_stage(
                self._name,
                "download",
                time.monotonic() - started,
                content_downloaded=valid,
                invalid_content=not valid, languages=[getattr(subtitle, "language", "und")],
            )
            return result
        except Exception as exc:
            self._recorder.record_stage(self._name, "download", time.monotonic() - started, error=exc, languages=[getattr(subtitle, "language", "und")])
            raise


class DiagnosticProviderPool(ProviderPool):
    """ProviderPool subclass preserving Subliminal's exception handling."""

    def __init__(
        self,
        *args: Any,
        diagnostic_recorder: Optional[ProviderDiagnosticsRecorder] = None,
        recorder: Optional[ProviderDiagnosticsRecorder] = None,
        language_policies=None,
        blocked_fingerprints=None,
        recovery_targets=None,
        selected_candidate=None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.diagnostic_recorder = diagnostic_recorder or recorder or ProviderDiagnosticsRecorder(self.providers)
        self.language_policies = language_policies
        self.blocked_fingerprints = blocked_fingerprints
        self.recovery_targets = recovery_targets or {}
        self.selected_candidate = tuple(selected_candidate) if selected_candidate is not None else None

    def __getitem__(self, name: str) -> Any:
        token = _provider_token(name)
        existing = self.initialized_providers.get(name)
        if isinstance(existing, _MeasuredProvider):
            return existing
        started = time.monotonic()
        try:
            provider = super().__getitem__(name)
        except Exception as exc:
            self.diagnostic_recorder.record_stage(token, "initialize", time.monotonic() - started, error=exc)
            raise
        self.diagnostic_recorder.record_stage(token, "initialize", time.monotonic() - started)
        measured = _MeasuredProvider(provider, token, self.diagnostic_recorder)
        # ProviderPool also retrieves the instance from here for termination.
        self.initialized_providers[name] = measured
        return measured

    def list_subtitles_provider(self, provider: str, video: Any, languages: Set[Any]) -> ProviderResult:
        token = _provider_token(provider)
        requested_languages = set(languages)
        self.diagnostic_recorder.media = "episode" if getattr(video, "series", None) else "movie"
        self.diagnostic_recorder.requested = sorted(str(lang).lower() for lang in languages)
        if self.diagnostic_recorder.is_cooling_down(token):
            # Already counted as a cooldown skip, not a second provider failure.
            return ProviderResult(token, video, requested_languages)
        try:
            plugin = provider_manager[token].plugin
            if not plugin.check(video):
                self.diagnostic_recorder.record_skip(token, "unsupported_media")
                return ProviderResult(token, video, requested_languages, status=ProviderResultStatus.UNSUPPORTED_VIDEO)
            provider_languages = set(plugin.check_languages(requested_languages) or set())
            unsupported = len(requested_languages - provider_languages)
            if unsupported:
                self.diagnostic_recorder.record_skip(token, "unsupported_languages", count=unsupported)
            if not provider_languages:
                return ProviderResult(token, video, requested_languages, status=ProviderResultStatus.UNSUPPORTED_LANGUAGES)
            return super().list_subtitles_provider(token, video, provider_languages)
        except DiscardingError:
            return ProviderResult(token, video, requested_languages, status=ProviderResultStatus.OUTAGE)
        except Exception:
            return ProviderResult(token, video, requested_languages, status=ProviderResultStatus.FAILURE)

    def download_best_subtitles(
        self, subtitles: Sequence[Any], video: Any, languages: Set[Any], **kwargs: Any
    ) -> list[Any]:
        categories = kwargs.get("subtitle_categories") or ""
        ignored = kwargs.get("ignore_subtitles") or ()
        decisions = defaultdict(Counter)
        ranked = []
        for subtitle in filter_and_sort_categories(subtitles or [], categories):
            provider = _provider_token(subtitle.provider_name)
            if subtitle.id in ignored:
                continue
            if self.selected_candidate is not None and (provider, str(subtitle.id)) != self.selected_candidate:
                continue
            result = evaluate_candidate(
                subtitle, video, languages, min_score=kwargs.get("min_score", 0),
                skip_wrong_fps=kwargs.get("skip_wrong_fps", False),
                compute_score=kwargs.get("compute_score"), language_policies=self.language_policies,
                allow_forced="fo" in categories.split(","),
            )
            decisions[provider, str(subtitle.language).lower()][result.reason or "eligible"] += 1
            if not result.reason:
                ranked.append((result.score_raw, result.preference, subtitle))
        self.diagnostic_recorder.record_selection(decisions)

        # Keep Subliminal's provider error handling and stable score ordering.
        # A bad download never satisfies a language or prevents fallback.
        downloaded = []
        remaining = set(languages)
        for _, _, subtitle in sorted(ranked, key=lambda row: row[:2], reverse=True):
            if subtitle.language not in remaining or self.diagnostic_recorder.is_cooling_down(subtitle.provider_name):
                continue
            try:
                success = self.download_subtitle(subtitle)
            except Exception:
                # A provider's is_valid() can raise after the measured download.
                success = False
            if not success:
                continue
            reason = content_rejection(subtitle, video, self.blocked_fingerprints)
            target = self.recovery_targets.get(str(subtitle.language).lower())
            if not reason and target and Path(target["path"]).suffix.lower() != Path(subtitle.get_path(video)).suffix.lower():
                reason = "replacement_format"
            if reason:
                self.diagnostic_recorder.record_rejections({subtitle.provider_name: {reason: 1}},
                                                           language=str(subtitle.language).lower())
                continue
            downloaded.append(subtitle)
            remaining.remove(subtitle.language)
            if not remaining or kwargs.get("only_one"):
                break
        return downloaded


def parse_diagnostic_event(line: Any) -> Optional[Dict[str, Any]]:
    text = str(line or "").strip()
    if not text.startswith(DIAGNOSTIC_EVENT_PREFIX):
        return None
    try:
        payload = json.loads(text[len(DIAGNOSTIC_EVENT_PREFIX):])
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def summarize_download_items(results):
    successful = sum(1 for item in results if item.get("success"))
    return {
        "results": results,
        "processed": len(results),
        "successful": successful,
        "failed": len(results) - successful,
        "partial": sum(item.get("status") == "partial" for item in results),
        "conflict_count": sum(int(item.get("conflict_count") or 0) for item in results),
        "conflicted_target_paths": sorted({
            str(path).strip() for item in results
            for path in item.get("conflicted_target_paths") or [] if str(path).strip()
        }),
    }


def run_download_with_progress(config, run_worker, observed_events, stop_requested):
    """Keep one warm worker until an item expires. Resume after its last flushed row."""
    paths = config["paths"]
    if config.get("max_items"):
        paths = paths[:config["max_items"]]
    timeout = int(config.get("download_item_timeout_seconds") or 0)
    rows = []
    active = None

    def observe(line):
        nonlocal active
        if not line.startswith(ITEM_EVENT_PREFIX):
            return
        try:
            index, row = json.loads(line[len(ITEM_EVENT_PREFIX):])
        except ValueError:
            return  # Termination can interrupt a pipe write.
        if index != len(rows) or index >= len(paths):
            return
        if row is None:
            active = (index, time.monotonic() + timeout)
        elif isinstance(row, dict) and row.get("path") == paths[index]:
            active = None
            rows.append(row)

    def expired_item():
        current = active
        if current and time.monotonic() >= current[1]:
            return current[0]
        return None

    started = time.monotonic()
    payload = dict(config, stream_items=True)
    while True:
        result = run_worker(payload, on_stdout_line=observe, expired_item=expired_item if timeout > 0 else None)
        expired = result.get("expired_index")
        if expired is None:
            if not payload.get("resume_from") and (not rows or not (result.get("cancelled") or result.get("error"))):
                return result
            break
        active = None
        # A completion already in the pipe wins a race with termination.
        if expired == len(rows):
            languages = config.get("languages") or ["en"]
            rows.append({
                "path": paths[expired], "status": "timeout", "success": False,
                "error": f"Download timed out after {timeout} seconds",
                "total_seconds": timeout, "requested_languages": languages, "missing_languages": languages,
            })
        if stop_requested():
            result = {"cancelled": True}
            break
        if len(rows) >= len(paths):
            result = {}
            break
        payload["resume_from"] = len(rows)
        payload["provider_cooldowns"] = {
            event["provider"]: event["cooldown_until"]
            for event in observed_events if event.get("provider") and event.get("cooldown_until")
        }

    # The final worker's summary covers only the suffix. Replay all measured
    # events in the caller, without attributing an item timeout to a provider.
    return {
        "success": not (result.get("error") or result.get("cancelled")),
        **{key: result[key] for key in ("error", "cancelled") if result.get(key)},
        **summarize_download_items(rows),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "timed_out_count": sum(row.get("status") == "timeout" for row in rows)
        + sum(event.get("kind") == "timeout" for event in observed_events),
    }


def diagnostics_from_events(events: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Aggregate observed stderr events after a worker timeout/cancellation."""
    recorder = ProviderDiagnosticsRecorder(emit_events=False)
    for event in events or []:
        if not isinstance(event, Mapping):
            continue
        provider = _provider_token(event.get("provider"))
        stage = str(event.get("stage") or "").strip().lower()
        if not provider or not stage:
            continue
        outcome = str(event.get("outcome") or "").strip().lower()
        if outcome == "cooldown_skip":
            recorder.record_skip(provider, "cooldown")
        elif outcome == "skipped":
            recorder.record_skip(provider, str(event.get("reason") or "unsupported_languages"), count=event.get("count", 1))
        elif outcome == "error":
            event_kind = str(event.get("kind") or "").strip().lower() or None
            duration = float(event.get("duration_seconds", 0.0) or 0.0)
            if event_kind == "invalid_content":
                recorder.record_stage(provider, stage, duration, invalid_content=True)
            else:
                error = RuntimeError(str(event.get("error") or event_kind or "provider error"))
                recorder.record_stage(provider, stage, duration, error=error, error_kind=event_kind)
        elif stage == "save":
            recorder.record_saved(provider, int(event.get("count", 0) or 0))
        elif stage == "selection":
            recorder.record_rejections(
                {provider: event.get("reasons") or {"score": event.get("score", 0), "fps": event.get("fps", 0)}}
            )
        else:
            recorder.record_stage(
                provider,
                stage,
                float(event.get("duration_seconds", 0.0) or 0.0),
                candidates=int(event.get("candidate_count", 0) or 0),
                content_downloaded=bool(event.get("content_downloaded")),
            )
    summary = recorder.summary()
    for event in events or []:
        if not isinstance(event, Mapping):
            continue
        provider = _provider_token(event.get("provider"))
        if not provider:
            continue
        try:
            cooldown_until = float(event.get("cooldown_until", 0.0) or 0.0)
        except (TypeError, ValueError):
            cooldown_until = 0.0
        if cooldown_until <= 0:
            continue
        details = summary["provider_diagnostics"].get(provider)
        if isinstance(details, dict):
            details["cooldown_until"] = max(float(details.get("cooldown_until", 0.0) or 0.0), cooldown_until)
    return summary
