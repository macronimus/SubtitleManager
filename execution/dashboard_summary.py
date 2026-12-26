"""Pure aggregation helpers for the cached dashboard summary."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Sequence

from execution.subtitle_coverage import CoverageRules, coverage_status as subtitle_coverage


def _language_token(value: Any) -> str:
    return str(value or "").strip().lower()


def aggregate_library_coverage(
    media_items: Iterable[Mapping[str, Any]],
    desired_languages: Sequence[Any],
    rules: CoverageRules = CoverageRules(),
) -> Dict[str, Any]:
    """Count media and coverage by movie, episode, and video."""
    summary: Dict[str, Any] = {
        "total": 0,
        "movie": {"total": 0, "has": 0, "partial": 0, "missing": 0},
        "episode": {"total": 0, "has": 0, "partial": 0, "missing": 0},
        "video": {"total": 0, "has": 0, "partial": 0, "missing": 0},
    }
    for media in media_items:
        summary["total"] += 1
        kind = _language_token(media.get("type"))
        bucket = kind if kind in {"movie", "episode"} else "video"
        status = subtitle_coverage(media, desired_languages, rules)
        summary[bucket]["total"] += 1
        summary[bucket][status] += 1
    return summary


def aggregate_automation_queue(queue_records: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """Aggregate queue records into the established automation status shape."""
    summary = {
        "missing_backlog": _empty_queue_domain_summary(),
        "upgrade_candidates": _empty_queue_domain_summary(),
    }
    for record in queue_records:
        domain = str(record.get("queue_domain") or "")
        if domain not in summary:
            continue
        counts = summary[domain]
        bucket = str(record.get("eligibility_bucket") or "")
        if bucket == "eligible":
            counts["eligible_now_count"] += 1
        elif bucket == "blocked_backoff":
            counts["blocked_backoff_count"] += 1
        elif bucket == "blocked_age":
            counts["blocked_age_count"] += 1
        elif bucket == "retired":
            counts["retired_count"] += 1

    for counts in summary.values():
        counts["pending_total_count"] = (
            counts["eligible_now_count"]
            + counts["blocked_backoff_count"]
            + counts["blocked_age_count"]
        )
    return {
        **summary,
        "combined_pending_total_count": (
            summary["missing_backlog"]["pending_total_count"]
            + summary["upgrade_candidates"]["pending_total_count"]
        ),
    }


def _empty_queue_domain_summary() -> Dict[str, int]:
    return {
        "eligible_now_count": 0,
        "blocked_backoff_count": 0,
        "blocked_age_count": 0,
        "retired_count": 0,
        "pending_total_count": 0,
    }
