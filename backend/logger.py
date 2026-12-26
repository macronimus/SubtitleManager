import atexit
import base64
import json
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from contextlib import ExitStack, nullcontext
from datetime import datetime
from logging.handlers import MemoryHandler, QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional, Sequence, Set, Tuple

LOG_LEVEL_ACTIVITY = 25
logging.addLevelName(LOG_LEVEL_ACTIVITY, "ACTIVITY")

LOG_LEVEL_MAP = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "ACTIVITY": LOG_LEVEL_ACTIVITY,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}
LOG_LINE_PATTERN = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d+)\s+\[(?P<level>[A-Z]+)\]\s+\[(?P<source>[^\]]+)\]\s*(?P<message>.*)$"
)
LEGACY_LOG_LINE_PATTERN = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d+)\s+\[(?P<level>[A-Z]+)\]\s*(?P<message>.*)$"
)


class TimedMemoryHandler(MemoryHandler):
    """Memory buffer with optional periodic flush and conditional level-based flush."""

    def __init__(
        self,
        capacity: int,
        flush_interval_seconds: float,
        target: RotatingFileHandler,
        level_flush_enabled: bool,
    ):
        flush_level = logging.WARNING if level_flush_enabled else logging.CRITICAL + 1
        super().__init__(capacity=max(1, int(capacity)), flushLevel=flush_level, target=target)
        self.flush_interval_seconds = max(0.0, float(flush_interval_seconds))
        self._last_flush = time.monotonic()

    def shouldFlush(self, record: logging.LogRecord) -> bool:  # noqa: N802
        if super().shouldFlush(record):
            return True
        if self.flush_interval_seconds <= 0:
            return False
        return (time.monotonic() - self._last_flush) >= self.flush_interval_seconds

    def flush(self) -> None:
        super().flush()
        self._last_flush = time.monotonic()


class InMemoryLogHandler(logging.Handler):
    """Capture log records into a structured in-memory ring buffer for realtime UI reads."""

    def __init__(self, owner: "SubtitleManagerLogger"):
        super().__init__(level=logging.DEBUG)
        self._owner = owner

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._owner._append_memory_record(record)
        except Exception:
            self.handleError(record)


class DomainLoggerProxy:
    def __init__(self, owner: "SubtitleManagerLogger", domain: str):
        self._owner = owner
        self._domain = (domain or "app").strip().lower()

    def debug(self, message: str) -> None:
        self._owner.log(logging.DEBUG, message, self._domain)

    def info(self, message: str) -> None:
        self._owner.log(logging.INFO, message, self._domain)

    def activity(self, message: str) -> None:
        self._owner.log(LOG_LEVEL_ACTIVITY, message, self._domain)

    def warning(self, message: str) -> None:
        self._owner.log(logging.WARNING, message, self._domain)

    def error(self, message: str) -> None:
        self._owner.log(logging.ERROR, message, self._domain)


