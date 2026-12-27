"""Qualitative trade-off and Pareto dominance analysis without numeric weights (§8.4)."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.shared.contracts.recommendation import RecommendationCandidate

# Ordinal qualitative levels used only to check strict dominance; never added into a score.
_LEVELS = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
_DIMENSION_LEVELS: dict[str, dict[str, tuple[int, ...]]] = {
    # Each tuple is (security, compliance, reliability, maintainability, operations,
    #                 change_risk, effort, confidence); higher is better.
    "sg-restrict-to-app-sg": {"levels": (2, 2, 2, 2, 2, 1, 2, 2)},
    "sg-restrict-to-private-cidr": {"levels": (1, 2, 1, 1, 1, 2, 2, 1)},
}


@dataclass
class TradeoffReport:
    dominated_option_ids: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)


def _levels(pattern_id: str) -> tuple[int, ...]:
    """Return the qualitative dimension levels for a remediation pattern.

    Purpose: Looks up the per-dimension ordinal levels table for a pattern, defaulting to
             neutral levels when unknown.
    Use case: Tradeoff comparisons use explicit dimension levels rather than a composite
              score.
    Tables: none (pure helper)
    """
    entry = _DIMENSION_LEVELS.get(pattern_id)
    return entry["levels"] if entry else (1,) * 8


def analyze_tradeoffs(candidates: list[RecommendationCandidate]) -> TradeoffReport:
    """Summarise tradeoffs across candidate options.

    Purpose: Groups candidates by pattern, records per-dimension ordering notes and
             identifies dominated or conditional alternatives for the decision package.
    Use case: The decision package explains why the app-SG option is preferred over the
              broader private-CIDR alternative.
    Tables: none (pure helper)
    """
    report = TradeoffReport()
    seen_patterns: set[str] = set()
    for cand in candidates:
        if cand.pattern_id in seen_patterns:
            continue
        seen_patterns.add(cand.pattern_id or "")
        report.notes.append(f"{cand.option_id}: {cand.summary}")
        report.notes.append(
            f"  Trade-offs — security: {cand.impact.security}; reliability: {cand.impact.reliability}; "
            f"change risk: {cand.impact.change_risk}; confidence: {cand.impact.confidence}"
        )
    for a in candidates:
        for b in candidates:
            if a.option_id == b.option_id:
                continue
            va, vb = _levels(a.pattern_id or ""), _levels(b.pattern_id or "")
            if all(x >= y for x, y in zip(va, vb, strict=True)) and any(
                x > y for x, y in zip(va, vb, strict=True)
            ):
                report.dominated_option_ids.add(b.option_id)
    return report
