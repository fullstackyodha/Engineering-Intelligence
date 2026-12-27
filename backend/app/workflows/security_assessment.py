"""End-to-end Terraform security assessment across all four domains (§9.1, §20.4)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TypeVar, cast

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models.policy import PolicyEvaluationRecord
from app.db.models.workflow import Analysis, StageExecution
from app.db.session import bind_tenant
from app.domains.ai_intelligence.claim_verification import verify_claims
from app.domains.ai_intelligence.evaluation import evaluate_run
from app.domains.ai_intelligence.gateway import LLMGateway
from app.domains.ai_intelligence.reasoning_tasks import run_reasoning_task
from app.domains.ai_intelligence.recommendation_enrichment import (
    RecommendationEnrichment,
    enrich_recommendations,
)
from app.domains.infrastructure_intelligence.finding_lifecycle import reconcile_findings
from app.domains.infrastructure_intelligence.service import analyze_repository
from app.domains.policy_engine.effective_policy import resolve_effective_policy
from app.domains.policy_engine.evaluators import evaluate_policy
from app.domains.recommendation_engine.anchors import build_anchors, persist_anchors
from app.domains.recommendation_engine.candidate_generation import CandidateSet, generate_candidates
from app.domains.recommendation_engine.decision_package import build_decision_package
from app.domains.recommendation_engine.policy_filtering import FilterResult, filter_candidates
from app.domains.recommendation_engine.ranking import rank_candidates
from app.domains.recommendation_engine.tradeoff_analysis import analyze_tradeoffs
from app.domains.recommendation_engine.validation import ValidationOutcome, validate_preferred
from app.shared.contracts.ai import AITask
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import DecisionPackage, RecommendationCandidate
from app.shared.errors import AnalysisCancelledError, NotFoundError, ProviderError
from app.shared.evidence.workspace import compute_workspace_fingerprint, resolve_scope_mapping
from app.shared.observability.logging import get_logger, log_event
from app.shared.security.context import RequestContext, current_context, set_context
from app.shared.versioning import sha256_canonical

logger = get_logger(__name__)
T = TypeVar("T")

STAGES: tuple[str, ...] = (
    "infrastructure_scan",
    "policy_resolution",
    "policy_evaluation",
    "ai_explanation",
    "recommendation",
    "validation",
    "ai_recommendation_enrichment",
    "decision_package",
)
RETRYABLE_ERRORS = (ProviderError,)


def snapshot_root(analysis: Analysis) -> Path:
    """Resolve the snapshot directory for an analysis.

    Purpose: Uses claim_envelope.scope.snapshot_root when present, otherwise falls back to
             analysis.root_module or the current directory.
    Use case: The seeded SOURCE_STATIC analysis reads the Stage 3 fixture workspace under
              its snapshot_root.
    Tables: analyses
    """
    scope = analysis.claim_envelope.get("scope", {})
    if "snapshot_root" in scope:
        return Path(str(scope["snapshot_root"]))
    return Path(analysis.root_module or ".")


def execute_stage(
    db: Session,
    analysis: Analysis,
    stage_name: str,
    fingerprint: str,
    action: Callable[[], T],
    *,
    optional: bool = False,
) -> tuple[T | None, bool]:
    """Run one durable, idempotent stage and record its outcome.

    Purpose: Returns cached output when a SUCCEEDED stage row matches the input
             fingerprint, otherwise increments attempts, marks RUNNING, runs the action,
             records SUCCEEDED/SKIPPED/FAILED, classifies optional failures as skipped and
             persists output references.
    Use case: Rerunning an assessment with unchanged inputs reuses completed
              stage_executions; changed snapshots re-execute affected stages.
    Tables: analyses, stage_executions
    """
    row = db.execute(
        select(StageExecution).where(
            StageExecution.analysis_id == analysis.id, StageExecution.stage_name == stage_name
        )
    ).scalar_one_or_none()
    if row is None:
        row = StageExecution(
            organization_id=analysis.organization_id,
            analysis_id=analysis.id,
            stage_name=stage_name,
            status="PENDING",
        )
        db.add(row)
        db.flush()
    row.stage_ordinal = STAGES.index(stage_name) if stage_name in STAGES else 999
    if row.cancelled or analysis.claim_envelope.get("cancelled"):
        row.status = "CANCELLED"
        row.cancelled = True
        db.flush()
        raise AnalysisCancelledError(f"Analysis {analysis.id} was cancelled before {stage_name}")
    if row.status == "SUCCEEDED" and row.input_fingerprint == fingerprint:
        return None, True
    row.status = "RUNNING"
    row.input_fingerprint = fingerprint
    row.attempt_count += 1
    row.started_at = datetime.now(UTC)
    row.next_retry_at = None
    db.flush()
    try:
        value = action()
    except Exception as exc:
        retryable = isinstance(exc, RETRYABLE_ERRORS)
        exhausted = row.attempt_count >= row.max_attempts
        row.status = (
            "SKIPPED" if optional else ("RETRYING" if retryable and not exhausted else "FAILED")
        )
        row.error_classification = (
            ("RETRYABLE" if retryable else "NON_RETRYABLE") if not exhausted else "EXHAUSTED"
        )
        row.error_message = f"{type(exc).__name__}: {getattr(exc, 'detail', str(exc))}"[:2048]
        row.ended_at = datetime.now(UTC)
        if row.status == "RETRYING":
            from app.workers.runner import backoff_seconds

            row.next_retry_at = datetime.now(UTC) + timedelta(
                seconds=backoff_seconds(row.attempt_count)
            )
        log_event(
            logger,
            "workflow_stage_failed",
            analysis_id=analysis.id,
            stage=stage_name,
            error_class=row.error_classification,
            attempt=row.attempt_count,
        )
        if optional:
            db.flush()
            return None, True
        db.flush()
        raise
    row.status = "SUCCEEDED"
    row.ended_at = datetime.now(UTC)
    row.error_message = None
    row.error_classification = None
    db.flush()
    log_event(logger, "workflow_stage_succeeded", analysis_id=analysis.id, stage=stage_name)
    return value, False


def _persist_evaluations(
    db: Session,
    analysis_id: str,
    evaluations: list[PolicyEvaluation],
) -> None:
    """Replace persisted policy evaluation rows for an analysis.

    Purpose: Deletes prior policy_evaluations rows for the analysis and inserts the
             current evaluation set linked to the snapshot and requirement ids.
    Use case: The policy_evaluation stage stores FAIL for ORG-NET-01 on rds.tf:46 so the
              console and AI claim verification can read it.
    Tables: policy_evaluations
    """
    db.execute(
        delete(PolicyEvaluationRecord).where(PolicyEvaluationRecord.analysis_id == analysis_id)
    )
    for e in evaluations:
        db.add(
            PolicyEvaluationRecord(
                analysis_id=analysis_id,
                policy_snapshot_id=e.policy_snapshot_id,
                requirement_id=e.requirement_id,
                subject_id=e.subject_id,
                outcome=e.outcome.value,
                reason=e.reason,
                evidence_refs=e.evidence_refs,
                evaluator=e.evaluator.model_dump(mode="json"),
                evaluated_at=e.evaluated_at,
            )
        )
    db.flush()


def run_security_assessment(
    db: Session,
    analysis_id: str,
    *,
    gateway: LLMGateway | None = None,
) -> DecisionPackage:
    """Run the full assessment pipeline for an analysis under tenant context.

    Purpose: Loads the analysis, binds a synthetic context when invoked inline and RLS for
             the organization, runs the internal pipeline and returns the DecisionPackage.
    Use case: Both the worker and inline internal API call this entry point for demo-org
              analyses.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    analysis = db.execute(select(Analysis).where(Analysis.id == analysis_id)).scalar_one_or_none()
    if analysis is None:
        raise NotFoundError("Analysis not found")
    token = None
    if current_context() is None:
        token = set_context(
            RequestContext(analysis.organization_id, analysis.project_id, analysis_id)
        )
    try:
        bind_tenant(db, organization_id=analysis.organization_id)
        return _run(db, analysis, gateway=gateway)
    finally:
        if token is not None:
            from app.shared.security.context import reset_context

            reset_context(token)


