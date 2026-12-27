"""Recommendation candidate, validation and decision package contracts (§8, §20.3.5)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.shared.versioning import VersionedModel


class RecommendationStatus(str, Enum):
    SUGGESTED = "SUGGESTED"
    GENERATED = "GENERATED"
    SYNTAX_VALIDATED = "SYNTAX_VALIDATED"
    TERRAFORM_VALIDATED = "TERRAFORM_VALIDATED"
    PLAN_GENERATED = "PLAN_GENERATED"
    PLAN_IMPACT_ASSESSED = "PLAN_IMPACT_ASSESSED"
    POLICY_REEVALUATED = "POLICY_REEVALUATED"
    VALIDATED = "VALIDATED"
    APPROVAL_PENDING = "APPROVAL_PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class ValidationStage(str, Enum):
    SUGGESTED = "SUGGESTED"
    GENERATED = "GENERATED"
    SYNTAX_VALIDATED = "SYNTAX_VALIDATED"
    TERRAFORM_VALIDATED = "TERRAFORM_VALIDATED"
    PLAN_GENERATED = "PLAN_GENERATED"
    PLAN_IMPACT_ASSESSED = "PLAN_IMPACT_ASSESSED"
    POLICY_REEVALUATED = "POLICY_REEVALUATED"
    APPROVED_OR_REJECTED = "APPROVED_OR_REJECTED"


class PlanAction(str, Enum):
    CREATE = "create"
    UPDATE = "update"
    REPLACE = "replace"
    DESTROY = "destroy"
    NO_OP = "no-op"


class ImpactDimensions(BaseModel):
    security: str = ""
    compliance: str = ""
    cost: str = ""
    reliability: str = ""
    performance: str = ""
    maintainability: str = ""
    operations: str = ""
    change_risk: str = ""
    effort: str = ""
    confidence: str = ""


class RecommendationCandidate(VersionedModel):
    option_id: str
    summary: str
    target_resources: list[str] = Field(default_factory=list)
    related_finding_ids: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    pattern_id: str | None = None
    pattern_version: str | None = None
    policy_compatible: bool = True
    policy_rejection_reasons: list[str] = Field(default_factory=list)
    feasibility_rejection_reasons: list[str] = Field(default_factory=list)
    impact: ImpactDimensions = Field(default_factory=ImpactDimensions)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    # Advisory, evidence-checked AI enrichment; never authoritative for policy or plan actions.
    ai_assumptions: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)
    reviewer_questions: list[str] = Field(default_factory=list)
    validation_status: RecommendationStatus = RecommendationStatus.SUGGESTED
    priority_band: str = "MEDIUM"
    dominance_rank: int | None = None


class RemediationPatch(BaseModel):
    option_id: str
    source_file: str
    source_range: list[int]
    before: str
    after: str
    unified_diff: str
    generated_by: str = "deterministic_pattern"


class ValidationResult(BaseModel):
    stage: ValidationStage
    status: str
    syntax_valid: bool | None = None
    terraform_validated: bool | None = None
    plan_actions: dict[str, PlanAction] = Field(default_factory=dict)
    destructive: bool = False
    post_change_policy_outcomes: dict[str, str] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list)
    validation_timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    notes: list[str] = Field(default_factory=list)


class RecommendationDecision(VersionedModel):
    recommendation_id: str
    analysis_id: str
    policy_snapshot_id: str
    target_resources: list[str] = Field(default_factory=list)
    preferred_option_id: str | None = None
    options: list[RecommendationCandidate] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    ai_assumptions: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)
    reviewer_questions: list[str] = Field(default_factory=list)
    validation_status: RecommendationStatus = RecommendationStatus.SUGGESTED


class RecommendationAnchor(VersionedModel):
    """Line-anchored recommendation for IDE inline display (§8.5, §17, ADR-035/047).

    Always tied to an explicit org/BU/project/environment policy hierarchy and to
    verified snapshot evidence; never authoritative for policy or plan actions.
    """

    analysis_id: str
    organization_id: str
    business_unit_id: str | None = None
    project_id: str
    environment_id: str | None = None
    repository_id: str | None = None
    commit_sha: str | None = None
    workspace_fingerprint: str | None = None
    file_path: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    tf_address: str
    requirement_id: str
    policy_version_id: str | None = None
    policy_scope: str = "ORG"
    finding_id: str | None = None
    option_id: str
    preferred_option_id: str | None = None
    is_preferred: bool = False
    before_text: str = ""
    after_text: str = ""
    unified_diff: str = ""
    summary: str = ""
    plan_action: PlanAction = PlanAction.NO_OP
    destructive: bool = False
    validation_status: RecommendationStatus = RecommendationStatus.SUGGESTED
    evidence_refs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    ai_assumptions: list[str] = Field(default_factory=list)
    evidence_gaps: list[str] = Field(default_factory=list)
    reviewer_questions: list[str] = Field(default_factory=list)


class DecisionPackage(VersionedModel):
    analysis_id: str
    organization_id: str
    project_id: str
    claim_envelope: dict[str, Any]
    finding_ids: list[str]
    policy_snapshot_id: str
    policy_outcomes: list[dict[str, Any]]
    ai_verified_claims: list[dict[str, Any]]
    recommendation: RecommendationDecision
    patches: list[RemediationPatch]
    validation: ValidationResult | None = None
    versions: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
