"""Numbers for the metrics dashboard: how often CI fails, how fast it gets fixed, and how good the agent is."""

import statistics
import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Approval,
    FailureEvent,
    Incident,
    LLMUsage,
    PatchProposal,
    PipelineRun,
    PullRequest,
)
from app.services.flaky import flaky_tests

FAILED = {"failure", "timed_out", "startup_failure"}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _days(since: datetime, days: int) -> list[date]:
    start = since.date()
    return [start + timedelta(days=i) for i in range(days + 1)]


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def _recurring_entry(e: dict[str, Any], latest: Incident | None) -> dict[str, Any]:
    return {
        "fingerprint": e["fingerprint"],
        "failures": e["count"],
        "incidents": len(e["incidents"]),
        "error": (e["error"] or "")[:200],
        "latest_incident_id": str(latest.id) if latest else None,
        "repo": latest.repository.full_name if latest else None,
    }


def compute_metrics(session: Session, days: int = 30, repository_id: uuid.UUID | None = None) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=days)

    def scoped(q: Any, column: Any) -> Any:
        return q.where(column == repository_id) if repository_id else q

    runs = session.execute(
        scoped(
            select(PipelineRun.conclusion, PipelineRun.created_at).where(PipelineRun.created_at >= since),
            PipelineRun.repository_id,
        )
    ).all()
    failed_runs = [r for r in runs if r.conclusion in FAILED]

    incidents = session.scalars(
        scoped(select(Incident).where(Incident.created_at >= since), Incident.repository_id)
    ).all()
    resolved = session.scalars(
        scoped(
            select(Incident).where(Incident.resolved_at.is_not(None), Incident.resolved_at >= since),
            Incident.repository_id,
        )
    ).all()
    hours = [
        (_aware(i.resolved_at) - _aware(i.created_at)).total_seconds() / 3600
        for i in resolved
        if i.resolved_at and i.outcome not in {"patch_rejected"}
    ]
    fixed_by_pr = [
        (_aware(i.resolved_at) - _aware(i.created_at)).total_seconds() / 3600
        for i in resolved
        if i.resolved_at and i.outcome == "fixed_by_pr"
    ]

    decisions = Counter(
        session.scalars(
            scoped(
                select(Approval.decision).join(Incident, Incident.id == Approval.incident_id),
                Incident.repository_id,
            ).where(Approval.created_at >= since)
        ).all()
    )
    patches = session.scalars(
        scoped(
            select(PatchProposal.validation_status)
            .join(Incident, Incident.id == PatchProposal.incident_id)
            .where(PatchProposal.created_at >= since),
            Incident.repository_id,
        )
    ).all()
    validation = Counter(patches)
    prs = session.scalars(
        scoped(
            select(PullRequest).join(Incident, Incident.id == PullRequest.incident_id),
            Incident.repository_id,
        ).where(PullRequest.created_at >= since)
    ).all()

    usage = session.execute(
        scoped(select(LLMUsage.tokens, LLMUsage.created_at).where(LLMUsage.created_at >= since), LLMUsage.repository_id)
    ).all()

    # daily series
    series: dict[date, dict[str, int]] = defaultdict(lambda: {"runs": 0, "failures": 0, "incidents": 0, "tokens": 0})
    for r in runs:
        d = _aware(r.created_at).date()
        series[d]["runs"] += 1
        series[d]["failures"] += r.conclusion in FAILED
    for i in incidents:
        series[_aware(i.created_at).date()]["incidents"] += 1
    for u in usage:
        series[_aware(u.created_at).date()]["tokens"] += u.tokens

    # recurring failures: fingerprints seen most often in the window
    recurring_rows = session.execute(
        scoped(
            select(FailureEvent.fingerprint, FailureEvent.incident_id, FailureEvent.primary_error)
            .join(PipelineRun, PipelineRun.id == FailureEvent.run_id)
            .where(FailureEvent.created_at >= since, FailureEvent.fingerprint.is_not(None)),
            PipelineRun.repository_id,
        )
    ).all()
    by_fp: dict[str, dict[str, Any]] = {}
    for fp, incident_id, error in recurring_rows:
        entry = by_fp.setdefault(fp, {"fingerprint": fp, "count": 0, "incidents": set(), "error": error})
        entry["count"] += 1
        if incident_id:
            entry["incidents"].add(incident_id)
    recurring = sorted((e for e in by_fp.values() if e["count"] > 1), key=lambda e: e["count"], reverse=True)[:8]
    latest_incident = {}
    for e in recurring:
        latest = session.scalars(
            select(Incident).where(Incident.fingerprint == e["fingerprint"]).order_by(Incident.created_at.desc())
        ).first()
        latest_incident[e["fingerprint"]] = latest

    reviewed = decisions.get("approve", 0) + decisions.get("reject", 0)
    validated = validation.get("verified", 0) + validation.get("failed", 0)
    flaky = flaky_tests(session, repository_id, days=days)
    return {
        "days": days,
        "runs": {
            "total": len(runs),
            "failed": len(failed_runs),
            "failure_rate": _rate(len(failed_runs), len(runs)),
        },
        "incidents": {
            "total": len(incidents),
            "by_category": dict(Counter(i.category or "unknown" for i in incidents).most_common()),
            "by_outcome": dict(Counter(i.outcome for i in resolved if i.outcome).most_common()),
            "open": sum(1 for i in incidents if i.resolved_at is None),
        },
        "mttr_hours": {
            "median": round(statistics.median(hours), 2) if hours else None,
            "mean": round(statistics.fmean(hours), 2) if hours else None,
            "fixed_by_pr_median": round(statistics.median(fixed_by_pr), 2) if fixed_by_pr else None,
            "resolved": len(hours),
        },
        "reviews": {
            "approved": decisions.get("approve", 0),
            "rejected": decisions.get("reject", 0),
            "regenerated": decisions.get("regenerate", 0),
            "acceptance_rate": _rate(decisions.get("approve", 0), reviewed),
            "prs_opened": len(prs),
            "prs_merged": sum(1 for p in prs if p.merged),
        },
        "validation": {
            "verified": validation.get("verified", 0),
            "failed": validation.get("failed", 0),
            "not_validated": sum(v for k, v in validation.items() if k not in {"verified", "failed"}),
            "pass_rate": _rate(validation.get("verified", 0), validated),
        },
        "tokens": {
            "total": sum(u.tokens for u in usage),
            "per_incident": round(sum(u.tokens for u in usage) / len(incidents)) if incidents else None,
        },
        "flaky_tests": len(flaky),
        "recurring": [_recurring_entry(e, latest_incident.get(e["fingerprint"])) for e in recurring],
        "daily": [
            {"date": d.isoformat(), **series.get(d, {"runs": 0, "failures": 0, "incidents": 0, "tokens": 0})}
            for d in _days(since, days)
        ],
    }
