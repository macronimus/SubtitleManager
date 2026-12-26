"""Read-only sidecar checks. Findings contain counts and hashes, never dialogue."""
from codecs import BOM_UTF8
from collections import Counter
import hashlib
from pathlib import Path
import re
import time

import srt
from pysubs2 import SSAFile

if __package__:
    from . import subtitle_quality as quality
else:
    import subtitle_quality as quality

VERSION = 2
MAX_BYTES = 8 * 1024 * 1024
SETTLE_SECONDS = 60
SRT_TIME = r"\d{2}:[0-5]\d:[0-5]\d[,.]\d{3}"
SRT_PAIR = re.compile(rf"^({SRT_TIME})([ \t]+-->[ \t]+)({SRT_TIME})[ \t]*\r?$", re.M)


def identity(path):
    stat = Path(path).stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns]


def finding(status, reason, action="review", **evidence):
    return dict(status=status, reason=reason, action=action, evidence=evidence)


def read_stable(path, expected=None, *, now=None):
    """Return bytes only if a regular, bounded file remained stable throughout the read."""
    path = Path(path)
    before = identity(path)
    if path.is_symlink() or not path.is_file() or before[2] > MAX_BYTES:
        raise ValueError("unsupported_file")
    if (expected is not None and before != expected
            or (time.time() if now is None else now) - before[3] / 1e9 < SETTLE_SECONDS):
        raise ValueError("in_transit")
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) != before[2] or identity(path) != before:
        raise ValueError("in_transit")
    return raw


def analyze(path, language, duration=None, *, expected=None, now=None):
    fmt = Path(path).suffix.lower()[1:]
    if fmt not in {"srt", "ass", "ssa"}:
        return finding("review", "unsupported_format", "inspect")
    try:
        raw = read_stable(path, expected, now=now)
    except OSError:
        return finding("pending", "unavailable", "retry")
    except ValueError as exc:
        if str(exc) == "in_transit":
            return finding("pending", "in_transit", "retry")
        return finding("review", "unsupported_file", "inspect")
    return analyze_bytes(raw, fmt, language, duration)


def parse(text, fmt):
    """Return seconds and plain text. Reject silent partial parsing."""
    if fmt == "srt":
        cues = [(c.start.total_seconds(), c.end.total_seconds(), c.content) for c in srt.parse(text)]
        if len(cues) != text.count("-->"):
            raise ValueError("ambiguous timestamp count")
        return cues
    # pysubs2 can silently substitute default fields for truncated rows.
    rows = re.findall(r"(?im)^[ \t]*Dialogue\s*:(.*)$", text)
    for row in rows:
        fields = row.split(",", 9)
        if len(fields) != 10 or not all(re.fullmatch(r"\d+:[0-5]\d:[0-5]\d\.\d{2}", v.strip())
                                       for v in fields[1:3]):
            raise ValueError("incomplete dialogue row")
    events = SSAFile.from_string(text, format_=fmt)
    cues = [(c.start / 1000, c.end / 1000, c.plaintext) for c in events if not c.is_comment]
    if len(cues) != len(rows):
        raise ValueError("partial ASS")
    return cues


def reversed_cue(text, cues, index):
    """Only a single transposed SRT pair bounded by two ordered neighbours."""
    pairs = list(SRT_PAIR.finditer(text))
    if len(pairs) != len(cues) or not 0 < index < len(cues) - 1:
        return None
    start, end, _ = cues[index]
    if not (cues[index-1][1] <= end < start <= cues[index+1][0] and .25 <= start-end <= 8):
        return None
    match = pairs[index]
    return text[:match.start(1)] + match[3] + match[2] + match[1] + text[match.end(3):]


def analyze_bytes(raw, fmt, language, duration=None):
    encoding = quality._encoding(raw, language)
    if raw.startswith(BOM_UTF8 * 2):
        extra = 1
        while raw.startswith(BOM_UTF8, (extra + 1) * len(BOM_UTF8)):
            extra += 1
        corrected = raw[extra * len(BOM_UTF8):]
        if encoding == "utf-8-sig" and _check(corrected, fmt, language, duration, encoding)["status"] == "healthy":
            result = finding("confirmed", "duplicate_bom", "repair", extra=extra)
        else:
            result = finding("review", "duplicate_bom", extra=extra)
    else:
        result = _check(raw, fmt, language, duration, encoding)
    result.update(digest=hashlib.sha256(raw).hexdigest(), encoding=encoding)
    return result


