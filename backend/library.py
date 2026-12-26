"""Media library management with durable, atomic JSON persistence."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from backend.storage import JsonStore
from execution.media_index import MediaIndex


class LibraryManager:
    """Manage the persistent media library cache with serialized mutations."""

    def __init__(self, library_file: str = None, *, on_change=None):
        if library_file is None:
            config_dir = os.environ.get("CONFIG_DIR", "config")
            library_file = os.path.join(config_dir, "library.json")

        self.library_file = Path(library_file)
        self.library_file.parent.mkdir(parents=True, exist_ok=True)
        self._store = JsonStore(
            self.library_file,
            store_name="library",
            default_factory=dict,
            validator=self._validate_payload,
            on_change=on_change,
        )
        self._media: Dict[str, Any] = {}
        self._by_path: Optional[Dict[str, Dict[str, Any]]] = None
        self.load()

    @staticmethod
    def _validate_payload(payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("library JSON must contain an object")
        if any(not isinstance(value, dict) for value in payload.values()):
            raise ValueError("library JSON contains an invalid media entry")
        return payload

    def load(self) -> Dict[str, Any]:
        with self._store.lock:
            loaded = self._store.load()
            self._media = loaded
            self._by_path = None
            return copy.deepcopy(self._media)

    def revision(self) -> int:
        return self._store.revision

    def storage_status(self) -> Dict[str, Any]:
        return {"store": "library", **self._store.status()}

    def is_available(self) -> bool:
        return self._store.is_available()

    def ensure_available(self) -> None:
        error = self._store.error()
        if error is not None:
            raise error

    def save(self) -> None:
        with self._store.lock:
            self.ensure_available()
            self._store.save(self._media)

    def get_all(self) -> List[Dict[str, Any]]:
        with self._store.lock:
            self.ensure_available()
            return [copy.deepcopy(item) for item in self._media.values()]

    def build_media_index(self, languages, ignore_leading_the, ignored, corrections, rules) -> MediaIndex:
        # _commit replaces the dictionary and never edits published rows. Retain
        # that version while indexing outside the writer lock.
        with self._store.lock:
            self.ensure_available()
            published = self._media
        return MediaIndex(published.values(), languages, ignore_leading_the, ignored, corrections, rules)

    def get_by_path(self, path: str) -> Optional[Dict[str, Any]]:
        """Copy just the first matching row, including normalized path aliases."""
        with self._store.lock:
            self.ensure_available()
            if self._by_path is None:
                index = {}
                for row in self._media.values():
                    value = str(row.get("path") or "").strip()
                    if value:
                        index.setdefault(os.path.normcase(os.path.normpath(value)), row)
                self._by_path = index
            key = os.path.normcase(os.path.normpath(path.strip()))
            return copy.deepcopy(self._by_path.get(key))

    def _commit(self, candidate: Dict[str, Any]) -> None:
        self.ensure_available()
        # Candidates share unchanged rows. Each mutation copies its changed
        # rows before publication, including values handed to transforms.
        if candidate == self._media:
            return
        self._store.save(candidate)
        self._media = candidate
        self._by_path = None

    def update_batch(self, files: List[Dict[str, Any]]) -> None:
        with self._store.lock:
            self.ensure_available()
            candidate = self._media.copy()
            for file_data in files or []:
                if not isinstance(file_data, dict):
                    continue
                path = file_data.get("path")
                if path:
                    candidate[path] = copy.deepcopy(file_data)
            self._commit(candidate)

    def update_batch_with_transform(
        self,
        files: List[Dict[str, Any]],
        transform: Callable[[Dict[str, Any], Optional[Dict[str, Any]]], Optional[Dict[str, Any]]],
    ) -> None:
        """Apply per-file merges against the latest locked library snapshot."""
        with self._store.lock:
            self.ensure_available()
            candidate = self._media.copy()
            for file_data in files or []:
                if not isinstance(file_data, dict):
                    continue
                path = file_data.get("path")
                if not path:
                    continue
                existing = candidate.get(path)
                updated = transform(copy.deepcopy(file_data), copy.deepcopy(existing) if existing else None)
                if updated is not None:
                    candidate[path] = copy.deepcopy(updated)
            self._commit(candidate)

    def remove_missing(
        self,
        requested_paths: List[str],
        returned_paths: List[str],
        completed_scan_paths: Optional[List[str]] = None,
    ) -> None:
        """Remove paths requested but not returned by a completed scan."""
        with self._store.lock:
            self.ensure_available()
            normalized_returned = {self._normalize_path(path) for path in returned_paths}
            normalized_completed = (
                None
                if completed_scan_paths is None
                else {self._normalize_path(path) for path in completed_scan_paths}
            )
            candidate = self._media.copy()
            for path in requested_paths:
                normalized_path = self._normalize_path(path)
                if normalized_completed is not None and normalized_path not in normalized_completed:
                    continue
                if normalized_path not in normalized_returned and path in candidate:
                    del candidate[path]
            self._commit(candidate)

    def remove_not_in_scan(
        self,
        scan_paths: List[str],
        returned_paths: List[str],
        completed_scan_paths: Optional[List[str]] = None,
        incomplete_scan_paths: Optional[List[str]] = None,
    ) -> None:
        """Remove entries not found in the latest complete scan scope."""
        with self._store.lock:
            self.ensure_available()
            normalized_returned = {self._normalize_path(p) for p in returned_paths}
            normalized_scan_paths = [self._normalize_path(p) for p in scan_paths]
            normalized_completed_paths = (
                normalized_scan_paths
                if completed_scan_paths is None
                else [self._normalize_path(p) for p in completed_scan_paths]
            )
            normalized_incomplete_paths = [
                self._normalize_path(p) for p in (incomplete_scan_paths or [])
            ]
            full_scan_completed = all(
                self._is_under_scan_paths(scan_path, normalized_completed_paths)
                for scan_path in normalized_scan_paths
            ) and not normalized_incomplete_paths
            candidate = self._media.copy()
            to_remove = []

            for media_path in list(candidate.keys()):
                normalized_media = self._normalize_path(media_path)
                if not self._is_under_scan_paths(normalized_media, normalized_scan_paths):
                    if full_scan_completed:
                        to_remove.append(media_path)
                    continue
                if self._is_under_scan_paths(normalized_media, normalized_incomplete_paths):
                    continue
                if not self._is_under_scan_paths(normalized_media, normalized_completed_paths):
                    continue
                if normalized_media not in normalized_returned:
                    to_remove.append(media_path)

            for media_path in to_remove:
                candidate.pop(media_path, None)
            if to_remove:
                self._commit(candidate)

    @staticmethod
    def _normalize_path(path: str) -> str:
        normalized = os.path.normcase(os.path.normpath(path))
        if normalized in {"", os.sep, "/", "\\"}:
            return os.sep
        if normalized.startswith("\\\\"):
            unc_parts = normalized.strip("\\/").split("\\")
            if len(unc_parts) == 2:
                return f"\\\\{unc_parts[0]}\\{unc_parts[1]}\\"
        drive, tail = os.path.splitdrive(normalized)
        if drive and tail in {"\\", "/"}:
            return drive + os.sep
        return normalized.rstrip("\\/")

    @staticmethod
    def _is_under_scan_paths(media_path: str, scan_paths: List[str]) -> bool:
        for scan_path in scan_paths:
            if media_path == scan_path:
                return True
            try:
                if os.path.commonpath([media_path, scan_path]) == scan_path:
                    return True
            except ValueError:
                continue
        return False

    def update_file(self, file_data: Dict[str, Any]) -> None:
        """Update or add one file using a serialized manager transaction."""
        with self._store.lock:
            self.ensure_available()
            path = file_data.get("path") if isinstance(file_data, dict) else None
            if not path:
                return
            candidate = self._media.copy()
            candidate[path] = copy.deepcopy(file_data)
            self._commit(candidate)

    def move_file(self, source_path: str, destination_path: str, transform: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None) -> bool:
        """Atomically re-key one library projection after metadata repair."""
        with self._store.lock:
            self.ensure_available()
            source_key = next(
                (stored_path for stored_path in self._media if self._normalize_path(stored_path) == self._normalize_path(source_path)),
                None,
            )
            candidate = self._media.copy()
            destination_key = next(
                (stored_path for stored_path in candidate if self._normalize_path(stored_path) == self._normalize_path(destination_path)),
                None,
            )
            if source_key is None and destination_key is None:
                return False
            if source_key is not None and destination_key is not None and source_key != destination_key:
                # A fresh scan may already have projected the destination.
                # Preserve that authoritative row and only apply explicitly
                # missing repair metadata through the transform.
                value = copy.deepcopy(candidate[destination_key])
                candidate.pop(source_key, None)
            elif source_key is not None:
                value = copy.deepcopy(candidate.pop(source_key))
            else:
                value = copy.deepcopy(candidate[destination_key])
            if transform is not None:
                value = copy.deepcopy(transform(value))
            value["path"] = destination_path
            if destination_key is not None:
                candidate.pop(destination_key, None)
            candidate[destination_path] = value
            self._commit(candidate)
            return True

    def remove_paths(self, paths: List[str]) -> None:
        """Drop all ignored path aliases in one durable library update."""
        keys = {os.path.normcase(os.path.normpath(path)) for path in paths if path}
        if not keys:
            return
        with self._store.lock:
            self.ensure_available()
            candidate = {
                key: item for key, item in self._media.items()
                if os.path.normcase(os.path.normpath(str(item.get("path") or key))) not in keys
            }
            self._commit(candidate)

    def remove_file(self, path: str) -> None:
        with self._store.lock:
            self.ensure_available()
            if path not in self._media:
                return
            candidate = self._media.copy()
            del candidate[path]
            self._commit(candidate)

    def update_transform(self, path: str, transform: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]) -> bool:
        """Apply a copy-safe transform while holding the library transaction lock."""
        with self._store.lock:
            self.ensure_available()
            for stored_path, stored_item in self._media.items():
                if self._normalize_path(stored_path) != self._normalize_path(path):
                    continue
                candidate = self._media.copy()
                updated = transform(copy.deepcopy(candidate[stored_path]))
                if updated is None:
                    return False
                candidate[stored_path] = copy.deepcopy(updated)
                self._commit(candidate)
                return True
            return False
