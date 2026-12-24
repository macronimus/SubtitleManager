"""Small in-memory cache for read-only dashboard projections."""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict, Mapping, Optional


class DashboardSummaryCache:
    """Publish complete summary snapshots without holding source-state locks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._payload: Optional[Dict[str, Any]] = None
        self._revisions: Optional[Dict[str, int]] = None
        self._next_deadline = 0.0
        self._retry_after = 0.0
        self._dirty = True
        self._change_serial = 0
        self._storage_available = False

    def mark_dirty(self, domain: str, revision: int) -> None:
        """Record an observed source mutation using only cache-owned state."""
        with self._lock:
            self._dirty = True
            self._change_serial += 1

    def clear(self) -> None:
        with self._lock:
            self._payload = None
            self._revisions = None
            self._next_deadline = 0.0
            self._retry_after = 0.0
            self._dirty = True
            self._change_serial += 1
            self._storage_available = False

    def change_serial(self) -> int:
        with self._lock:
            return self._change_serial

    def should_refresh(self, revisions: Mapping[str, int], now_ts: float) -> bool:
        with self._lock:
            if now_ts < self._retry_after:
                return False
            if self._payload is None or self._dirty:
                return True
            if dict(revisions) != self._revisions:
                self._dirty = True
                self._change_serial += 1
                return True
            return self._next_deadline > 0 and now_ts >= self._next_deadline

    def publish(
        self,
        payload: Dict[str, Any],
        revisions: Mapping[str, int],
        *,
        change_serial: int,
        next_deadline: float,
    ) -> bool:
        with self._lock:
            if change_serial != self._change_serial:
                return False
            self._payload = copy.deepcopy(payload)
            self._revisions = dict(revisions)
            self._next_deadline = float(next_deadline or 0.0)
            self._retry_after = 0.0
            self._dirty = False
            self._storage_available = True
            return True

    def record_failure(
        self,
        now_ts: float,
        retry_seconds: float = 5.0,
        *,
        storage_unavailable: bool = False,
    ) -> None:
        with self._lock:
            self._dirty = True
            self._retry_after = float(now_ts) + max(0.0, float(retry_seconds))
            if storage_unavailable:
                self._storage_available = False

    def set_storage_available(self, available: bool) -> None:
        with self._lock:
            available = bool(available)
            if available != self._storage_available:
                self._storage_available = available
                self._dirty = True
                self._change_serial += 1

    def read(self, now_ts: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._payload is None or not self._storage_available:
                return None
            stale = (
                self._dirty
                or (self._next_deadline > 0 and float(now_ts) >= self._next_deadline)
            )
            if stale:
                self._dirty = True
            result = copy.deepcopy(self._payload)
            result["stale"] = stale
            return result
