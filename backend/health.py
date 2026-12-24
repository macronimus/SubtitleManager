"""Subtitle health snapshots. Call writers under the shared runtime reservation."""
from pathlib import Path
import threading
import time

from backend.storage import atomic_write_json, read_json_file, StorageUnavailableError
from execution import health_checks


class HealthStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.status = {"running": False}
        self._data = None

    def snapshot(self):
        with self.lock:
            if self._data is None:
                saved = read_json_file(self.path, store_name="health") if self.path.exists() else {}
                if not isinstance(saved, dict) or not isinstance(saved.get("records", {}), dict):
                    raise StorageUnavailableError("health", "invalid findings", self.path, operation="read")
                self._data = saved
            return self._data

    def save(self, data):
        atomic_write_json(self.path, data, store_name="health")
        with self.lock:
            self._data = data

    def begin(self, mode):
        self.stop.clear()
        self.status = dict(running=True, mode=mode, done=0, total=0, started=time.time())

    def check(self, media, inventory, *, limit=None, ffprobe=None, cancelled=lambda: False):
        try:
            previous = self.snapshot()
            live = {k for k, _, _ in health_checks.targets(inventory)}
            records = {k: v for k, v in previous.get("records", {}).items() if k in live}
            processed = set()
            counts = health_checks.run(media, records, processed=processed, limit=limit, ffprobe=ffprobe,
                                       stopped=lambda: self.stop.is_set() or cancelled(), progress=self.status.update)
            self.status.update(counts)
            if counts["checked"] or len(records) != len(previous.get("records", {})):
                candidates = records if limit else {
                    key: records[key] for key in previous.get("duplicates", []) if key in records}
                dupes = sorted(health_checks.duplicates(candidates))
                data = {**previous, "records": records, "duplicates": dupes}
                if previous.get("accepted"):
                    data["accepted"] = {r["id"]: r["ticket"] for r in health_checks.review_rows(data)
                                        if r["status"] == "accepted"}
                if data.get("outcomes"):
                    data["outcomes"] = {k: v for k, v in data["outcomes"].items() if k in records}
                self.save(data)
            return processed
        except Exception:
            self.status.update(error="Check failed. See the system log.")
            raise
        finally:
            self.status.update(running=False, finished=time.time())

    def outcome(self, row, message, *, updated=None):
        data = self.snapshot()
        key = row["id"]
        record = updated or data["records"][key]
        success = updated is not None and record["status"] == "healthy"
        outcome = dict(ticket=health_checks.finding_id(key, record), time=time.time(),
                       success=success, message=message)
        changes = dict(outcomes={**data.get("outcomes", {}), key: outcome})
        if updated is not None:
            changes["records"] = {**data.get("records", {}), key: updated}
            changes["duplicates"] = [k for k in data.get("duplicates", []) if k != key]
            changes["accepted"] = {k: v for k, v in data.get("accepted", {}).items() if k != key}
        self.save({**data, **changes})
