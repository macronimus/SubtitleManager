"""Ignored media list management with safe JSON persistence."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from backend.storage import JsonStore
from execution.subtitle_paths import normalize_fs_path


class IgnoredManager:
    """Manage ignored media entries with atomic, copy-safe mutations."""

    def __init__(self, ignored_file: str = None, *, on_change=None):
        if ignored_file is None:
            config_dir = os.environ.get("CONFIG_DIR", "config")
            ignored_file = os.path.join(config_dir, "ignored.json")

        self.ignored_file = Path(ignored_file)
        self.ignored_file.parent.mkdir(parents=True, exist_ok=True)
        self._store = JsonStore(
            self.ignored_file,
            store_name="ignored items",
            default_factory=dict,
            validator=self._validate_payload,
            on_change=on_change,
        )
        self._items: Dict[str, Dict[str, str]] = {}
        self.load()

    @staticmethod
    def _validate_payload(payload):
        if not isinstance(payload, dict):
            raise ValueError("ignored JSON must contain an object")
        for key, item in payload.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                raise ValueError("ignored JSON contains an invalid entry")
            if not str(item.get("path") or "").strip():
                raise ValueError("ignored JSON contains an entry without a path")
        return payload

    normalize_path = staticmethod(normalize_fs_path)

    def load(self) -> Dict[str, Dict[str, str]]:
        with self._store.lock:
            loaded = self._store.load()
            self._items = copy.deepcopy(loaded)
            return copy.deepcopy(self._items)

    def revision(self) -> int:
        return self._store.revision

    def storage_status(self) -> Dict[str, object]:
        return {"store": "ignored", **self._store.status()}

    def is_available(self) -> bool:
        return self._store.is_available()

    def ensure_available(self) -> None:
        error = self._store.error()
        if error is not None:
            raise error

    def _commit(self, candidate: Dict[str, Dict[str, str]]) -> None:
        self.ensure_available()
        self._store.save(candidate)
        self._items = copy.deepcopy(candidate)

    def save(self) -> None:
        with self._store.lock:
            self._commit(self._items)

    def get_all_paths(self) -> List[str]:
        with self._store.lock:
            self.ensure_available()
            return [
                str(entry.get("path", ""))
                for entry in self._items.values()
                if isinstance(entry, dict) and entry.get("path")
            ]

    def get_existing_paths(self) -> List[str]:
        return [path for path in self.get_all_paths() if os.path.exists(path)]

    def get_existing_items(self) -> List[Dict[str, str]]:
        return [{"path": path} for path in self.get_existing_paths()]

    def is_ignored(self, path: str) -> bool:
        with self._store.lock:
            self.ensure_available()
            if not path:
                return False
            return self.normalize_path(path) in self._items

    def add(self, path: str) -> None:
        with self._store.lock:
            self.ensure_available()
            if not path:
                return
            normalized = self.normalize_path(path)
            if normalized in self._items:
                return
            candidate = copy.deepcopy(self._items)
            candidate[normalized] = {
                "path": path,
                "added_at": datetime.now(timezone.utc).isoformat(),
            }
            self._commit(candidate)

    def remove(self, path: str) -> None:
        with self._store.lock:
            self.ensure_available()
            if not path:
                return
            normalized = self.normalize_path(path)
            if normalized not in self._items:
                return
            candidate = copy.deepcopy(self._items)
            del candidate[normalized]
            self._commit(candidate)

    def to_simple_text(self) -> str:
        paths = self.get_all_paths()
        if not paths:
            return ""
        return "\n".join(paths)

    def replace_from_text(self, text: str) -> None:
        with self._store.lock:
            self.ensure_available()
            lines = [line.strip() for line in (text or "").splitlines()]
            unique_paths: List[str] = []
            seen = set()
            for line in lines:
                if not line:
                    continue
                normalized = self.normalize_path(line)
                if normalized in seen:
                    continue
                seen.add(normalized)
                unique_paths.append(line)

            new_items: Dict[str, Dict[str, str]] = {}
            for path in unique_paths:
                normalized = self.normalize_path(path)
                existing = self._items.get(normalized)
                if existing:
                    new_items[normalized] = copy.deepcopy(existing)
                else:
                    new_items[normalized] = {
                        "path": path,
                        "added_at": datetime.now(timezone.utc).isoformat(),
                    }
            self._commit(new_items)
