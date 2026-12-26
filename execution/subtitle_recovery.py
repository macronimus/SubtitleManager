"""Write-ahead intents shared by the standalone worker and backend.

Replay repairs metadata only. It never deletes or overwrites media files.
"""
import errno
import hashlib
import json
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

if __package__:
    from . import subtitle_backups
else:
    import subtitle_backups


def directory():
    return Path(os.environ.get("CONFIG_DIR", "config")) / "pending_subtitles"


def digest(path):
    try:
        with open(path, "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except FileNotFoundError:
        return None


def prepare(kind, video_path, source, target, **metadata):
    token = uuid.uuid4().hex
    root = directory()
    root.mkdir(parents=True, exist_ok=True)
    intent = dict(kind=kind, video=str(video_path), source=str(source),
                  target=str(target or ""), expected=digest(source),
                  previous=digest(target) if target else None,
                  created=datetime.now().isoformat(), **metadata)
    if kind in {"publish", "restore", "edit"} and intent["previous"] == intent["expected"] and intent["previous"]:
        intent["previous_inode"] = os.stat(target).st_ino
    if not intent["expected"]:
        raise FileNotFoundError(source)
    with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as out:
        try:
            json.dump(intent, out)
            out.flush()
            os.fsync(out.fileno())
        except Exception:
            out.close()
            Path(out.name).unlink(missing_ok=True)
            raise
    os.replace(out.name, root / (token + ".json"))
    return token


def acknowledge(token):
    (directory() / (uuid.UUID(token).hex + ".json")).unlink(missing_ok=True)


@contextmanager
def file_operation(kind, video, source, target="", *, backup=None, **metadata):
    # Existing validation maps missing paths and collisions to HTTP errors.
    if not os.path.isfile(source) or (target and os.path.exists(target)):
        yield
        return
    if kind in {"delete", "rename"}:
        subtitle_backups.save(video, source, kind, **(backup or {}))
    token = prepare(kind, video, source, target, **metadata)
    yield
    acknowledge(token)


def publish_subtitle(staged_path, target_path, *, video_path, detail, mode, replace=False,
                     backup=None, recheck=None):
    """Preserve any old file until a complete replacement is on its volume."""
    target = Path(target_path)
    if replace and target.exists():
        subtitle_backups.save(video_path, target, "overwrite", **(backup or {}))
    else:
        replace = False
    if detail.get("provider"):
        detail["published_digest"] = digest(staged_path)
    detail["_pending_operation"] = _install(
        "publish", video_path, staged_path, target, replace, recheck=recheck, detail=detail, mode=mode
    )


def _install(kind, video, staged, target, replace, *, recheck=None, **metadata):
    token = prepare(kind, video, staged, target, **metadata)
    try:
        atomic_copy(staged, target, replace=replace, recheck=recheck)
    except Exception:
        acknowledge(token)
        raise
    return token


def restore_subtitle(row, staged, *, replace_existing, backup):
    """Publish a checked snapshot and defer acknowledgement until metadata commits."""
    target = Path(row["original_path"])
    video = row["video_path"]
    replace = target.exists()
    if replace:
        if not replace_existing:
            raise FileExistsError(target)
        subtitle_backups.save(video, target, "restore", protect=row["id"], **backup)
    return _install("restore", video, staged, target, replace,
                    entry=row["entry"], provenance=row["provenance"])


def _install_new(staged, target):
    if os.name == "nt":
        os.rename(staged, target)  # Windows rename refuses an existing target.
        return
    if sys.platform == "linux":
        # Some network volumes allow rename but not hard links. Python's POSIX
        # os.rename always replaces, so request Linux RENAME_NOREPLACE explicitly.
        import ctypes
        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is not None:
            at_fdcwd, no_replace = -100, 1
            if rename(at_fdcwd, os.fsencode(staged), at_fdcwd, os.fsencode(target), no_replace) == 0:
                return
            error = ctypes.get_errno()
            if error not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
                raise OSError(error, os.strerror(error), str(target))
    os.link(staged, target)


def atomic_copy(staged_path, target_path, *, replace=False, recheck=None):
    """Expose complete bytes only. New copies must never clobber a concurrent file."""
    target = Path(target_path)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            with open(staged_path, "rb") as stream:
                shutil.copyfileobj(stream, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
        shutil.copymode(target if target.exists() else staged_path, tmp_path)
        if recheck:
            recheck()
        if replace:
            os.replace(tmp_path, target)
        else:
            _install_new(tmp_path, target)
    finally:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)


def applied(intent):
    """Distinguish interrupted-before-write from applied and ambiguous changes."""
    if not Path(intent["video"]).is_file():
        raise OSError("Media unavailable")
    kind = intent["kind"]
    expected = intent["expected"]
    if not expected:
        raise ValueError("Missing subtitle digest")
    if kind in {"publish", "restore", "edit"}:
        current = digest(intent["target"])
        if current == expected:
            return "previous_inode" not in intent or os.stat(intent["target"]).st_ino != intent["previous_inode"]
        if current == intent["previous"]:
            return False
    elif kind in ("delete", "rename", "copy"):
        source = digest(intent["source"])
        target = digest(intent["target"]) if intent["target"] else None
        if source == expected and target is None:
            return False
        if kind == "delete" and source is None and Path(intent["source"]).parent.is_dir():
            return True
        if target == expected and (kind == "copy" or (kind == "rename" and source is None)):
            return True
    raise ValueError("Subtitle changed outside the pending operation")
