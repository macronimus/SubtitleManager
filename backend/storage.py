"""Small, conservative helpers for authoritative JSON application state."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Optional


class StorageUnavailableError(RuntimeError):
    """Raised when an authoritative JSON store cannot be read or written."""

    def __init__(
        self,
        store_name: str,
        message: str,
        path: Optional[Path] = None,
        *,
        operation: str = "read",
    ):
        self.store_name = str(store_name or "storage")
        self.path = Path(path) if path is not None else None
        self.reason = str(message or "storage is unavailable")
        self.operation = str(operation or "read")
        super().__init__(self.reason)

    @property
    def is_write_failure(self) -> bool:
        return self.operation == "write"

    @property
    def user_message(self) -> str:
        if self.is_write_failure:
            return "Persistent storage could not be saved; the last durable state was preserved. Retry the operation."
        return (
            f"{self.store_name.capitalize()} data is unavailable: {self.reason}. "
            "Repair the persisted JSON file and restart SubtitleManager."
        )


def read_json_file(path: Path, *, store_name: str) -> Any:
    """Read one JSON document without changing it when it is invalid."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8")
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise StorageUnavailableError(store_name, "the persisted JSON is corrupt", target, operation="read") from exc
    except (OSError, UnicodeError) as exc:
        raise StorageUnavailableError(store_name, "the persisted JSON could not be read", target, operation="read") from exc


def atomic_write_json(path: Path, payload: Any, *, store_name: str) -> None:
    """Write JSON through a unique same-directory temp file and ``os.replace``."""
    target = Path(path)
    temp_path: Optional[Path] = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(payload, indent=2, ensure_ascii=False)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temp_path), str(target))
        temp_path = None
    except (OSError, TypeError, ValueError) as exc:
        raise StorageUnavailableError(store_name, "the persisted JSON could not be saved", target, operation="write") from exc
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


class JsonStore:
    """Thread-safe JSON state with durable-write-before-memory semantics."""

    def __init__(
        self,
        path: str | Path,
        *,
        store_name: str,
        default_factory: Callable[[], Any],
        validator: Optional[Callable[[Any], Any]] = None,
        on_change: Optional[Callable[[int], None]] = None,
    ):
        self.path = Path(path)
        self.store_name = str(store_name)
        self.default_factory = default_factory
        self.validator = validator
        self.on_change = on_change
        self.lock = threading.RLock()
        self._revision = 0
        self._value = copy.deepcopy(default_factory())
        self._available = True
        self._error: Optional[StorageUnavailableError] = None
        self._last_save_error: Optional[StorageUnavailableError] = None

    def load(self) -> Any:
        changed_revision: Optional[int] = None
        with self.lock:
            if self._error is not None:
                return copy.deepcopy(self._value)
            if not self.path.exists():
                self._value = copy.deepcopy(self.default_factory())
                self._available = True
                self._error = None
                self._last_save_error = None
                changed_revision = self._advance_revision_locked()
            else:
                try:
                    loaded = read_json_file(self.path, store_name=self.store_name)
                    if self.validator is not None:
                        loaded = self.validator(loaded)
                    self._value = copy.deepcopy(loaded)
                    self._available = True
                    self._error = None
                    self._last_save_error = None
                    changed_revision = self._advance_revision_locked()
                except StorageUnavailableError as exc:
                    self._available = False
                    self._error = exc
                except Exception as exc:
                    self._available = False
                    self._error = StorageUnavailableError(
                        self.store_name,
                        "the persisted JSON has an invalid schema",
                        self.path,
                    )
                    self._error.__cause__ = exc
            result = copy.deepcopy(self._value)
        self._notify_change(changed_revision)
        return result

    def get(self) -> Any:
        with self.lock:
            self._raise_if_unavailable()
            return copy.deepcopy(self._value)

    def save(self, value: Any) -> None:
        changed_revision: Optional[int] = None
        with self.lock:
            self._raise_if_unavailable()
            candidate = copy.deepcopy(value)
            if self.validator is not None:
                candidate = self.validator(candidate)
            try:
                atomic_write_json(self.path, candidate, store_name=self.store_name)
            except StorageUnavailableError as exc:
                self._last_save_error = exc
                raise
            self._value = copy.deepcopy(candidate)
            self._available = True
            self._error = None
            self._last_save_error = None
            changed_revision = self._advance_revision_locked()
        self._notify_change(changed_revision)

    @property
    def revision(self) -> int:
        """Return the monotonic revision without copying the stored payload."""
        with self.lock:
            return self._revision

    def _advance_revision_locked(self) -> int:
        self._revision += 1
        return self._revision

    def _notify_change(self, revision: Optional[int]) -> None:
        if revision is None or self.on_change is None:
            return
        try:
            self.on_change(revision)
        except Exception:
            # A cache observer must never turn a durable write or load into a failure.
            pass

    def mark_unavailable(self, error: StorageUnavailableError) -> None:
        with self.lock:
            self._available = False
            self._error = error

    def is_available(self) -> bool:
        with self.lock:
            return self._available

    def error(self) -> Optional[StorageUnavailableError]:
        with self.lock:
            return self._error

    def status(self) -> dict[str, Any]:
        with self.lock:
            error = self._error
            return {
                "available": self._available,
                "error": error.reason if error else None,
                "last_save_error": self._last_save_error.reason if self._last_save_error else None,
            }

    def _raise_if_unavailable(self) -> None:
        if not self._available and self._error is not None:
            raise self._error
