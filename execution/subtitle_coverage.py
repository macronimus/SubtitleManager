"""Evaluate language coverage from scan evidence without touching media files."""
from dataclasses import dataclass
from functools import lru_cache

try:
    from execution.subtitle_language import is_unresolved_language, normalize_language_code_for_template
except ImportError:  # Standalone scan worker.
    from subtitle_language import is_unresolved_language, normalize_language_code_for_template


@dataclass(frozen=True)
class CoverageRules:
    external_text: bool = True
    embedded_text: bool = True
    pgs: bool = False
    vobsub: bool = False
    hearing_impaired: bool = True
    forced: bool = False

    def __post_init__(self):
        if not (self.external_text or self.embedded_text or self.pgs or self.vobsub):
            raise ValueError("Select at least one source for full subtitles.")


@lru_cache(maxsize=256)
def language_key(value: str) -> str:
    """Normalize aliases while preserving an explicitly requested region."""
    if is_unresolved_language(value):
        return ""
    normalized = normalize_language_code_for_template(value) or value
    return normalized.strip().lower().replace("_", "-")


def language_matches(available: str, requested: str) -> bool:
    a, b = language_key(available), language_key(requested)
    return bool(a and b and (a == b or a.startswith(b + "-") or b.startswith(a + "-")))


def has_language(available, requested):
    key = language_key(requested)
    return key in available or any(language_matches(lang, key) for lang in available)


@dataclass(frozen=True)
class Coverage:
    status: str
    reason: str


def external_coverage(entry: dict, rules: CoverageRules) -> Coverage:
    flags = entry.get("normalized_flags") or ()
    if entry.get("bad_sync"):
        return Coverage("recovery", "bad_sync")
    if entry.get("health_problem"):
        return Coverage("recovery", "health_problem")
    if not rules.external_text:
        return Coverage("missing", "external_disabled")
    if "forced" in flags and not rules.forced:
        return Coverage("missing", "forced")
    if "hi" in flags and not rules.hearing_impaired:
        return Coverage("missing", "hearing_impaired")
    # A .sub sidecar may be MicroDVD text or the bitmap part of VobSub.
    if str(entry.get("path") or "").lower().endswith((".sub", ".idx")):
        return Coverage("review", "unknown_codec")
    return Coverage("covered", "external_text")


def embedded_coverage(track: dict, rules: CoverageRules) -> Coverage:
    if track.get("forced") and not rules.forced:
        return Coverage("missing", "forced")
    if track.get("hearing_impaired") and not rules.hearing_impaired:
        return Coverage("missing", "hearing_impaired")
    codec = track.get("codec")
    if track.get("kind") == "text":
        if not rules.embedded_text:
            return Coverage("missing", "embedded_disabled")
        reason = "embedded_text"
    elif track.get("kind") == "image":
        if not ((codec == "pgs" and rules.pgs) or (codec == "vobsub" and rules.vobsub)):
            return Coverage("missing", "bitmap")
        reason = codec
    else:
        return Coverage("review", "unknown_codec")
    if (not rules.forced and track.get("forced") is None) or (
        not rules.hearing_impaired and track.get("hearing_impaired") is None
    ):
        return Coverage("review", "unknown_flags")
    return Coverage("covered", reason)


def evaluate_coverage(media: dict, rules: CoverageRules = CoverageRules(), *,
                      include_external: bool = True) -> dict[str, Coverage]:
    """Prefer a usable alternative. Never let a summary mask a known exclusion."""
    result = {}
    priority = {"missing": 0, "recovery": 1, "review": 2, "covered": 3}

    def record(language, evidence):
        key = language_key(str(language or ""))
        if key and (key not in result or priority[evidence.status] > priority[result[key].status]):
            result[key] = evidence

    for track in media.get("embedded_subtitle_tracks") or ():
        if isinstance(track, dict):
            record(track.get("language"), embedded_coverage(track, rules))
    for language in media.get("embedded_subtitle_languages") or ():
        key = language_key(str(language or ""))
        if key and key not in result:
            result[key] = Coverage("review", "language_only")

    if include_external:
        for entry in media.get("subtitles") or ():
            if isinstance(entry, dict) and entry.get("source") != "embedded":
                record(entry.get("language"), external_coverage(entry, rules))
        for language in media.get("subtitle_languages") or ():
            key = language_key(str(language or ""))
            if key and key not in result:
                result[key] = Coverage("review", "language_only")
    return result


def present_languages(media, rules=CoverageRules(), *, include_external=True):
    """Keep ambiguous evidence out of unattended downloads pending a reliable probe."""
    coverage = evaluate_coverage(media, rules, include_external=include_external)
    return {key for key, finding in coverage.items() if finding.status in ("covered", "review")}


def bad_sync_targets(media, requested, rules):
    """Only a missing language can nominate its marked local file for recovery."""
    marked = [row for row in media.get("subtitles") or ()
              if isinstance(row, dict) and row.get("bad_sync") and row.get("path")
              and (row.get("source") or "local") == "local"
              and "forced" not in (row.get("normalized_flags") or ())]
    if not marked:
        return {}
    present = present_languages(media, rules)
    targets = {}
    for language in requested:
        if has_language(present, language):
            continue
        matching = [row for row in marked if language_matches(row.get("language"), language)]
        if matching:
            # One successful replacement satisfies the language. Leave other marks untouched.
            entry = min(matching, key=lambda row: row["path"])
            targets[language] = {"path": entry["path"], "fingerprint": entry.get("bad_sync_fingerprint")}
    return targets


def coverage_status(media, desired_languages, rules=CoverageRules()):
    desired = {language_key(value) for value in desired_languages} - {""}
    available = present_languages(media, rules)
    if not desired:
        return "has" if available or media.get("has_subtitle") else "missing"
    matched = {key for key in desired if has_language(available, key)}
    return "has" if matched == desired else "partial" if matched else "missing"
