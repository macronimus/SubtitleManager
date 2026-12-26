"""Validate exact subtitle and video versions before publishing a backed-up edit."""
import hashlib
import os
from pathlib import Path
import tempfile

from execution import subtitle_health as health, subtitle_recovery, subtitle_backups


def source_bytes(row, *, settled=True):
    path = Path(row["path"])
    video = Path(row["video"])
    if (path.parent != video.parent or not path.stem.startswith(video.stem + ".")
            or video.is_symlink() or not video.is_file() or health.identity(video) != row["video_id"]):
        raise ValueError("Video or subtitle location changed")
    raw = health.read_stable(path, row["file_id"], now=None if settled else float("inf"))
    if hashlib.sha256(raw).hexdigest() != row["digest"]:
        raise ValueError("Subtitle changed")
    return raw


def encode(text, original, encoding):
    if encoding == "utf-8-sig" and not original.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8"
    elif encoding in ("utf-16", "utf-32"):
        size = 2 if encoding == "utf-16" else 4
        order = "le" if original.startswith(b"\xff\xfe") else "be"
        return original[:size] + text.encode(encoding + "-" + order)
    return text.encode(encoding)


def repair(row):
    raw = source_bytes(row)
    fmt = Path(row["path"]).suffix.lower()[1:]
    if fmt not in {"srt", "ass", "ssa"}:
        raise ValueError("No safe local correction")
    result = health.analyze_bytes(raw, fmt, row["language"], row.get("duration"))
    if result["reason"] != row["reason"] or result["action"] != "repair":
        raise ValueError("Finding changed")
    if result["reason"] == "duplicate_bom":
        # The analyzer validated this exact slice. Keep line endings and dialogue intact.
        return raw[result["evidence"]["extra"] * len(health.BOM_UTF8):]
    if result["reason"] != "reversed_time":
        raise ValueError("No safe local correction")
    text = raw.decode(result["encoding"])
    corrected = health.reversed_cue(text, health.parse(text, "srt"), result["evidence"]["cue"]-1)
    if not corrected:
        raise ValueError("Invalid correction")
    output = encode(corrected, raw, result["encoding"])
    if health.analyze_bytes(output, "srt", row["language"], row.get("duration"))["status"] != "healthy":
        raise ValueError("Corrected subtitle still needs review")
    return output


def publish(row, output, backup, operation, *, cancelled=lambda: False):
    def recheck():
        if cancelled():
            raise ValueError("Cancelled")
        source_bytes(row, settled=False)

    if not output or len(output) > health.MAX_BYTES or hashlib.sha256(output).hexdigest() == row["digest"]:
        raise ValueError("No valid change")
    root = Path(os.environ.get("CACHE_DIR", "cache"))
    root.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        staged = Path(folder) / Path(row["path"]).name
        staged.write_bytes(output)
        recheck()
        subtitle_backups.save(row["video"], row["path"], operation, **backup)
        entry = dict(backup["entry"], bad_sync=False)
        entry.pop("bad_sync_fingerprint", None)
        provenance = backup.get("provenance")
        if provenance:
            provenance = dict(provenance, bad_sync=False, edited=operation)
        return subtitle_recovery._install(
            "edit", row["video"], staged, row["path"], True, recheck=recheck,
            entry=entry, provenance=provenance, operation=operation)
