"""On-demand matching evidence for searches. No directory walks or background tasks."""
import hashlib
import json
import math
import os
import sqlite3
import struct
import subprocess
from contextlib import closing
from fractions import Fraction
from pathlib import Path

from subliminal.refiners.hash import hash_opensubtitles

# All use the same sum over the first and last 64 KiB in Subliminal 2.8.
HASH_PROVIDERS = {"opensubtitles", "opensubtitlesvip", "opensubtitlescom",
                  "opensubtitlescomvip", "bsplayer", "subtis"}


def video_fingerprint(path):
    stat = os.stat(path)
    return f"{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}:{stat.st_dev}:{stat.st_ino}"


def _positive(value):
    try:
        number = float(Fraction(str(value)))
        return number if math.isfinite(number) and number > 0 else None
    except (ValueError, ZeroDivisionError, OverflowError):
        return None


def _timing(path, ffprobe):
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-protocol_whitelist", "file", "-select_streams", "V:0",
             "-show_entries", "stream=avg_frame_rate,r_frame_rate,duration:format=duration",
             "-of", "json", os.path.abspath(path)],
            capture_output=True, timeout=8, check=True,
        )
        data = json.loads(result.stdout)
        stream = (data.get("streams") or [{}])[0]
        fps = _positive(stream.get("avg_frame_rate")) or _positive(stream.get("r_frame_rate"))
        duration = _positive(stream.get("duration")) or _positive(data.get("format", {}).get("duration"))
        return fps, duration
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError, KeyError):
        return None, None


def _cache(key, fingerprint, evidence=None):
    try:
        directory = Path(os.environ.get("CACHE_DIR") or "cache")
        directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(directory / "video_evidence.sqlite", timeout=0.25)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS evidence "
                       "(path TEXT PRIMARY KEY, fingerprint TEXT, hash TEXT, fps REAL, duration REAL)")
            if evidence is not None:
                db.execute("INSERT OR REPLACE INTO evidence VALUES (?,?,?,?,?)", (key, fingerprint, *evidence))
            else:
                return db.execute("SELECT hash,fps,duration FROM evidence WHERE path=? AND fingerprint=?",
                                  (key, fingerprint)).fetchone()
    except (OSError, sqlite3.Error):
        # An absent, read-only or corrupt disposable cache must not block a search.
        return None


def refine_for_search(video, providers, ffprobe=None, *, suppress_hash=False):
    """Reuse only facts about this exact file version. Apply corrections after hashing."""
    hash_names = set() if suppress_hash else HASH_PROVIDERS.intersection(providers)
    if not hash_names and not ffprobe:
        return
    path = video.name
    fingerprint = video_fingerprint(path)
    key = hashlib.sha256(os.fsencode(os.path.abspath(path))).hexdigest()
    cached = _cache(key, fingerprint)
    digest, fps, duration = cached or (None, None, None)
    if hash_names and not digest and video.size and video.size >= 131072:
        try:
            # Subliminal memoizes by path alone. Bypass that cache after a file replacement.
            digest = hash_opensubtitles.__wrapped__(path)
        except (OSError, struct.error):
            pass
    if ffprobe and not (fps and duration):
        measured_fps, measured_duration = _timing(path, ffprobe)
        fps = measured_fps or fps
        duration = measured_duration or duration
    if fingerprint != video_fingerprint(path):
        raise ValueError("Video changed while preparing the subtitle search")
    facts = (digest, fps, duration)
    if any(facts) and facts != cached:
        _cache(key, fingerprint, facts)
    if digest:
        video.hashes.update(dict.fromkeys(hash_names, digest))
    if fps:
        video.frame_rate = fps
    if duration:
        video.duration = duration
