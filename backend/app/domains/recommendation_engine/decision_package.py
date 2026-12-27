"""Assemble the reproducible decision package (§8.5, §9.1, §20.4.4 step 13)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.recommendation import DecisionPackageRecord, RecommendationRecord
from app.domains.ai_intelligence.recommendation_enrichment import RecommendationEnrichment
from app.domains.recommendation_engine.ranking import PRIORITIZATION_VERSION
from app.domains.recommendation_engine.remediation_patterns import PATTERN_VERSION
from app.domains.recommendation_engine.validation import ValidationOutcome
from app.shared.contracts.ai import ClaimVerificationRecord, ReasoningResult
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import (
    DecisionPackage,
    RecommendationCandidate,
    RecommendationDecision,
)
from app.shared.versioning import CONTRACT_SCHEMA_VERSION, sha256_canonical


def build_decision_package(
    db: Session,
    *,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    ai_result: ReasoningResult | None,
    claim_verifications: list[ClaimVerificationRecord],
    validation: ValidationOutcome,
    options: list[RecommendationCandidate],
    preferred_option_id: str | None,
    enrichment: RecommendationEnrichment | None = None,
) -> DecisionPackage:
    """Assemble and upsert the reproducible decision package payload.

    Purpose: Combines the policy snapshot outcomes, verified AI claims, recommendation
             options, remediation patches, validation result, versions and advisory
             enrichment into a DecisionPackage and inserts or updates the single
             decision_packages row for the analysis.
    Use case: At the end of assessment the seeded analysis gets one decision package
              containing ORG-NET-01 outcomes, the rds.tf:46 patch and version provenance
              that the console and CLI read.
    Tables: decision_packages, recommendations
    """
    row = (
        db.execute(
            select(RecommendationRecord).where(
                RecommendationRecord.analysis_id == snapshot.metadata.analysis_id,
                RecommendationRecord.recommendation_id.is_not(None),
            )
        )
        .scalars()
        .first()
    )
    decision = RecommendationDecision(
        recommendation_id=row.recommendation_id
        if row
        else f"rec:{sha256_canonical([snapshot.metadata.analysis_id, policy_snapshot.policy_snapshot_id])[:16]}",
        analysis_id=snapshot.metadata.analysis_id,
        policy_snapshot_id=policy_snapshot.policy_snapshot_id,
        target_resources=sorted({t for c in options for t in c.target_resources}),
        preferred_option_id=preferred_option_id,
        options=options,
        validation_status=validation.status,
        assumptions=sorted({a for c in options for a in c.assumptions}),
    )
    versions = {
        "contract_schema": CONTRACT_SCHEMA_VERSION,
        **snapshot.metadata.tool_versions,
        **{f"policy:{k}": v for k, v in policy_snapshot.policy_versions.items()},
        "evaluator": "1.0.0",
        "pattern": PATTERN_VERSION,
        "prioritization": PRIORITIZATION_VERSION,
        "generator": "deterministic_pattern",
    }
    if ai_result is not None:
        versions.update(
            {
                "ai_model": ai_result.model_version,
                "ai_prompt": ai_result.prompt_version,
                "ai_output_schema": ai_result.output_schema_version,
            }
        )
    verified_claims = list(claim_verifications)
    if enrichment is not None:
        decision.ai_assumptions = enrichment.ai_assumptions
        decision.evidence_gaps = enrichment.evidence_gaps
        decision.reviewer_questions = enrichment.reviewer_questions
        versions.update(enrichment.versions)
        verified_claims.extend(enrichment.verified_claims)
    package = DecisionPackage(
        analysis_id=snapshot.metadata.analysis_id,
        organization_id=snapshot.metadata.organization_id,
        project_id=snapshot.metadata.project_id,
        claim_envelope=snapshot.claim_envelope.model_dump(mode="json"),
        finding_ids=sorted({f.finding_id for f in snapshot.findings}),
        policy_snapshot_id=policy_snapshot.policy_snapshot_id,
        policy_outcomes=[e.model_dump(mode="json") for e in evaluations],
        ai_verified_claims=[c.model_dump(mode="json") for c in verified_claims],
        recommendation=decision,
        patches=validation.patches,
        validation=validation.final,
        versions=versions,
    )
    existing = db.execute(
        select(DecisionPackageRecord).where(
            DecisionPackageRecord.analysis_id == package.analysis_id
        )
    ).scalar_one_or_none()
    payload = package.model_dump(mode="json")
    if existing is None:
        db.add(DecisionPackageRecord(analysis_id=package.analysis_id, payload=payload))
    else:
        existing.payload = payload
    db.flush()
    return package
