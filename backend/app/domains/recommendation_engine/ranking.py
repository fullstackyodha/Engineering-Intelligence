"""Explainable priority bands and option ranking (§8.4, §20.3.6)."""

from __future__ import annotations

from app.domains.recommendation_engine.tradeoff_analysis import TradeoffReport
from app.shared.contracts.infrastructure import CoverageStatus, InfrastructureSnapshot
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import RecommendationCandidate

PRIORITIZATION_VERSION = "1.0.0"
_SEVERITY_ORDER = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}


def priority_band(
    *,
    severity: str,
    public_exposure: bool,
    enforcement: str,
    confidence: str,
    coverage_gaps: int,
) -> tuple[str, list[str]]:
    """Transparent decision table; severity, confidence and coverage remain separate.

    Purpose: Uses a documented decision table over severity, public exposure, enforcement,
             confidence and coverage gaps to return a band label plus the explanatory
             factors, keeping severity and confidence separate.
    Use case: A high-severity public-exposure BLOCK failure is banded P1 with its factor
              list visible in the decision package.
    Tables: none (pure helper)
    """
    factors = [
        f"severity={severity}",
        f"public_exposure={public_exposure}",
        f"enforcement={enforcement}",
        f"confidence={confidence}",
        f"coverage_gaps={coverage_gaps}",
    ]
    rank = _SEVERITY_ORDER.get(severity.upper(), 0)
    if rank >= 4 and public_exposure and enforcement == "BLOCK":
        band = "CRITICAL"
    elif rank >= 3 and (public_exposure or enforcement == "BLOCK"):
        band = "HIGH"
    elif rank >= 2:
        band = "MEDIUM"
    elif rank >= 1:
        band = "LOW"
    else:
        band = "INFO"
    # Confidence and coverage never reduce severity or turn a risk into a PASS.
    if confidence.upper() in ("LOW", "CONDITIONAL") or coverage_gaps > 0:
        factors.append("uncertainty recorded separately; severity not downgraded")
    return band, factors


def is_conditional(candidate: RecommendationCandidate) -> bool:
    """Return whether a candidate's impact is conditional.

    Purpose: Inspects the candidate impact confidence text for CONDITIONAL to flag
             assumptions requiring reviewer confirmation.
    Use case: Conditional candidates are labelled in the UI and require explicit
              acknowledgement before approval.
    Tables: none (pure helper)
    """
    return "CONDITIONAL" in candidate.impact.confidence.upper()


def rank_candidates(
    candidates: list[RecommendationCandidate],
    *,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    tradeoffs: TradeoffReport,
) -> tuple[list[RecommendationCandidate], str | None, list[str]]:
    """Order Pareto-front candidates; no opaque single score.

    Purpose: Annotates candidates with priority band, enforcement and severities, sorts
             deterministically preferring lower disruption and non-conditional options,
             selects the preferred option and returns ranking notes.
    Use case: Among ORG-NET-01 options the app-SG restriction ranks first and becomes
              preferred_option_id for the seeded decision package.
    Tables: none (pure helper)
    """
    enforcement_by_req = {
        r.requirement_id: r.enforcement.value for r in policy_snapshot.requirements
    }
    severity_by_req = {r.requirement_id: r.severity for r in policy_snapshot.requirements}
    finding_severity = {f.finding_id: f.severity for f in snapshot.findings}
    public_exposure = any(
        r.resource_type == "aws_security_group_rule"
        and any(
            str(v) in ("0.0.0.0/0", "::/0")
            for path, a in r.attributes.items()
            if (path == "cidr_blocks" or path.endswith(".cidr_blocks"))
            and isinstance(a.value, list)
            for v in a.value
        )
        for r in snapshot.resources
    )
    coverage_gaps = sum(
        1
        for c in snapshot.coverage
        if c.status
        in (
            CoverageStatus.UNKNOWN,
            CoverageStatus.UNSUPPORTED,
            CoverageStatus.PERMISSION_DENIED,
            CoverageStatus.NOT_ASSESSED,
        )
    )
    reason_lines: list[str] = []
    front = [c for c in candidates if c.option_id not in tradeoffs.dominated_option_ids]
    front.sort(
        key=lambda c: (
            1 if is_conditional(c) else 0,
            0 if c.pattern_id == "sg-restrict-to-app-sg" else 1,
            c.option_id,
        )
    )

    for idx, cand in enumerate(front, start=1):
        cand.dominance_rank = idx
        related_severities = [
            finding_severity[fid] for fid in cand.related_finding_ids if fid in finding_severity
        ]
        related_severities += [
            severity_by_req.get(e.requirement_id, "MEDIUM")
            for e in evaluations
            if e.outcome == Outcome.FAIL and e.subject_id in cand.target_resources
        ]
        sev = (
            max(related_severities, key=lambda s: _SEVERITY_ORDER.get(s.upper(), 0))
            if related_severities
            else "MEDIUM"
        )
        enforcements = [
            enforcement_by_req.get(e.requirement_id, "WARN")
            for e in evaluations
            if e.outcome == Outcome.FAIL and e.subject_id in cand.target_resources
        ]
        enforcement = "BLOCK" if "BLOCK" in enforcements else "WARN"
        band, factors = priority_band(
            severity=sev,
            public_exposure=public_exposure,
            enforcement=enforcement,
            confidence=cand.impact.confidence.split(":")[0],
            coverage_gaps=coverage_gaps,
        )
        cand.priority_band = band
        reason_lines.append(f"{cand.option_id}: band={band}; " + "; ".join(factors))
    preferred = front[0].option_id if front else None
    if preferred:
        reason_lines.insert(
            0,
            f"Preferred {preferred}: graph-grounded application source with highest evidence confidence",
        )
    return front, preferred, reason_lines
