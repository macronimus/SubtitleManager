"""Lossless timestamp transforms. All other bytes, including line endings, survive."""
import hashlib
import json
from pathlib import Path
import re
import srt

from execution import subtitle_edits as edits, subtitle_health as health
from execution.subtitle_coverage import language_key
from execution.subtitle_quality import _encoding

MAX_SHIFT = 300_000
CLOCK = r"(?:\d{2}:)?[0-5]\d:[0-5]\d[,.]\d{3}"
PAIR = re.compile(rf"^({CLOCK})[ \t]+-->[ \t]+({CLOCK})(?=[ \t\r\n]|$)", re.M)
ASS = re.compile(r"(?im)^Dialogue:[^,\n]*,(\d:[0-5]\d:[0-5]\d\.\d{2}),(\d:[0-5]\d:[0-5]\d\.\d{2}),")


def version(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True).encode()).hexdigest()


def snapshot(video, entry):
    path = entry["path"]
    row = dict(video=video, path=path, language=language_key(entry.get("language") or ""),
               video_id=health.identity(video), file_id=health.identity(path),
               bad_sync=bool(entry.get("bad_sync")))
    raw = health.read_stable(path, row["file_id"], now=float("inf"))
    row["digest"] = hashlib.sha256(raw).hexdigest()
    row["version"] = version(row)
    return row, raw


def decode(raw, language):
    codec = _encoding(raw, language)
    if not codec:
        raise ValueError("Unknown subtitle encoding")
    text = raw.decode(codec)
    if "\x00" in text or "\ufffd" in text or edits.encode(text, raw, codec) != raw:
        raise ValueError("Cannot preserve the subtitle encoding")
    return text, codec


def milliseconds(stamp):
    head, fraction = re.split("[.,]", stamp)
    total = 0
    for part in head.split(":"):
        total = total * 60 + int(part)
    return total * 1000 + int(fraction.ljust(3, "0"))


def clock(value, template="00:00:00.000"):
    value = round(value)
    if value < 0:
        raise ValueError("A subtitle would start before the video")
    centis = len(template.rsplit(".", 1)[-1]) == 2
    if centis:
        value = (value+5)//10*10
    hours, remainder = divmod(value, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, ms = divmod(remainder, 1000)
    if hours > (9 if centis else 99):
        raise ValueError("Time exceeds subtitle format range")
    if centis:
        return f"{hours}:{minutes:02}:{seconds:02}.{ms//10:02}"
    hour = f"{hours:02}:" if hours or template.count(":") == 2 else ""
    return f"{hour}{minutes:02}:{seconds:02}{template[-4]}{ms:03}"


def _parsed(text, fmt):
    try:
        return health.parse(text, fmt)
    except (srt.SRTParseError, TypeError, KeyError, IndexError, OverflowError) as exc:
        raise ValueError("Invalid subtitle syntax") from exc


def timing_pairs(text, fmt):
    if fmt in ("ass", "ssa"):
        pairs = list(ASS.finditer(text))
        count = len(_parsed(text, fmt))
    elif fmt in ("srt", "vtt"):
        pairs = list(PAIR.finditer(text))
        count = len(_parsed(text, fmt)) if fmt == "srt" else text.count("-->")
        if fmt == "vtt" and ("X-TIMESTAMP-MAP" in text or re.search(r"<\d\d:\d\d", text)):
            raise ValueError("Embedded WebVTT timestamps require review")
    else:
        raise ValueError("Unsupported timing format")
    if not pairs or len(pairs) != count:
        raise ValueError("Cannot identify every caption timestamp")
    for pair in pairs:
        if milliseconds(pair[1]) >= milliseconds(pair[2]):
            raise ValueError("Invalid subtitle interval")
    return pairs


def transform(raw, row, offset_ms, ratio=1.0, duration=None):
    if abs(offset_ms) > MAX_SHIFT or not .9 <= ratio <= 1.1:
        raise ValueError("Correction out of range")
    fmt = Path(row["path"]).suffix.lower()[1:]
    text, codec = decode(raw, row["language"])
    pairs = timing_pairs(text, fmt)
    pieces, pos = [], 0
    for pair in pairs:
        for index in (1, 2):
            new_time = milliseconds(pair[index]) * ratio + offset_ms
            if duration and new_time > duration*1000 + 1000:
                raise ValueError("Correction runs past the video")
            pieces.extend([text[pos:pair.start(index)], clock(new_time, pair[index])])
            pos = pair.end(index)
    result = "".join(pieces) + text[pos:]
    if len(timing_pairs(result, fmt)) != len(pairs):
        raise ValueError("Correction changed cue count")
    return edits.encode(result, raw, codec)


def playback(path, raw, language):
    text, _ = decode(raw, language)
    fmt = Path(path).suffix.lower()[1:]
    if fmt == "vtt":
        return text if text.startswith("WEBVTT") else "WEBVTT\n\n" + text
    lines = ["WEBVTT", ""]
    for start, end, content in _parsed(text, fmt):
        lines.extend([clock(start*1000) + " --> " + clock(end*1000), content, ""])
    return "\n".join(lines) + "\n"
