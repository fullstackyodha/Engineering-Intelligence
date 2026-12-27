"""Qualitative impact assessment across the dimensions in §8.4."""

from __future__ import annotations

from dataclasses import dataclass

from app.shared.contracts.recommendation import ImpactDimensions, RecommendationCandidate

IMPACT_VERSION = "1.0.0"


@dataclass(frozen=True)
class ImpactProfile:
    security: str
    compliance: str
    cost: str
    reliability: str
    performance: str
    maintainability: str
    operations: str
    change_risk: str
    effort: str
    confidence: str


def assess_impact(pattern_id: str, *, conditional: bool = False) -> ImpactDimensions:
    """Deterministic, evidence-bounded qualitative impact; never an opaque score.

    Purpose: Maps a pattern id to bounded qualitative availability, security, operational
             and blast-radius statements (marked conditional when assumptions apply)
             without inventing numeric scores.
    Use case: The app-SG candidate reports reduced exposure with a conditional
              availability note instead of an opaque risk number.
    Tables: none (pure helper)
    """
    if pattern_id == "sg-restrict-to-app-sg":
        profile = ImpactProfile(
            security="High: removes unrestricted database ingress and scopes source to the application SG",
            compliance="Satisfies mandatory ingress policy using declared graph evidence",
            cost="None expected; security group rule attribute change only",
            reliability="Low risk: in-place rule update; no instance replacement expected",
            performance="No direct throughput impact",
            maintainability="High: explicit typed SG reference documents the application dependency",
            operations="Minimal: verify application connectivity after human-approved deployment",
            change_risk="Low: single rule update; couples DB ingress to ECS task SG lifecycle",
            effort="Low: one Terraform block change plus review",
            confidence="HIGH when application SG and application-to-database relation are graph-proven",
        )
    elif pattern_id == "sg-restrict-to-private-cidr":
        profile = ImpactProfile(
            security="Medium: narrows ingress to a declared private CIDR, removing public exposure",
            compliance="Satisfies mandatory ingress policy if the CIDR is non-public",
            cost="None expected",
            reliability="Conditional: CIDR-based access can drift if application subnets change",
            performance="No direct throughput impact",
            maintainability="Lower than SG reference: CIDR must be kept in sync with subnet design",
            operations="Additional CIDR maintenance and connectivity verification required",
            change_risk="Low: in-place rule update with no cross-tier SG coupling; may block app if CIDR is incomplete",
            effort="Low: one Terraform block change plus network-design review",
            confidence="MEDIUM: requires explicit confirmation that the network design supports CIDR access",
        )
    else:
        profile = ImpactProfile(
            security="Improves declared control state for the targeted requirement",
            compliance="Intended to satisfy the corresponding policy requirement after re-evaluation",
            cost="Depends on the affected resource; no cost data asserted without usage evidence",
            reliability="Requires plan inspection before approval",
            performance="No performance impact asserted without workload evidence",
            maintainability="Improves explicit configuration where the attribute is declared",
            operations="Requires human review and post-change verification",
            change_risk="Requires plan inspection for create/update/replace/destroy actions",
            effort="Low to medium depending on resource immutability",
            confidence="MEDIUM: based on declared Terraform attributes and source location",
        )
    if conditional:
        profile = ImpactProfile(
            security=profile.security,
            compliance=profile.compliance + " (conditional)",
            cost=profile.cost,
            reliability=profile.reliability,
            performance=profile.performance,
            maintainability=profile.maintainability,
            operations=profile.operations,
            change_risk=profile.change_risk,
            effort=profile.effort,
            confidence="CONDITIONAL: unmet preconditions must be confirmed by a reviewer",
        )
    return ImpactDimensions(**profile.__dict__)


def attach_impact(
    candidate: RecommendationCandidate, *, pattern_id: str, conditional: bool = False
) -> None:
    """Attach the impact profile to a recommendation candidate.

    Purpose: Calls assess_impact and assigns the result to candidate.impact.
    Use case: Ranked options in the decision package carry transparent impact wording for
              reviewers.
    Tables: none (pure helper)
    """
    candidate.impact = assess_impact(pattern_id, conditional=conditional)
