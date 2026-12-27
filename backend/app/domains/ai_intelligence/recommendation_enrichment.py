"""Advisory, evidence-checked AI enrichment of recommendation options (§7.2, §8.2, §8.4, ADR-027).

Calls task-oriented reasoning for TRADEOFF_ANALYSIS and REMEDIATION_CANDIDATE_GENERATION,
verifies adopted assumptions and claims against immutable evidence, and returns reviewer
questions and evidence gaps. It never alters policy outcomes, preferred option, validation
status or plan actions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.domains.ai_intelligence.claim_verification import verify_claims
from app.domains.ai_intelligence.context_builder import build_context
from app.domains.ai_intelligence.gateway import LLMGateway
from app.domains.ai_intelligence.guardrails import (
    UNTRUSTED_CLOSE,
    UNTRUSTED_OPEN,
    isolate_untrusted,
)
from app.domains.ai_intelligence.reasoning_tasks import StandardTaskOutput, run_reasoning_task
from app.domains.recommendation_engine.validation import ValidationOutcome
from app.shared.contracts.ai import (
    AIClaim,
    AITask,
    ClaimVerificationRecord,
    ReasoningResult,
    VerificationStatus,
)
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import RecommendationCandidate

ENRICHMENT_TASKS: tuple[AITask, ...] = (
    AITask.TRADEOFF_ANALYSIS,
    AITask.REMEDIATION_CANDIDATE_GENERATION,
)
MAX_ITEMS = 8
MAX_ITEM_CHARS = 400


@dataclass(frozen=True)
class RecommendationEnrichment:
    ai_assumptions: list[str] = field(default_factory=list)
    evidence_gaps: list[str] = field(default_factory=list)
    reviewer_questions: list[str] = field(default_factory=list)
    verified_claims: list[ClaimVerificationRecord] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)


def _sanitize(text: str) -> str:
    """Strip untrusted markers and drop any item carrying redacted secrets.

    Purpose: Isolates untrusted AI output, returns an empty string if redaction fired,
             removes untrusted delimiters and truncates to MAX_ITEM_CHARS.
    Use case: Model-generated assumption text that contains a credential-like token is
              dropped before appearing in the decision package.
    Tables: none (pure helper)
    """
    isolated, redactions = isolate_untrusted(str(text))
    if redactions:
        return ""
    cleaned = isolated.replace(UNTRUSTED_OPEN, "").replace(UNTRUSTED_CLOSE, "").strip()
    return cleaned[:MAX_ITEM_CHARS]


def _bounded_unique(values: list[str], limit: int = MAX_ITEMS) -> list[str]:
    """Deduplicate and cap a list of strings.

    Purpose: Returns sorted unique non-empty strings truncated to MAX_ITEMS to bound
             enrichment payload size.
    Use case: Reviewer questions and assumptions from the model are stored deduplicated
              and limited to a safe count.
    Tables: none (pure helper)
    """
    return sorted({v for v in values if v})[:limit]


def _verify_assumptions(
    db: Session,
    *,
    result: ReasoningResult,
    output: StandardTaskOutput,
    snapshot: InfrastructureSnapshot,
    evaluations: list[PolicyEvaluation],
) -> list[ClaimVerificationRecord]:
    """Verify each AI assumption as a claim against evidence.

    Purpose: Turns sanitized assumptions into temporary claims and runs verify_claims so
             only SUPPORTED or PARTIALLY_SUPPORTED assumptions are kept.
    Use case: A model assumption that relies on evidence not in the analysis is rejected
              instead of being shown as fact.
    Tables: ai_claims
    """
    refs = output.evidence_refs or next(
        (c.evidence_refs for c in result.claims if c.evidence_refs), []
    )
    if not refs:
        refs = [ev.evidence_id for ev in snapshot.evidence[:5]]
    sanitized = [_sanitize(a) for a in output.assumptions]
    probe = ReasoningResult(
        task_run_id=result.task_run_id,
        analysis_id=result.analysis_id,
        task=result.task,
        context_id=result.context_id,
        model_version=result.model_version,
        prompt_version=result.prompt_version,
        output_schema_version=result.output_schema_version,
        claims=[AIClaim(text=a, evidence_refs=refs) for a in sanitized if a],
    )
    records = verify_claims(db, result=probe, snapshot=snapshot, evaluations=evaluations)
    return [r for r in records if r.status == VerificationStatus.SUPPORTED]


def enrich_recommendations(
    db: Session,
    *,
    gateway: LLMGateway,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    options: list[RecommendationCandidate],
    validation: ValidationOutcome,
) -> RecommendationEnrichment:
    """Return evidence-checked advisory enrichment and attach it to candidate options.

    Purpose: Runs the RECOMMENDATION_EXPLANATION reasoning task on failed-evaluation focus
             resources, verifies claims and assumptions, sanitizes reviewer questions and
             attaches the advisory enrichment to candidate options.
    Use case: During assessment the preferred ORG-NET-01 fix gets a verified explanation
              and open questions, while raw unverified model text is discarded.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs
    """
    failed = [e for e in evaluations if e.outcome == Outcome.FAIL]
    focus_resources = sorted({e.subject_id for e in failed if e.subject_id})
    focus_findings = sorted(
        {
            f.finding_id
            for f in snapshot.findings
            if any(r in focus_resources for r in f.affected_resources)
        }
    )
    assumptions: list[str] = []
    evidence_gaps: list[str] = []
    reviewer_questions: list[str] = []
    verified_claims: list[ClaimVerificationRecord] = []
    versions: dict[str, str] = {}

    for task in ENRICHMENT_TASKS:
        result = run_reasoning_task(
            db,
            gateway=gateway,
            snapshot=snapshot,
            policy_snapshot=policy_snapshot,
            evaluations=evaluations,
            task=task,
            focus_resource_ids=focus_resources,
            focus_finding_ids=focus_findings,
        )
        output = StandardTaskOutput.model_validate(result.structured_output)
        context = build_context(
            db,
            snapshot=snapshot,
            policy_snapshot=policy_snapshot,
            evaluations=evaluations,
            task=task,
            focus_resource_ids=focus_resources,
            focus_finding_ids=focus_findings,
        )
        observation_records = [
            r
            for r in verify_claims(db, result=result, snapshot=snapshot, evaluations=evaluations)
            if r.status == VerificationStatus.SUPPORTED
        ]
        assumption_records = _verify_assumptions(
            db,
            result=result,
            output=output,
            snapshot=snapshot,
            evaluations=evaluations,
        )
        verified_claims.extend(observation_records)
        verified_claims.extend(assumption_records)
        assumptions.extend(r.claim_text for r in assumption_records)
        evidence_gaps.extend(
            _sanitize(u) for u in list(output.unknowns) + list(context.known_unknowns)
        )
        reviewer_questions.extend(_sanitize(q) for q in output.reviewer_questions)
        versions.setdefault("ai_enrichment_model", result.model_version)
        versions.setdefault("ai_enrichment_prompt", result.prompt_version)
        versions.setdefault("ai_enrichment_output_schema", result.output_schema_version)

    # Deterministic reviewer prompts from declared preconditions and validation notes.
    for option in options:
        reviewer_questions.extend(
            f"Confirm for {option.option_id}: {_sanitize(p)}"
            for p in option.preconditions
            if _sanitize(p)
        )
    for note in validation.notes:
        lowered = note.lower()
        if any(
            term in lowered
            for term in (
                "unknown",
                "conditional",
                "replace",
                "insufficient evidence",
                "unverified",
                "missing evidence",
            )
        ):
            evidence_gaps.append(_sanitize(note))

    seen_claims: set[tuple[str, str]] = set()
    unique_claims: list[ClaimVerificationRecord] = []
    for record in verified_claims:
        key = (record.claim_text, record.status.value)
        if key not in seen_claims:
            seen_claims.add(key)
            unique_claims.append(record)

    enrichment = RecommendationEnrichment(
        ai_assumptions=_bounded_unique(assumptions),
        evidence_gaps=_bounded_unique(evidence_gaps),
        reviewer_questions=_bounded_unique(reviewer_questions),
        verified_claims=unique_claims,
        versions={
            **versions,
            "ai_enrichment_tasks": ",".join(t.value for t in ENRICHMENT_TASKS),
        },
    )
    for option in options:
        option.ai_assumptions = list(enrichment.ai_assumptions)
        option.evidence_gaps = list(enrichment.evidence_gaps)
        option.reviewer_questions = list(enrichment.reviewer_questions)
    return enrichment
