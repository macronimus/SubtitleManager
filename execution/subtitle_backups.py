"""Private, atomic subtitle snapshots. Entries are never extracted by archive path."""
import json
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile


MAX_COUNT = 100
MAX_AGE_DAYS = 30
REPLACE_EXISTING = True
_stamp_lock = threading.Lock()
_last_stamp = 0


def _backup_id():
    # Both filesystem mtime and the wall clock can tie during a batch.
    global _last_stamp
    with _stamp_lock:
        _last_stamp = max(time.time_ns(), _last_stamp + 1)
        return f"{_last_stamp:016x}{uuid.uuid4().hex[:16]}"


def directory():
    return Path(os.environ.get("CONFIG_DIR", "config")) / "subtitle_backups"


def _archive(token):
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("Invalid backup ID")
    return directory() / (token + ".zip")


def _entries():
    root = directory()
    if not root.is_dir():
        return []
    entries = []
    for path in root.iterdir():
        if not re.fullmatch(r"[a-f0-9]{32}\.zip", path.name):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode):
            entries.append((info.st_mtime_ns, path))
    return sorted(entries, reverse=True)


def prune(max_count=MAX_COUNT, max_age_days=MAX_AGE_DAYS, *, protect=None):
    cutoff = time.time_ns() - max_age_days * 86400 * 10**9
    entries = _entries()
    if protect:
        # Keep the selected source inside the limit even if the restore fails.
        entries.sort(key=lambda pair: pair[1].stem != protect)
    for index, (created, path) in enumerate(entries):
        if index >= max_count or created < cutoff:
            path.unlink(missing_ok=True)


def save(video, source, operation, *, entry=None, provenance=None, protect=None):
    """Make one recoverable record before allowing a destructive file operation."""
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        raise OSError("Backup requires a regular subtitle file")
    token = _backup_id()
    path = _archive(token)
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "id": token, "video_path": str(video), "original_path": str(source),
        "operation": operation, "created_at": datetime.now(timezone.utc).isoformat(),
        "entry": entry, "provenance": provenance,
        "mode": stat.S_IMODE(source.stat().st_mode) & 0o777,
    }
    out = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            with ZipFile(out, "w", strict_timestamps=False) as archive:
                archive.write(source, "subtitle")
                metadata["size_bytes"] = archive.getinfo("subtitle").file_size
                archive.writestr("metadata.json", json.dumps(metadata))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    prune(protect=protect)
    if not path.is_file():
        raise OSError("Backup retention did not preserve the new snapshot")
    return token


def _metadata(archive, token):
    row = json.loads(archive.read("metadata.json"))
    if row["id"] != token or row["size_bytes"] != archive.getinfo("subtitle").file_size:
        raise ValueError("Invalid subtitle backup")
    return row


def listing():
    rows = []
    for _, path in _entries():
        try:
            with ZipFile(path) as archive:
                row = _metadata(archive, path.stem)
                rows.append({key: row[key] for key in (
                    "id", "video_path", "original_path", "operation", "created_at", "size_bytes"
                )})
        except (BadZipFile, KeyError, TypeError, ValueError, OSError):
            # One unreadable backup must not hide the rest of the history.
            continue
    return rows


@contextmanager
def stage(token):
    """Check CRC and finish reading the snapshot before making any change."""
    path = _archive(token)
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("Backup not found")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        staged = Path(temp) / "subtitle"
        with ZipFile(path) as archive:
            row = _metadata(archive, token)
            with archive.open("subtitle") as src, staged.open("wb") as out:
                shutil.copyfileobj(src, out)
        staged.chmod(row["mode"] & 0o777)
        yield row, staged
