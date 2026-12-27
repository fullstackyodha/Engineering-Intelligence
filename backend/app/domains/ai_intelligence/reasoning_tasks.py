"""Task-oriented reasoning execution with version/provenance recording (§7.2, §7.5)."""

from __future__ import annotations

import json
from typing import cast

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.models.ai import AITaskRun
from app.domains.ai_intelligence.context_builder import build_context
from app.domains.ai_intelligence.gateway import CompletionRequest, LLMGateway, ProviderResponse
from app.domains.ai_intelligence.guardrails import (
    UNTRUSTED_CLOSE,
    UNTRUSTED_OPEN,
    assert_no_credentials,
    isolate_untrusted,
)
from app.domains.ai_intelligence.prompt_registry import get_prompt
from app.domains.ai_intelligence.structured_output import run_structured
from app.shared.contracts.ai import AIClaim, AITask, ReasoningResult
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import PolicyEvaluation, PolicySnapshot
from app.shared.versioning import sha256_canonical


class StandardTaskOutput(BaseModel):
    explanation: str = ""
    observations: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    reviewer_questions: list[str] = Field(default_factory=list)


def run_reasoning_task(
    db: Session,
    *,
    gateway: LLMGateway,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    task: AITask,
    focus_resource_ids: list[str] | None = None,
    focus_finding_ids: list[str] | None = None,
    document_sections: list[dict] | None = None,
) -> ReasoningResult:
    """Execute a task-oriented reasoning call with provenance and claim extraction.

    Purpose: Builds the scoped context, loads the trusted prompt, optionally isolates
             untrusted document sections, enforces secret guardrails, runs the gateway
             with structured-output retries, builds claims from observations and inserts
             the ai_task_runs provenance row.
    Use case: The policy explanation and recommendation enrichment stages call this with
              task POLICY_EXPLANATION or RECOMMENDATION_EXPLANATION and receive a
              ReasoningResult pending claim verification.
    Tables: ai_context_snapshots, ai_task_runs
    """
    context = build_context(
        db,
        snapshot=snapshot,
        policy_snapshot=policy_snapshot,
        evaluations=evaluations,
        task=task,
        focus_resource_ids=focus_resource_ids,
        focus_finding_ids=focus_finding_ids,
    )
    prompt = get_prompt(task)
    user_payload = context.model_dump(mode="json")
    if document_sections is not None:
        user_payload["document_sections"] = [
            {
                "heading": s.get("heading", ""),
                "text": isolate_untrusted(s.get("text", ""))[0],
                "location": s.get("location", ""),
            }
            for s in document_sections
        ]
    user_json = json.dumps(user_payload, sort_keys=True, default=str)
    assert_no_credentials(user_json, prompt.instructions)
    output, raw_response = run_structured(
        gateway,
        CompletionRequest(task=task, system=prompt.instructions, user=user_json),
        StandardTaskOutput,
    )
    raw = cast(ProviderResponse, raw_response)
    refs = output.evidence_refs or context.evidence_refs[:5]

    def _clean_claim(text: str) -> str:
        return text.replace(UNTRUSTED_OPEN, "").replace(UNTRUSTED_CLOSE, "").strip()

    claims = [
        AIClaim(text=_clean_claim(obs), evidence_refs=refs)
        for obs in (output.observations or [output.explanation])
        if _clean_claim(obs)
    ]
    result = ReasoningResult(
        task_run_id=f"airun:{sha256_canonical([context.context_id, task.value, raw.content])[:20]}",
        analysis_id=snapshot.metadata.analysis_id,
        task=task,
        context_id=context.context_id,
        model_version=raw.model_version,
        prompt_version=prompt.version,
        output_schema_version=prompt.output_schema_version,
        claims=claims,
        structured_output=output.model_dump(mode="json"),
        assumptions=output.assumptions,
        unknowns=output.unknowns or context.known_unknowns,
        tokens_in=raw.tokens_in,
        tokens_out=raw.tokens_out,
        latency_ms=raw.latency_ms,
        cost_usd=raw.cost_usd,
    )
    db.add(
        AITaskRun(
            analysis_id=result.analysis_id,
            task=task.value,
            context_id=result.context_id,
            model_version=result.model_version,
            prompt_version=result.prompt_version,
            output_schema_version=result.output_schema_version,
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            latency_ms=result.latency_ms,
            cost_usd=result.cost_usd,
            status="SUCCEEDED",
            result=result.model_dump(mode="json"),
        )
    )
    db.flush()
    return result
