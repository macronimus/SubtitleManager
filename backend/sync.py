"""Persist bounded analysis proposals independently of executable availability."""
from pathlib import Path
import threading
import time

from backend.storage import read_json_file, atomic_write_json
from execution import subtitle_sync, video_evidence
from execution.health_checks import item_key


class SyncStore:
    def __init__(self, path):
        self.path = Path(path)
        self.stop = threading.Event()
        self.status = {"running": False}
        self.data = None
        self.lock = threading.Lock()

    def snapshot(self):
        with self.lock:
            if self.data is None:
                saved = read_json_file(self.path, store_name="sync") if self.path.exists() else {}
                if (not isinstance(saved, dict) or not isinstance(saved.get("proposals", {}), dict)
                        or not isinstance(saved.get("queue", {}), dict) or not isinstance(saved.get("history", []), list)):
                    raise ValueError("Invalid synchronization state")
                self.data = saved
            return self.data

    def save(self, data):
        atomic_write_json(self.path, data, store_name="sync")
        with self.lock:
            self.data = data

    def cached(self, row):
        proposal = self.snapshot().get("proposals", {}).get(item_key(row["video"], row["path"]), {})
        if (proposal.get("version") == row["version"] and proposal.get("engine") == subtitle_sync.ENGINE
                and proposal.get("policy") == subtitle_sync.POLICY):
            return proposal
        return None

    def update_queue(self, additions=(), remove=()):
        data = self.snapshot()
        queue = dict(data.get("queue", {}))
        for key in remove:
            queue.pop(key, None)
        for row, recovery in additions:
            key = item_key(row["video"], row["path"])
            prior = queue.get(key)
            if prior and prior["version"] == row["version"] and (prior["recovery"] or not recovery):
                continue
            if len(queue) >= 2000 and key not in queue:
                break
            if not recovery and self.cached(row):
                continue
            queue[key] = dict(video=row["video"], path=row["path"], version=row["version"],
                              recovery=recovery, queued_at=time.time())
        if queue != data.get("queue", {}):
            self.save({**data, "queue": queue})

    def pending(self):
        return sorted(self.snapshot().get("queue", {}).items(),
                      key=lambda pair: (not pair[1]["recovery"], pair[1]["queued_at"]))

    def finish(self, key, job, message, *, retry=False):
        data = self.snapshot()
        queue = dict(data.get("queue", {}))
        if retry:
            queue[key] = dict(job, retry_at=time.time()+86400, queued_at=time.time())
        else:
            queue.pop(key, None)
        history = [dict(video=job["video"], path=job["path"], message=message, time=time.time()),
                   *data.get("history", [])[:49]]
        self.save({**data, "queue": queue, "history": history})

    def analyze(self, row, raw, ffprobe, timeout):
        cached = self.cached(row)
        if cached:
            return dict(cached, cached=True)
        duration = video_evidence._timing(row["video"], ffprobe)[1] if ffprobe else None
        result = subtitle_sync.analyze(row, raw, duration=duration, timeout=timeout, cancelled=self.stop.is_set)
        result["checked_at"] = time.time()
        data = self.snapshot()
        proposals = dict(data.get("proposals", {}))
        key = item_key(row["video"], row["path"])
        proposals.pop(key, None)
        proposals[key] = result
        while len(proposals) > 2000:
            proposals.pop(next(iter(proposals)))
        self.save({**data, "proposals": proposals})
        return result
