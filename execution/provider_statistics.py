"""Bounded provider trends. Persist counters and opaque operation IDs only."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import re

RETENTION = 90
MAX_BUCKETS = 8192
MAX_RECEIPTS = 20000
ERRORS = {"authentication", "dns", "timeout", "network", "rate_limit", "provider_error", "other"}
REASONS = set(("score fps forced language machine_translated media_type episode season series title year "
               "external_id release_episode release_year missing_episode invalid_metadata bad_sync "
               "content_language duplicate invalid_content invalid_encoding invalid_timing replacement_format").split())


def _language(value):
    token = str(value or "").lower()
    return token if re.fullmatch(r"[a-z]{2,3}(-[a-z]{2,4})?", token) else "und"


def _increments(event, language, operation):
    """Count a multilingual provider call once overall and once per requested language."""
    stage, outcome = event.get("stage"), event.get("outcome")
    if stage in {"published", "reported"}:
        return {"saved" if stage == "published" else "bad_sync": 1}
    if stage == "save":  # publication intents, including conflict approval, own save counts
        return {}
    if outcome in {"skipped", "cooldown_skip"}:
        return {"cooldown" if outcome == "cooldown_skip" or event.get("reason") == "cooldown" else "unsupported": 1}
    if operation != "normal":
        return {operation: 1} if stage == "search" else {}
    row = Counter()
    if stage == "search":
        row["attempts"] += 1
        row["search_ms"] += round(event.get("duration_seconds", 0) * 1000)
        if outcome == "success":
            counts = event.get("language_counts") or {}
            matches = counts.get(language, 0) if language != "*" else event.get("candidate_count", 0)
            row["matched" if matches else "empty"] += 1
    elif stage == "download":
        row["fetches"] += 1
        if event.get("content_downloaded"):
            row["fetched"] += 1
    elif stage == "selection":
        row["eligible"] += int(event.get("eligible") or 0)
        for key, count in (event.get("reasons") or {}).items():
            row["reject_" + (key if key in REASONS else "other")] += int(count)
    if outcome == "error":
        kind = event.get("kind")
        if kind == "invalid_content":
            row["reject_invalid_content"] += 1
        else:
            row["error_" + (kind if kind in ERRORS else "other")] += 1
    return row


def accumulate(state, events, receipt, *, operation="normal", today=None):
    today = today or date.today()
    key = hashlib.sha256(str(receipt).encode()).hexdigest()[:32]
    receipts = state.setdefault("receipts", {})
    if key in receipts:
        return False
    cutoff = (today - timedelta(days=RETENTION - 1)).isoformat()
    days = state.setdefault("days", {})
    day = today.isoformat()
    if day not in days:
        for old in [stamp for stamp in days if stamp < cutoff]:
            del days[old]
        for old in [token for token, stamp in receipts.items() if stamp < cutoff]:
            del receipts[old]
    buckets = days.setdefault(day, {})
    for event in events:
        provider = str(event.get("provider") or "").lower()
        if not re.fullmatch(r"[a-z0-9_-]{1,60}", provider):
            continue
        media = event.get("media")
        if media not in {"movie", "episode"}:
            media = "video"
        languages = {_language(lang) for lang in event.get("languages") or []}
        for language in ["*", *sorted(languages)]:
            group = "|".join((provider, media, language))
            if len(buckets) >= MAX_BUCKETS and group not in buckets:
                continue
            delta = _increments(event, language, operation)
            if delta:
                row = buckets.setdefault(group, {})
                for field, amount in delta.items():
                    row[field] = row.get(field, 0) + amount
    receipts[key] = day
    if len(receipts) > MAX_RECEIPTS:
        del receipts[next(iter(receipts))]
    return True


def _warning(rows, totals):
    for kind in ("authentication", "dns", "rate_limit", "timeout", "network", "provider_error", "other"):
        if totals["error_" + kind] >= 3 and totals["error_" + kind] * 4 >= max(1, totals["attempts"]):
            return kind
    # Compare complete days, requiring repeated evidence in both windows.
    old, recent = rows[:-3], rows[-3:]
    def rate(group):
        counts = sum(group, Counter())
        n = counts["matched"] + counts["empty"]
        active = sum(bool(r["matched"] + r["empty"]) for r in group)
        return counts["matched"] / n if n >= 10 and active >= 2 else None
    before, after = rate(old), rate(recent)
    if before is not None and after is not None and before >= .4 and after < before / 2:
        return "match_drop"
    return None


def report(state, period, language="*", media="all", *, alerts=True, today=None):
    today = today or date.today()
    totals = defaultdict(Counter)
    daily = defaultdict(lambda: defaultdict(Counter))
    languages = set()
    for offset in range(period):
        day = (today - timedelta(days=offset)).isoformat()
        for key, counts in state.get("days", {}).get(day, {}).items():
            provider, kind, lang = key.split("|")
            if lang != "*":
                languages.add(lang)
            if lang != language or media not in ("all", kind):
                continue
            totals[provider].update(counts)
            daily[provider][offset].update(counts)
    items = []
    for provider, row in sorted(totals.items()):
        complete = [daily[provider][i] for i in range(period - 1, 0, -1)]
        items.append({
            "provider": provider,
            **{name: row[name] for name in ("attempts", "empty", "matched", "eligible", "fetches",
                                            "fetched", "saved", "bad_sync", "unsupported", "cooldown",
                                            "probe", "preview", "browse")},
            "mean_ms": round(row["search_ms"] / row["attempts"]) if row["attempts"] else None,
            "rejections": {k[7:]: v for k, v in row.items() if k.startswith("reject_")},
            "failures": {k[6:]: v for k, v in row.items() if k.startswith("error_")},
            "warning": _warning(complete, row) if alerts else None,
        })
    return {"items": items, "languages": sorted(languages), "retention_days": RETENTION}