def _run(db: Session, analysis: Analysis, *, gateway: LLMGateway | None) -> DecisionPackage:
    """Execute the staged infrastructure, policy, AI, recommendation and package pipeline.

    Purpose: Runs infrastructure_scan (parse, scan, persist repository
             snapshot/resources/evidence/findings), policy_resolution (effective policy
             snapshot), policy_evaluation, optional ai_explanation, recommendation,
             validation, optional ai_recommendation_enrichment and decision_package stages
             with fingerprints, persists anchors and marks analysis
             status/versions/limitations.
    Use case: For the seeded workspace it produces the ORG-NET-01 FAIL, rds.tf:46 anchors,
              validated pending recommendation and the decision package served to the
              console and CLI.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    root = snapshot_root(analysis)
    fp_root = sha256_canonical([str(root.resolve()), analysis.commit_sha, analysis.analysis_mode])
    analysis.status = "RUNNING"
    analysis.started_at = analysis.started_at or datetime.now(UTC)
    db.flush()

    infra = cast(
        InfrastructureSnapshot,
        execute_stage(
            db, analysis, "infrastructure_scan", fp_root, lambda: analyze_repository(db, analysis)
        )[0],
    )
    reconcile_findings(db, organization_id=analysis.organization_id, snapshot=infra)
    if root.exists() and root.is_dir():
        analysis.workspace_fingerprint = compute_workspace_fingerprint(root)
    scope_mapping = resolve_scope_mapping(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        repository_id=analysis.repository_id,
        root_path=analysis.root_module,
    )
    bu_id = scope_mapping["business_unit_id"]
    business_unit_id = str(bu_id) if isinstance(bu_id, str) and bu_id else None
    policy = cast(
        PolicySnapshot,
        execute_stage(
            db,
            analysis,
            "policy_resolution",
            fp_root,
            lambda: resolve_effective_policy(
                db,
                organization_id=analysis.organization_id,
                project_id=analysis.project_id,
                environment_id=analysis.environment_id,
                analysis_id=analysis.id,
                analysis_time=infra.metadata.captured_at,
                business_unit_id=business_unit_id,
            ),
        )[0],
    )
    evaluations = cast(
        list[PolicyEvaluation],
        execute_stage(
            db,
            analysis,
            "policy_evaluation",
            sha256_canonical([policy.policy_snapshot_id, infra.content_fingerprint()]),
            lambda: evaluate_policy(policy, infra),
        )[0],
    )
    _persist_evaluations(db, analysis.id, evaluations)

    failed = [e for e in evaluations if e.outcome == Outcome.FAIL]
    focus_resources = sorted({e.subject_id for e in failed if e.subject_id})
    focus_findings = sorted(
        {
            f.finding_id
            for f in infra.findings
            if any(r in focus_resources for r in f.affected_resources)
        }
    )
    ai_result, ai_verifications, ai_metrics = None, [], {}
    ai_failed = False
    try:
        ai_result, _ = execute_stage(
            db,
            analysis,
            "ai_explanation",
            sha256_canonical([policy.policy_snapshot_id, focus_resources, focus_findings]),
            lambda: run_reasoning_task(
                db,
                gateway=gateway or LLMGateway(),
                snapshot=infra,
                policy_snapshot=policy,
                evaluations=evaluations,
                task=AITask.FINDING_CONTEXTUALIZATION,
                focus_resource_ids=focus_resources,
                focus_finding_ids=focus_findings,
            ),
            optional=False,
        )
        if ai_result is not None:
            ai_verifications = verify_claims(
                db, result=ai_result, snapshot=infra, evaluations=evaluations
            )
            ai_metrics = evaluate_run(ai_result, ai_verifications)
    except ProviderError as exc:
        ai_failed = True
        stage = db.execute(
            select(StageExecution).where(
                StageExecution.analysis_id == analysis.id,
                StageExecution.stage_name == "ai_explanation",
            )
        ).scalar_one_or_none()
        if stage is not None:
            from app.workers.runner import backoff_seconds

            stage.status = "RETRYING" if stage.attempt_count < stage.max_attempts else "FAILED"
            stage.error_classification = (
                "RETRYABLE" if stage.attempt_count < stage.max_attempts else "EXHAUSTED"
            )
            stage.error_message = f"ProviderError: {exc.detail}"[:2048]
            if stage.status == "RETRYING":
                stage.next_retry_at = datetime.now(UTC) + timedelta(
                    seconds=backoff_seconds(stage.attempt_count)
                )
        db.flush()

    fp_rec = sha256_canonical([policy.policy_snapshot_id, [e.evaluation_id for e in failed]])
    cset: CandidateSet = CandidateSet()
    filt = FilterResult()
    options: list[RecommendationCandidate] = []
    preferred: str | None = None
    ranking_notes: list[str] = []
    cset, filt, options, preferred, ranking_notes = cast(
        tuple[CandidateSet, FilterResult, list, str | None, list[str]],
        execute_stage(
            db,
            analysis,
            "recommendation",
            fp_rec,
            lambda: _recommend(infra, policy, evaluations, root),
        )[0],
    )
    validation = cast(
        ValidationOutcome,
        execute_stage(
            db,
            analysis,
            "validation",
            sha256_canonical([fp_rec, preferred]),
            lambda: validate_preferred(
                db,
                root=root,
                analysis_id=analysis.id,
                organization_id=analysis.organization_id,
                snapshot=infra,
                policy_snapshot=policy,
                evaluations=evaluations,
                cset=cset,
                filter_result=filt,
                options=options,
                preferred_option_id=preferred,
                ranking_notes=ranking_notes,
            ),
        )[0],
    )
    enrichment: RecommendationEnrichment | None = None
    enrichment_failed = False
    try:
        enrichment, _ = execute_stage(
            db,
            analysis,
            "ai_recommendation_enrichment",
            sha256_canonical([fp_rec, validation.status.value, [c.option_id for c in options]]),
            lambda: enrich_recommendations(
                db,
                gateway=gateway or LLMGateway(),
                snapshot=infra,
                policy_snapshot=policy,
                evaluations=evaluations,
                options=options,
                validation=validation,
            ),
        )
    except ProviderError as exc:
        enrichment_failed = True
        stage = db.execute(
            select(StageExecution).where(
                StageExecution.analysis_id == analysis.id,
                StageExecution.stage_name == "ai_recommendation_enrichment",
            )
        ).scalar_one_or_none()
        if stage is not None:
            from app.workers.runner import backoff_seconds

            stage.status = "RETRYING" if stage.attempt_count < stage.max_attempts else "FAILED"
            stage.error_classification = (
                "RETRYABLE" if stage.attempt_count < stage.max_attempts else "EXHAUSTED"
            )
            stage.error_message = f"ProviderError: {exc.detail}"[:2048]
            if stage.status == "RETRYING":
                stage.next_retry_at = datetime.now(UTC) + timedelta(
                    seconds=backoff_seconds(stage.attempt_count)
                )
        db.flush()

    package = cast(
        DecisionPackage,
        execute_stage(
            db,
            analysis,
            "decision_package",
            sha256_canonical([fp_rec, validation.status.value]),
            lambda: build_decision_package(
                db,
                snapshot=infra,
                policy_snapshot=policy,
                evaluations=evaluations,
                ai_result=ai_result,
                claim_verifications=ai_verifications,
                validation=validation,
                options=options,
                preferred_option_id=preferred,
                enrichment=enrichment,
            ),
        )[0],
    )

    anchors = build_anchors(
        package,
        infra,
        workspace_fingerprint=analysis.workspace_fingerprint,
        business_unit_id=business_unit_id,
        policy_scopes={
            r.requirement_id: (
                r.policy_version_id,
                policy.requirement_scopes.get(r.requirement_id, "ORG"),
            )
            for r in policy.requirements
        },
        root=root,
    )
    persist_anchors(db, anchors)

    coverage_gaps = sum(
        1
        for e in evaluations
        if e.outcome
        in (Outcome.INSUFFICIENT_EVIDENCE, Outcome.NOT_VERIFIABLE, Outcome.PENDING_REVIEW)
    )
    warnings: list[str] = []
    if coverage_gaps:
        warnings.append(f"{coverage_gaps} policy evaluations require additional evidence or review")
    if ai_failed:
        warnings.append(
            "AI explanation unavailable (retryable); deterministic results remain valid"
        )
    if enrichment_failed:
        warnings.append(
            "AI recommendation enrichment unavailable (retryable); deterministic results remain valid"
        )
    if warnings:
        analysis.status = "COMPLETED_WITH_WARNINGS"
    else:
        analysis.status = "COMPLETED"
    analysis.coverage = {
        "evaluation_counts": {
            o.value: sum(1 for e in evaluations if e.outcome == o) for o in Outcome
        },
        "ai_metrics": ai_metrics,
    }
    analysis.limitations = warnings + infra.claim_envelope.limitations
    analysis.versions = package.versions
    analysis.finished_at = datetime.now(UTC)
    db.commit()
    log_event(
        logger,
        "assessment_completed",
        analysis_id=analysis.id,
        status=analysis.status,
        preferred_option=preferred,
    )
    return package


def _recommend(
    infra: InfrastructureSnapshot,
    policy: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    root: Path,
) -> tuple[CandidateSet, FilterResult, list, str | None, list[str]]:
    """Generate, filter, tradeoff-analyse and rank remediation candidates.

    Purpose: Chains generate_candidates, filter_candidates against simulated policy,
             analyze_tradeoffs and rank_candidates, returning the candidate set, filter
             result, ranked options, preferred option id and ranking notes.
    Use case: The recommendation stage selects the app-SG restriction as preferred option
              for the rds.tf:46 public ingress failure.
    Tables: none (pure helper)
    """
    cset = generate_candidates(infra, policy, evaluations, root=root)
    filt = filter_candidates(
        cset, snapshot=infra, policy_snapshot=policy, evaluations=evaluations, root=root
    )
    tradeoffs = analyze_tradeoffs(filt.feasible)
    options, preferred, notes = rank_candidates(
        filt.feasible,
        snapshot=infra,
        policy_snapshot=policy,
        evaluations=evaluations,
        tradeoffs=tradeoffs,
    )
    return cset, filt, options, preferred, notes


__all__ = ["STAGES", "run_security_assessment", "execute_stage", "snapshot_root"]
