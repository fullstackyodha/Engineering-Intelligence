"""Normalized policy requirement, effective snapshot and evaluation contracts (§6, §20.3.1)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import Field, model_validator

from app.shared.versioning import VersionedModel


class Outcome(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    WARNING = "WARNING"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    NOT_VERIFIABLE = "NOT_VERIFIABLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    EXCEPTION_APPROVED = "EXCEPTION_APPROVED"
    PENDING_REVIEW = "PENDING_REVIEW"


class Enforcement(str, Enum):
    BLOCK = "BLOCK"
    WARN = "WARN"
    REVIEW = "REVIEW"


class EvaluationMethod(str, Enum):
    DETERMINISTIC = "DETERMINISTIC"
    EVIDENCE_ASSISTED = "EVIDENCE_ASSISTED"
    AI_ASSISTED = "AI_ASSISTED"
    MANUAL = "MANUAL"


class ConditionOperator(str, Enum):
    EQUALS = "EQUALS"
    NOT_EQUALS = "NOT_EQUALS"
    GTE = "GTE"
    LTE = "LTE"
    IN = "IN"
    NOT_IN = "NOT_IN"
    CONTAINS = "CONTAINS"
    NOT_CONTAINS = "NOT_CONTAINS"
    EXISTS = "EXISTS"
    EVIDENCE_REQUIRED = "EVIDENCE_REQUIRED"


class VersionStrategy(str, Enum):
    PINNED = "PINNED"
    CONTROLLED_UPGRADE = "CONTROLLED_UPGRADE"
    EFFECTIVE_DATE = "EFFECTIVE_DATE"


class Applicability(VersionedModel):
    resource_types: list[str] = Field(default_factory=list)
    environments: list[str] = Field(default_factory=list)
    accounts: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    tags: dict[str, str] = Field(default_factory=dict)


class SubjectSelector(VersionedModel):
    resource_type: str | None = None
    relationship_type: str | None = None
    attribute_path: str | None = None


class Condition(VersionedModel):
    attribute: str | None = None
    operator: ConditionOperator
    expected_value: Any = None

    @model_validator(mode="after")
    def check_operator(self) -> Condition:
        """Validate attribute and expected-value requirements per operator.

        Purpose: Pydantic model validator ensuring EXISTS/EVIDENCE_REQUIRED need no
                 attribute, other operators require attribute, and IN requires a list
                 expected_value.
        Use case: Publishing ORG-NET-01 with operator IN and a string expected_value fails
                  publication with a clear validation error.
        Tables: none (pure helper)
        """
        if self.operator in (ConditionOperator.EXISTS, ConditionOperator.EVIDENCE_REQUIRED):
            return self
        if self.attribute is None:
            raise ValueError("condition.attribute is required for this operator")
        if self.operator == ConditionOperator.IN and not isinstance(self.expected_value, list):
            raise ValueError("IN requires a list expected_value")
        return self


class SourceProvenance(VersionedModel):
    document_id: str | None = None
    page: int | None = None
    section: str | None = None
    paragraph: str | None = None
    extraction_trace: str | None = None


class EvaluatorRef(VersionedModel):
    id: str
    version: str


class PolicyRequirement(VersionedModel):
    requirement_id: str
    policy_version_id: str
    title: str
    description: str = ""
    category: str = "security"
    applicability: Applicability = Field(default_factory=Applicability)
    subject_selector: SubjectSelector = Field(default_factory=SubjectSelector)
    condition: Condition
    evaluation_method: EvaluationMethod = EvaluationMethod.DETERMINISTIC
    severity: str = "HIGH"
    enforcement: Enforcement = Enforcement.BLOCK
    evidence_requirements: list[str] = Field(default_factory=list)
    source_provenance: SourceProvenance = Field(default_factory=SourceProvenance)
    evaluator: EvaluatorRef
    remediation_guidance: str | None = None


class PolicyException(VersionedModel):
    exception_id: str
    requirement_id: str
    organization_id: str
    scope: dict[str, Any] = Field(default_factory=dict)
    reason: str
    compensating_controls: list[str] = Field(default_factory=list)
    approver: str
    approved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    valid_from: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime
    status: str = "ACTIVE"


class PolicySnapshot(VersionedModel):
    policy_snapshot_id: str
    analysis_id: str
    organization_id: str
    resolved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    policy_versions: dict[str, str] = Field(default_factory=dict)
    requirement_scopes: dict[str, str] = Field(default_factory=dict)
    requirements: list[PolicyRequirement] = Field(default_factory=list)
    resolved_exceptions: list[PolicyException] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    resolution_decisions: list[str] = Field(default_factory=list)


class PolicyEvaluation(VersionedModel):
    evaluation_id: str
    analysis_id: str
    policy_snapshot_id: str
    requirement_id: str
    subject_id: str | None = None
    outcome: Outcome
    reason: str
    evidence_refs: list[str] = Field(default_factory=list)
    evaluator: EvaluatorRef
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