def _check(raw, fmt, language, duration, encoding):
    if not raw.strip():
        return finding("confirmed", "empty", "replace", bytes=len(raw))
    try:
        text = raw.decode(encoding or "utf-8")
    except UnicodeError:
        return finding("review", "uncertain_encoding")
    if re.search(r"[\x00-\x08\x0e-\x1f\ufffd]|[ÃÂÄÅ][\x80-\xbf]", text):
        return finding("review", "damaged_text")
    if not text.strip():
        return finding("confirmed", "empty", "replace", bytes=len(raw))
    try:
        cues = parse(text, fmt)
    except (srt.SRTParseError, ValueError, IndexError, KeyError, TypeError, OverflowError):
        # A misnamed supported format or a partial parse can contain useful text.
        if re.search(r"-->|(?im:^\s*(?:Dialogue:|\[Events\]|WEBVTT))", text):
            return finding("review", "partial_parse")
        return finding("confirmed", "malformed", "replace", bytes=len(raw))
    if not cues:
        if "[events]" in text.lower() or "-->" in text:
            return finding("review", "no_dialogue")
        return finding("confirmed", "malformed", "replace", bytes=len(raw))
    lines = [" ".join(re.sub(r"<[^>\n]*>|\{\\[^}\n]*\}", "", line).casefold().split())
             for _, _, line in cues]
    plain = "\n".join(lines)
    if not plain.strip():
        return finding("review", "no_dialogue", cues=len(cues))
    evidence = dict(cues=len(cues), first=cues[0][0], last=max(c[1] for c in cues))
    if quality._wrong_language(plain, language):
        # Strong evidence in independent sections. Closely related languages stay review-only.
        chunks = [lines[i*len(lines)//3:(i+1)*len(lines)//3] for i in range(3)]
        if len(set(lines)) >= 30 and all(quality._wrong_language(" ".join(part), language) for part in chunks):
            return finding("confirmed", "wrong_language", "replace", **evidence)
        return finding("review", "possible_wrong_language", **evidence)
    if language == "sl":
        terms = set(re.findall(r"[^\W\d_]+", plain))
        if len(terms.intersection({"što", "šta", "koji", "gdje", "ovdje", "zašto", "nisam", "lijepo",
                                   "netko", "uvijek", "tko", "biće", "ovde", "sada", "nešto"})) >= 3:
            return finding("review", "ambiguous_language", **evidence)
    invalid = [i for i, (start, end, _) in enumerate(cues) if start < 0 or end <= start]
    if invalid:
        if len(invalid) == 1 and fmt == "srt" and reversed_cue(text, cues, invalid[0]):
            return finding("confirmed", "reversed_time", "repair", cue=invalid[0]+1, **evidence)
        return finding("review", "invalid_time", count=len(invalid), **evidence)
    if duration and duration > 0:
        if evidence["last"] > duration + max(30, duration * .05):
            return finding("review", "beyond_video", duration=duration, **evidence)
        if duration >= 600 and evidence["last"] < duration * .7:
            return finding("review", "early_ending", duration=duration, **evidence)
    gaps = [b[0]-a[1] for a, b in zip(cues, cues[1:])]
    if gaps and min(gaps) < -.5:
        return finding("review", "overlap", seconds=round(-min(gaps), 3), **evidence)
    if gaps and max(gaps) > 300:
        return finding("review", "long_gap", seconds=round(max(gaps), 3), **evidence)
    if any(end - start > 60 for start, end, _ in cues):
        return finding("review", "long_cue", **evidence)
    if len(lines) >= 10 and max(Counter(lines).values()) > len(lines) * .5:
        return finding("review", "repeated_dialogue", **evidence)
    return finding("healthy", "valid", "none", **evidence)
