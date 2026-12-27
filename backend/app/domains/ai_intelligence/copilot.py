"""Architecture Copilot: task-scoped advisory Q&A grounded in evidence and claim-verified (§7.4)."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.policy import PolicyEvaluationRecord, PolicySnapshotRecord
from app.domains.ai_intelligence.claim_verification import verify_claims
from app.domains.ai_intelligence.gateway import LLMGateway
from app.domains.ai_intelligence.reasoning_tasks import run_reasoning_task
from app.domains.infrastructure_intelligence.repository import load_snapshot
from app.shared.contracts.ai import AITask, VerificationStatus
from app.shared.contracts.policy import EvaluatorRef, Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.errors import NotFoundError
from app.shared.security.redaction import redact_secrets


class CopilotQuestion(BaseModel):
    analysis_id: str
    question: str = Field(min_length=3, max_length=2000)
    focus_resources: list[str] = Field(default_factory=list)


class CopilotAnswer(BaseModel):
    analysis_id: str
    task: str = AITask.ARCHITECTURE_ASSESSMENT.value
    advisory_only: bool = True
    answer: str
    observations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    reviewer_questions: list[str] = Field(default_factory=list)
    supported_claims: list[str] = Field(default_factory=list)
    rejected_claims: list[str] = Field(default_factory=list)
    coverage_warning: str | None = None


def answer_architecture_question(db: Session, payload: CopilotQuestion) -> CopilotAnswer:
    """Answer using only verified snapshot/policy evidence; never authoritative.

    Purpose: Loads the analysis snapshot, policy snapshot and policy evaluations, runs
             the ARCHITECTURE_ASSESSMENT reasoning task over a focused context through
             the LLM gateway, verifies every claim against evidence and returns an
             advisory answer with warnings.
    Use case: A user asks the console Copilot tab why rds.tf:46 is flagged; the answer
              cites policy evaluations and evidence IDs and is labelled advisory because
              claims are verified after generation.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, coverage_records,
            evidence, finding_occurrences, policy_evaluations, policy_snapshots,
            resource_attributes, resource_relationships, resources, validation_reports
    """
    snapshot = load_snapshot(db, payload.analysis_id)
    policy_row = db.execute(
        select(PolicySnapshotRecord).where(PolicySnapshotRecord.analysis_id == payload.analysis_id)
    ).scalar_one_or_none()
    if snapshot is None or policy_row is None:
        raise NotFoundError("Analysis snapshot/policy evidence not available")
    eval_rows = (
        db.execute(
            select(PolicyEvaluationRecord).where(
                PolicyEvaluationRecord.analysis_id == payload.analysis_id
            )
        )
        .scalars()
        .all()
    )
    evaluations = [
        PolicyEvaluation(
            evaluation_id=f"eval-{r.id}",
            analysis_id=r.analysis_id,
            policy_snapshot_id=r.policy_snapshot_id,
            requirement_id=r.requirement_id,
            subject_id=r.subject_id,
            outcome=Outcome(r.outcome),
            reason=r.reason,
            evidence_refs=r.evidence_refs or [],
            evaluator=EvaluatorRef(**r.evaluator),
            evaluated_at=r.evaluated_at,
        )
        for r in eval_rows
    ]
    policy = PolicySnapshot(**policy_row.payload)
    question_redacted, _ = redact_secrets(payload.question)
    result = run_reasoning_task(
        db,
        gateway=LLMGateway(),
        snapshot=snapshot,
        policy_snapshot=policy,
        evaluations=evaluations,
        task=AITask.ARCHITECTURE_ASSESSMENT,
        focus_resource_ids=payload.focus_resources,
    )
    verifications = verify_claims(db, result=result, snapshot=snapshot, evaluations=evaluations)
    supported = [v.claim_text for v in verifications if v.status == VerificationStatus.SUPPORTED]
    rejected = [v.claim_text for v in verifications if v.status != VerificationStatus.SUPPORTED]
    observations = [c.text for c in result.claims if c.text in supported]
    grounded = [c for c in observations if c.strip()]
    answer_text = (
        "\n".join(grounded[:6])
        if grounded
        else "Evidence supports only the recorded policy outcomes; no additional architecture claim can be verified from the current snapshot."
    )
    evidence_refs = sorted(
        {
            ref
            for v in verifications
            if v.status == VerificationStatus.SUPPORTED
            for ref in v.evidence_refs
        }
    )
    reviewer_questions = [str(q) for q in result.structured_output.get("reviewer_questions", [])]
    return CopilotAnswer(
        analysis_id=payload.analysis_id,
        answer=answer_text,
        observations=observations,
        assumptions=list(result.assumptions),
        unknowns=list(result.unknowns),
        evidence_refs=evidence_refs,
        reviewer_questions=reviewer_questions,
        supported_claims=supported,
        rejected_claims=rejected,
        coverage_warning=(
            "SOURCE_STATIC evidence only: live reachability and runtime drift are NOT_ASSESSED"
            if snapshot.metadata.analysis_mode == "SOURCE_STATIC"
            else None
        ),
    )