class SubtitleManagerLogger:
    def __init__(self, log_dir: Optional[str] = None, log_file: str = "app.log"):
        self.log_dir = Path(log_dir or os.environ.get("LOGS_DIR", "logs"))
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / log_file
        self._base_name = "subtitlemanager"
        self._parent_logger = logging.getLogger(self._base_name)

        self._queue: Optional[queue.Queue] = None
        self._listener: Optional[QueueListener] = None
        self._buffer_handler: Optional[TimedMemoryHandler] = None
        self._file_handler: Optional[RotatingFileHandler] = None
        self._console_handler: Optional[logging.Handler] = None
        self._queue_handler: Optional[QueueHandler] = None
        self._memory_handler: Optional[InMemoryLogHandler] = None
        self._backup_count = 5
        self._memory_capacity = 5000
        self._memory_entries: Deque[Dict[str, Any]] = deque(maxlen=self._memory_capacity)
        self._memory_lock = threading.Lock()
        self._memory_seq = 0
        self._tail_cache = None
        self._log_file_stats_cache: Dict[str, Dict[str, Any]] = {}

        self.configure()
        atexit.register(self.shutdown)

    def _normalize_level(self, level: str) -> int:
        return LOG_LEVEL_MAP.get(str(level or "INFO").strip().upper(), logging.INFO)

    def configure(
        self,
        *,
        level: str = "INFO",
        max_file_mb: int = 5,
        backup_count: int = 5,
        flush_interval_seconds: int = 0,
        buffer_capacity: int = 1000,
    ) -> None:
        self.shutdown()

        self.log_dir.mkdir(parents=True, exist_ok=True)
        level_no = self._normalize_level(level)
        max_bytes = max(1, int(max_file_mb)) * 1024 * 1024
        self._backup_count = max(1, int(backup_count))
        configured_interval = max(0, int(flush_interval_seconds))

        auto_interval_seconds = 1
        effective_interval = auto_interval_seconds if configured_interval == 0 else configured_interval
        immediate_warning_error_flush = configured_interval == 0

        formatter = logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
        self._file_handler = RotatingFileHandler(
            self.log_path,
            maxBytes=max_bytes,
            backupCount=max(0, self._backup_count - 1),
            encoding="utf-8",
        )
        self._file_handler.setLevel(logging.DEBUG)
        self._file_handler.setFormatter(formatter)

        self._buffer_handler = TimedMemoryHandler(
            capacity=max(1, int(buffer_capacity)),
            flush_interval_seconds=effective_interval,
            target=self._file_handler,
            level_flush_enabled=immediate_warning_error_flush,
        )
        self._buffer_handler.setLevel(logging.DEBUG)

        self._console_handler = logging.StreamHandler()
        self._console_handler.setLevel(level_no)
        self._console_handler.setFormatter(formatter)

        self._queue = queue.Queue(-1)
        self._queue_handler = QueueHandler(self._queue)
        self._queue_handler.setLevel(logging.DEBUG)
        self._memory_handler = InMemoryLogHandler(self)
        self._memory_handler.setLevel(logging.DEBUG)

        self._parent_logger.handlers.clear()
        self._parent_logger.setLevel(level_no)
        self._parent_logger.propagate = False
        self._parent_logger.addHandler(self._queue_handler)

        self._listener = QueueListener(
            self._queue,
            self._console_handler,
            self._buffer_handler,
            self._memory_handler,
            respect_handler_level=True,
        )
        self._listener.start()

        self.debug(
            f"Logger configured level={logging.getLevelName(level_no)} max_file_mb={max_file_mb} "
            f"backup_count={self._backup_count} flush_interval_seconds={configured_interval} "
            f"buffer_capacity={buffer_capacity}",
            domain="app",
        )
        self.debug(f"In-memory log buffer enabled capacity={self._memory_capacity}", domain="app")

    def configure_from_settings(self, settings: object) -> None:
        self.configure(
            level=getattr(settings, "log_level", "INFO"),
            max_file_mb=getattr(settings, "log_max_file_mb", 5),
            backup_count=getattr(settings, "log_backup_count", 5),
            flush_interval_seconds=getattr(settings, "log_flush_interval_seconds", 0),
            buffer_capacity=1000,
        )

    def shutdown(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

        if self._parent_logger.handlers:
            for handler in list(self._parent_logger.handlers):
                self._parent_logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:
                    pass

        if self._buffer_handler is not None:
            try:
                self._buffer_handler.flush()
            except Exception:
                pass
            try:
                self._buffer_handler.close()
            except Exception:
                pass
            self._buffer_handler = None

        if self._file_handler is not None:
            try:
                self._file_handler.close()
            except Exception:
                pass
            self._file_handler = None

        self._queue_handler = None
        self._console_handler = None
        if self._memory_handler is not None:
            try:
                self._memory_handler.close()
            except Exception:
                pass
            self._memory_handler = None
        self._queue = None

    def for_domain(self, domain: str) -> DomainLoggerProxy:
        return DomainLoggerProxy(self, domain)

    def log(self, level: int, message: str, domain: str = "app") -> None:
        domain_name = (domain or "app").strip().lower()
        logging.getLogger(f"{self._base_name}.{domain_name}").log(level, message)

    def debug(self, message: str, domain: str = "app") -> None:
        self.log(logging.DEBUG, message, domain)

    def info(self, message: str, domain: str = "app") -> None:
        self.log(logging.INFO, message, domain)

    def activity(self, message: str, domain: str = "app") -> None:
        self.log(LOG_LEVEL_ACTIVITY, message, domain)

    def warning(self, message: str, domain: str = "app") -> None:
        self.log(logging.WARNING, message, domain)

    def error(self, message: str, domain: str = "app") -> None:
        self.log(logging.ERROR, message, domain)

    def _parse_log_line(self, line: str) -> Optional[Dict[str, str]]:
        raw = str(line or "").strip()
        if not raw:
            return None

        match = LOG_LINE_PATTERN.match(raw)
        if match:
            source = match.group("source").strip()
            domain = source.split(".", 1)[1] if "." in source else source
            domain = domain.split(".")[0].strip().lower() or "app"
            return {
                "timestamp": match.group("timestamp"),
                "level": match.group("level").strip().upper(),
                "domain": domain,
                "source": source,
                "message": match.group("message").strip(),
            }

        legacy = LEGACY_LOG_LINE_PATTERN.match(raw)
        if legacy:
            return {
                "timestamp": legacy.group("timestamp"),
                "level": legacy.group("level").strip().upper(),
                "domain": "app",
                "source": "subtitlemanager.app",
                "message": legacy.group("message").strip(),
            }

        return {
            "timestamp": "",
            "level": "INFO",
            "domain": "app",
            "source": "subtitlemanager.app",
            "message": raw,
        }

    def _list_log_files(self, include_rotated: bool) -> List[Path]:
        files: List[Path] = []
        if include_rotated:
            for idx in range(max(0, self._backup_count - 1), 0, -1):
                rotated = Path(f"{self.log_path}.{idx}")
                if rotated.exists():
                    files.append(rotated)
        if self.log_path.exists():
            files.append(self.log_path)
        return files

    def iter_log_download(self) -> Iterator[bytes]:
        """Stream retained files oldest first, followed by records awaiting a flush."""
        with ExitStack() as stack:
            buffer = self._buffer_handler
            # Snapshot handles and sizes before a flush can append or rotate files.
            # Release the handler lock before sending any bytes to a slow client.
            with buffer.lock if buffer else nullcontext():
                files = []
                for path in self._list_log_files(include_rotated=True):
                    if path.is_symlink() or not path.is_file():
                        continue
                    handle = stack.enter_context(path.open("rb"))
                    files.append((handle, os.fstat(handle.fileno()).st_size))
                pending = list(buffer.buffer) if buffer else []
                formatter = self._file_handler

            for handle, remaining in files:
                while remaining:
                    chunk = handle.read(min(remaining, 64 * 1024))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
                    if not remaining and not chunk.endswith(b"\n"):
                        yield b"\n"
            if formatter:
                for record in pending:
                    yield (formatter.format(record) + "\n").encode("utf-8")

    def _extract_domain_from_source(self, source: str) -> str:
        source_value = str(source or "").strip()
        if not source_value:
            return "app"
        domain = source_value.split(".", 1)[1] if "." in source_value else source_value
        domain = domain.split(".")[0].strip().lower()
        return domain or "app"

    def _format_record_timestamp(self, created: float) -> str:
        return datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]

    def _append_memory_record(self, record: logging.LogRecord) -> None:
        source = str(getattr(record, "name", "") or "").strip() or f"{self._base_name}.app"
        level = str(getattr(record, "levelname", "INFO") or "INFO").strip().upper() or "INFO"
        message = str(record.getMessage() or "").strip()
        created = float(getattr(record, "created", time.time()) or time.time())

        entry: Dict[str, Any] = {
            "timestamp": self._format_record_timestamp(created),
            "level": level,
            "domain": self._extract_domain_from_source(source),
            "source": source,
            "message": message,
        }
        with self._memory_lock:
            self._memory_seq += 1
            entry["seq"] = self._memory_seq
            self._memory_entries.append(entry)

    def _snapshot_memory_entries(self) -> List[Dict[str, Any]]:
        with self._memory_lock:
            return [dict(entry) for entry in self._memory_entries]

    def _newest_lines(self, handle: Any, end: int) -> Iterator[str]:
        # Split bytes before decoding so UTF-8 characters may cross block boundaries.
        carry = b""
        while end:
            start = max(0, end - 65536)
            handle.seek(start)
            lines = (handle.read(end - start) + carry).split(b"\n")
            carry = lines.pop(0)
            for line in reversed(lines):
                yield line.decode("utf-8", errors="replace")
            end = start
        if carry:
            yield carry.decode("utf-8", errors="replace")

    def _recent_entries(
        self, limit: int, min_level: int, domains: Set[str], activity_only: bool,
    ) -> Tuple[List[Dict[str, Any]], str]:
        """Cache one filtered tail. Rare filters may need the whole current file."""
        entries = []
        oldest = ""
        try:
            stat = self.log_path.stat()
            key = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
                   limit, min_level, frozenset(domains), activity_only)
            cached = self._tail_cache
            if cached and cached[0] == key:
                return cached[1], cached[2]

            seen = set()
            with self.log_path.open("rb") as handle:
                for line in self._newest_lines(handle, stat.st_size):
                    entry = self._parse_log_line(line)
                    if not entry:
                        continue
                    oldest = entry["timestamp"] or oldest
                    if not self._entry_matches_filters(entry, min_level, domains, activity_only):
                        continue
                    identity = self._entry_dedupe_key(entry)
                    if identity in seen:
                        continue
                    seen.add(identity)
                    entries.append(entry)
                    if len(entries) >= limit:
                        break
            entries.reverse()
            self._tail_cache = (key, entries, oldest)
            return entries, oldest
        except FileNotFoundError:
            self._tail_cache = None
        except OSError as exc:
            self.error(f"Error reading logs from {self.log_path}: {exc}", domain="storage")
        return [], ""

    def _read_log_entries_from_files(self, include_rotated: bool) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        for path in self._list_log_files(include_rotated):
            entries.extend(self._read_log_entries_from_path(path))
        return entries

    def _read_log_entries_from_path(self, path: Path) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    parsed = self._parse_log_line(line)
                    if not parsed:
                        continue
                    entries.append(parsed)
        except Exception as exc:
            self.error(f"Error reading logs from {path}: {exc}", domain="storage")
        return entries

    def _read_log_entries_for_paths(self, paths: Sequence[Path]) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        for path in paths:
            try:
                entries.extend(self._read_log_entries_from_path(path))
            except Exception:
                continue
        return entries

    def _entry_matches_filters(
        self,
        entry: Dict[str, Any],
        min_level: int,
        domain_filter_set: Set[str],
        activity_only: bool = False,
    ) -> bool:
        entry_level = str(entry.get("level", "INFO")).strip().upper()
        level_no = LOG_LEVEL_MAP.get(entry_level, logging.INFO)
        if activity_only:
            if entry_level != "ACTIVITY":
                return False
        elif level_no < min_level:
            return False
        if domain_filter_set and str(entry.get("domain", "")).strip().lower() not in domain_filter_set:
            return False
        return True

    def _entry_dedupe_key(self, entry: Dict[str, Any]) -> Tuple[str, str, str, str]:
        return (
            str(entry.get("timestamp", "")),
            str(entry.get("level", "")),
            str(entry.get("source", "")),
            str(entry.get("message", "")),
        )

    def _should_replace_dedupe_entry(self, existing: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
        existing_seq = existing.get("seq")
        candidate_seq = candidate.get("seq")
        if existing_seq is None and candidate_seq is not None:
            return True
        if existing_seq is not None and candidate_seq is not None:
            try:
                return int(candidate_seq) > int(existing_seq)
            except Exception:
                return False
        return False

    def _merge_entries_with_memory_preference(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by_key: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
        order: List[Tuple[str, str, str, str]] = []
        for entry in entries:
            key = self._entry_dedupe_key(entry)
            if key not in by_key:
                by_key[key] = entry
                order.append(key)
                continue
            if self._should_replace_dedupe_entry(by_key[key], entry):
                by_key[key] = entry
        return [by_key[key] for key in order]

    def _scope_memory_entries_for_current_window(
        self,
        file_entries: Sequence[Dict[str, Any]],
        memory_entries: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        lower_bound_timestamp = ""
        for entry in file_entries:
            timestamp = str(entry.get("timestamp", "")).strip()
            if timestamp:
                lower_bound_timestamp = timestamp
                break

        if not lower_bound_timestamp:
            return [dict(entry) for entry in memory_entries]

        scoped: List[Dict[str, Any]] = []
        for entry in memory_entries:
            timestamp = str(entry.get("timestamp", "")).strip()
            if not timestamp or timestamp >= lower_bound_timestamp:
                scoped.append(dict(entry))
        return scoped

    def _to_public_entry(self, entry: Dict[str, Any]) -> Dict[str, str]:
        # File and buffer timestamps use server local time. Keep their raw
        # values for matching, but send an explicit offset to browsers.
        result = {
            "timestamp": str(entry.get("timestamp", "")),
            "level": str(entry.get("level", "INFO")),
            "domain": str(entry.get("domain", "app")),
            "source": str(entry.get("source", "subtitlemanager.app")),
            "message": str(entry.get("message", "")),
        }
        if result["timestamp"]:
            try:
                local_time = datetime.fromisoformat(result["timestamp"]).astimezone()
                result["timestamp_iso"] = local_time.isoformat(timespec="milliseconds")
            except ValueError:
                pass  # Preserve malformed historical timestamps for inspection.
        return result

    def _filter_entries(
        self,
        entries: Sequence[Dict[str, Any]],
        min_level: int,
        domain_filter_set: Set[str],
        activity_only: bool,
    ) -> List[Dict[str, Any]]:
        return [
            entry for entry in entries
            if self._entry_matches_filters(entry, min_level, domain_filter_set, activity_only=activity_only)
        ]

    def tokenize_query_string(self, query: Optional[str]) -> List[str]:
        normalized = str(query or "").strip().lower()
        if not normalized:
            return []

        tokens: List[str] = []

        def _collect_phrase(match: re.Match[str]) -> str:
            phrase = str(match.group(1) or "").strip()
            if phrase:
                tokens.append(phrase)
            return " "

        remaining = re.sub(r'"([^"]+)"', _collect_phrase, normalized)
        for item in remaining.replace('"', ' ').split():
            token = str(item or "").strip()
            if token:
                tokens.append(token)
        return tokens

    def _entry_matches_query(self, entry: Dict[str, Any], query_tokens: Sequence[str]) -> bool:
        if not query_tokens:
            return True
        message = str(entry.get("message", "")).lower()
        domain = str(entry.get("domain", "")).lower()
        level = str(entry.get("level", "")).lower()
        searchable_text = f"{message} {domain} {level}"
        return all(str(token or "").lower() in searchable_text for token in query_tokens)

    def _get_log_file_id(self, path: Path) -> str:
        return path.name

    def _resolve_log_file_paths(self, file_ids: Optional[Sequence[str]]) -> List[Path]:
        available_paths = self._list_log_files(include_rotated=True)
        if not file_ids:
            current = next((path for path in available_paths if path == self.log_path), None)
            return [current] if current else []

        requested_ids = {
            str(file_id or "").strip()
            for file_id in file_ids
            if str(file_id or "").strip()
        }
        return [
            path for path in available_paths
            if self._get_log_file_id(path) in requested_ids
        ]

    def _encode_history_cursor(self, offset: int) -> Optional[str]:
        if offset <= 0:
            return None
        payload = json.dumps({"offset": int(offset)}).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    def _decode_history_cursor(self, cursor: Optional[str]) -> int:
        if not cursor:
            return 0
        raw = str(cursor).strip()
        if not raw:
            return 0
        padding = "=" * (-len(raw) % 4)
        try:
            decoded = base64.urlsafe_b64decode((raw + padding).encode("ascii"))
            payload = json.loads(decoded.decode("utf-8"))
        except Exception as exc:
            raise ValueError("Invalid history cursor") from exc
        offset = int(payload.get("offset", 0) or 0)
        if offset < 0:
            raise ValueError("Invalid history cursor")
        return offset

    def _get_cached_log_file_stats(self, path: Path) -> Dict[str, Any]:
        file_id = self._get_log_file_id(path)
        try:
            stat = path.stat()
        except Exception:
            return {
                "size_bytes": 0,
                "modified_at": "",
                "entry_count": 0,
            }

        modified_at = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        cache_key = file_id
        cached = self._log_file_stats_cache.get(cache_key)
        if cached and cached.get("size_bytes") == stat.st_size and cached.get("modified_at") == modified_at:
            return dict(cached)

        entry_count = 0
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if self._parse_log_line(line):
                        entry_count += 1
        except Exception as exc:
            self.error(f"Error counting log entries from {path}: {exc}", domain="storage")

        stats = {
            "size_bytes": int(stat.st_size),
            "modified_at": modified_at,
            "entry_count": entry_count,
        }
        self._log_file_stats_cache[cache_key] = dict(stats)
        return stats

    def get_log_files_manifest(self) -> Dict[str, Any]:
        files_payload: List[Dict[str, Any]] = []
        retained_size_bytes = 0
        for path in self._list_log_files(include_rotated=True):
            stats = self._get_cached_log_file_stats(path)
            retained_size_bytes += int(stats.get("size_bytes", 0) or 0)
            files_payload.append({
                "id": self._get_log_file_id(path),
                "name": path.name,
                "path": f"{self.log_dir.name}/{path.name}",
                "kind": "current" if path == self.log_path else "rotated",
                "size_bytes": int(stats.get("size_bytes", 0) or 0),
                "modified_at": str(stats.get("modified_at", "")),
                "entry_count": int(stats.get("entry_count", 0) or 0),
            })
        return {
            "files": files_payload,
            "retained_size_bytes": retained_size_bytes,
        }

    def get_log_history_page(
        self,
        *,
        limit: int = 300,
        level: Optional[str] = None,
        domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        loaded_files: Optional[Sequence[str]] = None,
        cursor: Optional[str] = None,
        query: Optional[str] = None,
        search_mode: str = "loaded",
    ) -> Dict[str, Any]:
        requested_limit = max(1, min(int(limit or 300), 1000))
        requested_level = str(level or "DEBUG").strip().upper()
        activity_only = requested_level == "ACTIVITY"
        min_level = self._normalize_level(requested_level or "DEBUG")
        normalized_search_mode = str(search_mode or "loaded").strip().lower() or "loaded"
        normalized_query = str(query or "").strip()
        query_tokens = self.tokenize_query_string(normalized_query)
        search_applied = normalized_search_mode == "query" and bool(query_tokens)
        domain_filter_set: Set[str] = set()
        if domains:
            for value in domains:
                token = str(value or "").strip().lower()
                if token:
                    domain_filter_set.add(token)
        if domain:
            token = str(domain or "").strip().lower()
            if token:
                domain_filter_set.add(token)

        offset = self._decode_history_cursor(cursor)
        selected_paths = self._resolve_log_file_paths(loaded_files)
        selected_file_ids = [self._get_log_file_id(path) for path in selected_paths]

        file_entries = self._read_log_entries_for_paths(selected_paths)
        if any(path == self.log_path for path in selected_paths):
            memory_entries = self._snapshot_memory_entries()
            is_current_only_scope = len(selected_paths) == 1 and selected_paths[0] == self.log_path
            scoped_memory = (
                self._scope_memory_entries_for_current_window(file_entries, memory_entries)
                if is_current_only_scope
                else memory_entries
            )
            file_entries = self._merge_entries_with_memory_preference(file_entries + scoped_memory)

        filtered_entries = self._filter_entries(file_entries, min_level, domain_filter_set, activity_only)
        if search_applied:
            filtered_entries = [
                entry for entry in filtered_entries
                if self._entry_matches_query(entry, query_tokens)
            ]
        total = len(filtered_entries)
        end_index = max(0, total - offset)
        start_index = max(0, end_index - requested_limit)
        page_entries = filtered_entries[start_index:end_index]
        next_offset = total - start_index
        has_more = start_index > 0

        return {
            "entries": [self._to_public_entry(entry) for entry in page_entries],
            "next_cursor": self._encode_history_cursor(next_offset) if has_more else None,
            "has_more": has_more,
            "loaded_file_ids": selected_file_ids,
            "scanned_file_ids": selected_file_ids,
            "search_applied": search_applied,
            "search_scope_file_count": len(selected_file_ids),
            "search_query": normalized_query if search_applied else "",
            "total_match_count": total if search_applied else None,
        }

    def get_logs(
        self,
        limit: int = 100,
        level: Optional[str] = None,
        domain: Optional[str] = None,
        domains: Optional[Sequence[str]] = None,
        include_rotated: bool = False,
    ) -> List[Dict[str, str]]:
        if limit <= 0:
            return []

        requested_level = str(level or "DEBUG").strip().upper()
        activity_only = requested_level == "ACTIVITY"
        min_level = self._normalize_level(requested_level or "DEBUG")
        domain_filter_set: Set[str] = set()
        if domains:
            for value in domains:
                token = str(value or "").strip().lower()
                if token:
                    domain_filter_set.add(token)
        if domain:
            token = str(domain).strip().lower()
            if token:
                domain_filter_set.add(token)
        memory_entries = self._snapshot_memory_entries()

        if include_rotated:
            file_entries = self._read_log_entries_from_files(include_rotated=True)
            merged_entries = self._merge_entries_with_memory_preference(file_entries + memory_entries)
            filtered = self._filter_entries(merged_entries, min_level, domain_filter_set, activity_only)
            return [self._to_public_entry(entry) for entry in filtered[-limit:]]

        file_entries, oldest = self._recent_entries(limit, min_level, domain_filter_set, activity_only)
        buffered = [
            entry for entry in memory_entries
            if (not entry["timestamp"] or entry["timestamp"] >= oldest)
            and self._entry_matches_filters(entry, min_level, domain_filter_set, activity_only)
        ]
        # A burst can share a millisecond across the tail boundary. Memory
        # records preceding the first matching file row are already on disk.
        if file_entries and buffered:
            first = self._entry_dedupe_key(file_entries[0])
            for index, entry in enumerate(buffered):
                if self._entry_dedupe_key(entry) == first:
                    buffered = buffered[index:]
                    break
        merged = self._merge_entries_with_memory_preference(file_entries + buffered)
        return [self._to_public_entry(entry) for entry in merged[-limit:]]


class _LazyDomainLogger:
    """Keep domain loggers import-safe until the application starts or logs."""

    def __init__(self, owner: "_LazyLogger", domain: str):
        self._owner = owner
        self._domain = domain

    def __getattr__(self, name: str) -> Any:
        return getattr(self._owner.resolve().for_domain(self._domain), name)


class _LazyLogger:
    """Construct the concrete logger on first use."""

    def __init__(self) -> None:
        self._value: Optional[SubtitleManagerLogger] = None

    def resolve(self) -> SubtitleManagerLogger:
        if self._value is None:
            self._value = SubtitleManagerLogger()
        return self._value

    def for_domain(self, domain: str) -> _LazyDomainLogger:
        return _LazyDomainLogger(self, domain)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.resolve(), name)


logger = _LazyLogger()
