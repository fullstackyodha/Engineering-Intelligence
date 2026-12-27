"""AI Intelligence task, context and claim contracts (§7, §20.3.4)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from app.shared.versioning import VersionedModel


class AITask(str, Enum):
    POLICY_REQUIREMENT_EXTRACTION = "POLICY_REQUIREMENT_EXTRACTION"
    POLICY_AMBIGUITY_ANALYSIS = "POLICY_AMBIGUITY_ANALYSIS"
    FINDING_CONTEXTUALIZATION = "FINDING_CONTEXTUALIZATION"
    FINDING_CORRELATION = "FINDING_CORRELATION"
    REMEDIATION_CANDIDATE_GENERATION = "REMEDIATION_CANDIDATE_GENERATION"
    TRADEOFF_ANALYSIS = "TRADEOFF_ANALYSIS"
    ARCHITECTURE_ASSESSMENT = "ARCHITECTURE_ASSESSMENT"


class VerificationStatus(str, Enum):
    SUPPORTED = "SUPPORTED"
    PARTIALLY_SUPPORTED = "PARTIALLY_SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class AIContextSnapshot(VersionedModel):
    context_id: str
    analysis_id: str
    policy_snapshot_id: str | None = None
    task: AITask
    resources: list[dict[str, Any]] = Field(default_factory=list)
    relationships: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)
    policy_evaluations: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    known_unknowns: list[str] = Field(default_factory=list)
    business_context: dict[str, Any] = Field(default_factory=dict)
    redactions: int = 0
    token_estimate: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AIClaim(BaseModel):
    text: str
    evidence_refs: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    uncertainty: str | None = None


class ReasoningResult(VersionedModel):
    task_run_id: str
    analysis_id: str
    task: AITask
    context_id: str
    model_version: str
    prompt_version: str
    output_schema_version: str
    claims: list[AIClaim] = Field(default_factory=list)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ClaimVerificationRecord(BaseModel):
    claim_text: str
    status: VerificationStatus
    reasons: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
