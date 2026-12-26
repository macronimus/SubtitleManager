"""Incremental and rotating deep checks on an inventory snapshot."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import time

from execution import subtitle_health as health, video_evidence
from execution.subtitle_coverage import language_key


def item_key(video, path):
    return hashlib.sha256((video + "\0" + path).encode()).hexdigest()


def targets(media):
    for video in media:
        for track in video.get("subtitles") or []:
            if track.get("path") and track.get("source", "local") in ("local", "subdir"):
                yield item_key(video["path"], track["path"]), video, track


def check_one(video, track, previous, *, deep=False, ffprobe=None, durations=None, published=False):
    path = track["path"]
    language = language_key(track.get("language") or "")
    old = previous or {}
    record = dict(video=video["path"], path=path, language=language, source=track.get("source", "local"),
                  title=video.get("display_name") or Path(video["path"]).name,
                  episode=[video.get(k) for k in ("series", "season", "episode")],
                  bad_sync=bool(track.get("bad_sync")), deep_at=old.get("deep_at", 0))
    if deep:
        record["deep_at"] = time.time()
    try:
        vid = health.identity(video["path"])
        sub = health.identity(path)
    except OSError:
        return {**record, **health.finding("pending", "unavailable", "retry")}, False

    duration = video.get("duration") or (old.get("duration") if vid == old.get("video_id") else None)
    if deep and ffprobe and not duration:
        if durations is None:
            durations = {}
        if video["path"] not in durations:
            durations[video["path"]] = video_evidence._timing(video["path"], ffprobe)[1]
        duration = durations[video["path"]]
    record.update(video_id=vid, file_id=sub, duration=duration, version=health.VERSION)
    if (not deep and old.get("status") != "pending"
            and all(record[k] == old.get(k) for k in record if k != "deep_at")):
        return old, True
    result = health.analyze(path, language, duration, expected=sub, now=float("inf") if published else None)
    record.update(result, checked_at=time.time())
    if record["bad_sync"] and record["status"] == "healthy":
        record.update(health.finding("confirmed", "bad_sync", "replace"))
    return record, False


def duplicates(records):
    """Match exact content across distinct episodes of a series, never two releases of one episode."""
    groups = defaultdict(list)
    for record in records.values():
        series, season, episode = record["episode"]
        if record["status"] == "healthy" and series and episode is not None and record.get("digest"):
            groups[(series, record["language"], record["digest"])].append(record)
    result = set()
    for group in groups.values():
        if len({str(r["episode"][1:]) for r in group}) > 1:
            result.update(item_key(r["video"], r["path"]) for r in group)
    return result


def finding_id(key, row):
    # Keep the original ticket format across analyzer upgrades. Rechecking an
    # unchanged finding must not undo a dismissal or a restored backup.
    signature = [key, row.get("digest"), row["language"], row["reason"], row["evidence"], 1]
    return hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()


def review_rows(data):
    duplicates = set(data.get("duplicates", []))
    accepted = data.get("accepted", {})
    for key, stored in data.get("records", {}).items():
        row = dict(stored, id=key)
        if key in duplicates and row["status"] == "healthy":
            row.update(health.finding("review", "duplicate_episode", "review", **row["evidence"]))
        row["ticket"] = finding_id(key, row)
        outcome = data.get("outcomes", {}).get(key, {})
        if outcome.get("ticket") == row["ticket"]:
            row["outcome"] = outcome
            if (row["status"] == "healthy" and outcome.get("success")
                    and time.time() - outcome["time"] < 30 * 86400):
                row["status"] = "recovered"
        if row["status"] == "review" and row.get("digest") and accepted.get(key) == row["ticket"]:
            row.update(status="accepted", action="none")
        yield row


def page(data, status, number, size, query=""):
    counts = dict(healthy=0, review=0, confirmed=0, pending=0, accepted=0, recovered=0)
    matches = []
    query = query.strip().casefold()
    for row in review_rows(data):
        if query and query not in " ".join((row["path"], row["title"], row["reason"], row["language"])).casefold():
            continue
        category = row["status"]
        counts[category] += 1
        if status == "all" or category == status:
            matches.append(row)
    rank = {"confirmed": 0, "review": 1, "pending": 2}
    matches.sort(key=lambda r: (rank.get(r["status"], 3), r["title"].casefold(), r["id"]))
    number = min(number, max(1, (len(matches) + size - 1) // size))
    start = (number - 1) * size
    return dict(counts=counts, total=len(matches), page=number, items=matches[start:start+size])


def run(media, records, *, processed=None, limit=None, ffprobe=None, stopped=lambda: False, progress=lambda **kw: None):
    work = list(targets(media))
    deep = limit is not None
    if deep:
        work.sort(key=lambda t: records.get(t[0], {}).get("deep_at", 0))
        work = work[:limit]
    counts = dict(total=len(work), checked=0, reused=0, done=0, cancelled=False)
    progress(**counts)
    durations = {}
    for key, video, track in work:
        if stopped():
            counts["cancelled"] = True
            break
        record, hit = check_one(video, track, records.get(key), deep=deep,
                                ffprobe=ffprobe, durations=durations)
        records[key] = record
        if processed is not None:
            processed.add(key)
        counts["reused" if hit else "checked"] += 1
        counts["done"] += 1
        progress(**counts)
    return counts
