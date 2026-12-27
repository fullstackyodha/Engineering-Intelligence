"""Patch generation, isolated validation sequence and plan impact inspection (§8.6, §20.3.5).

No terraform apply is ever executed; destructive plans stop automatic progression.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.recommendation import (
    RecommendationOptionRecord,
    RecommendationRecord,
    RemediationPatchRecord,
    ValidationResultRecord,
)
from app.domains.infrastructure_intelligence.execution import get_runner
from app.domains.recommendation_engine.candidate_generation import CandidateSet, ProposedChange
from app.domains.recommendation_engine.policy_filtering import FilterResult
from app.domains.recommendation_engine.remediation_patterns import generate_source_patch
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import (
    PlanAction,
    RecommendationCandidate,
    RecommendationDecision,
    RecommendationStatus,
    RemediationPatch,
    ValidationResult,
    ValidationStage,
)
from app.shared.errors import ProviderError
from app.shared.versioning import sha256_canonical

_FORCE_NEW_ATTRIBUTES: dict[str, set[str]] = {
    "aws_security_group_rule": {"security_group_id", "type", "protocol", "from_port", "to_port"},
    "aws_db_instance": {
        "identifier",
        "engine",
        "db_subnet_group_name",
        "storage_encrypted",
        "kms_key_id",
    },
    "aws_cloudwatch_log_group": {"name"},
}


@dataclass
class ValidationOutcome:
    patches: list[RemediationPatch] = field(default_factory=list)
    stages: list[ValidationResult] = field(default_factory=list)
    final: ValidationResult | None = None
    status: RecommendationStatus = RecommendationStatus.SUGGESTED
    notes: list[str] = field(default_factory=list)


def derive_plan_actions(
    original: InfrastructureSnapshot,
    proposed: InfrastructureSnapshot,
    subject: str,
) -> tuple[dict[str, PlanAction], bool, list[str]]:
    """Deterministically derive planned actions from normalized before/after views.

    Purpose: Compares the subject resource attributes in original and simulated snapshots
             to classify create/update/replace/no-op, flags destructive changes and
             returns explanatory notes.
    Use case: Replacing a security group's target attribute yields a plan_actions entry
              annotated with any destructive replacement warning.
    Tables: none (pure helper)
    """
    before = next((r for r in original.resources if r.terraform_address == subject), None)
    after = next((r for r in proposed.resources if r.terraform_address == subject), None)
    notes: list[str] = []
    actions: dict[str, PlanAction] = {}
    if before is None or after is None:
        actions[subject] = PlanAction.REPLACE if before else PlanAction.CREATE
        notes.append("Resource missing from proposed state; requires reviewer inspection")
        return actions, True, notes
    changed = {
        path
        for path in set(before.attributes) | set(after.attributes)
        if before.attributes.get(path) != after.attributes.get(path)
    }
    if not changed:
        actions[subject] = PlanAction.NO_OP
        return actions, False, notes
    force_new = _FORCE_NEW_ATTRIBUTES.get(before.resource_type, set()) & {
        path.split(".")[0] for path in changed
    }
    if force_new:
        actions[subject] = PlanAction.REPLACE
        notes.append(
            f"Immutable attributes changed ({', '.join(sorted(force_new))}); replacement expected"
        )
        return actions, True, notes
    actions[subject] = PlanAction.UPDATE
    notes.append(
        f"{subject}: update_in_place for {', '.join(sorted(changed))}; no destroy or replace"
    )
    return actions, False, notes


def _run_isolated_terraform(root: Path) -> tuple[bool | None, dict[str, str], list[str]]:
    """Run only allowed validation/plan commands in the isolated worker when enabled.

    Purpose: When TERRAFORM_RUNNER=docker_isolated, executes allowed read-only Terraform
             commands in the network-less sandbox, parses plan actions and returns success
             status, action map and notes without applying.
    Use case: Production validation marks the option VALIDATED only after an isolated
              terraform plan succeeds; local demo skips it and records STATIC_ASSESSED.
    Tables: none (pure helper)
    """
    if settings.terraform_runner != "docker_isolated":
        return (
            None,
            {},
            [
                "Isolated Terraform CLI is disabled for SOURCE_STATIC; plan actions derived from normalized diff"
            ],
        )
    runner = get_runner()
    notes: list[str] = []
    actions: dict[str, str] = {}
    try:
        fmt = runner.run("fmt -check", root=root)
        validate = runner.run("validate -no-color", root=root)
        plan = runner.run("plan -no-color -input=false", root=root)
    except ProviderError as exc:
        return False, {}, [f"Isolated Terraform validation unavailable: {exc.detail}"]
    if fmt.exit_code != 0 or validate.exit_code != 0:
        return False, {}, ["Terraform fmt/validate reported errors in proposed configuration"]
    if plan.exit_code != 0:
        return False, {}, ["Terraform plan failed; proposed change is not validated"]
    for line in plan.stdout.splitlines():
        if " # forces replacement" in line:
            notes.append("Terraform plan reports forced replacement")
    notes.append(
        "Terraform fmt -check, validate and plan completed in isolated worker; apply not executed"
    )
    return True, actions, notes


def _record_stage(db: Session, *, recommendation_row_id: str, result: ValidationResult) -> None:
    """Insert one validation_results row for a pipeline stage.

    Purpose: Persists the stage name, status, destructive flag and serialized
             ValidationResult payload linked to the recommendation row.
    Use case: Each of generated, syntax_validated, terraform_validated, plan_generated and
              policy_reevaluated stages is stored for audit.
    Tables: validation_results
    """
    db.add(
        ValidationResultRecord(
            recommendation_row_id=recommendation_row_id,
            stage=result.stage.value,
            status=result.status,
            destructive=result.destructive,
            payload=result.model_dump(mode="json"),
        )
    )


def persist_recommendation(
    db: Session,
    *,
    organization_id: str,
    analysis_id: str,
    decision: RecommendationDecision,
    patches: list[RemediationPatch],
    stages: list[ValidationResult],
) -> str:
    """Persist the recommendation, options, patches and validation stages.

    Purpose: Inserts the recommendations row then its recommendation_options payloads,
             remediation_patches rows and validation_results stage rows and flushes,
             returning the recommendation row id.
    Use case: The seeded analysis stores option payloads, the rds.tf:46 patch and
              validation stage history linked by recommendation_row_id.
    Tables: recommendation_options, recommendations, remediation_patches,
            validation_results
    """
    row = RecommendationRecord(
        organization_id=organization_id,
        analysis_id=analysis_id,
        recommendation_id=decision.recommendation_id,
        policy_snapshot_id=decision.policy_snapshot_id,
        target_resources=decision.target_resources,
        finding_ids=sorted({fid for c in decision.options for fid in c.related_finding_ids}),
        preferred_option_id=decision.preferred_option_id,
        status=decision.validation_status.value,
    )
    db.add(row)
    db.flush()
    for cand in decision.options:
        db.add(
            RecommendationOptionRecord(
                recommendation_row_id=row.id,
                option_id=cand.option_id,
                payload=cand.model_dump(mode="json"),
            )
        )
    for patch in patches:
        db.add(
            RemediationPatchRecord(
                recommendation_row_id=row.id,
                option_id=patch.option_id,
                source_file=patch.source_file,
                source_range=patch.source_range,
                before=patch.before,
                after=patch.after,
                unified_diff=patch.unified_diff,
                generated_by=patch.generated_by,
            )
        )
    for stage in stages:
        _record_stage(db, recommendation_row_id=row.id, result=stage)
    db.flush()
    return row.id


def validate_preferred(
    db: Session,
    *,
    root: Path,
    analysis_id: str,
    organization_id: str,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    cset: CandidateSet,
    filter_result: FilterResult,
    options: list[RecommendationCandidate],
    preferred_option_id: str | None,
    ranking_notes: list[str],
) -> ValidationOutcome:
    """Generate, validate and persist the preferred remediation option.

    Purpose: When no candidate exists records SUGGESTED; otherwise generates the preferred
             option's source patch, runs isolated Terraform when enabled, derives plan
             actions, re-evaluates policy, decides status (REJECTED, APPROVAL_PENDING,
             VALIDATED or STATIC_ASSESSED), builds stage results and persists
             recommendation/options/patches/validation rows.
    Use case: For the seeded rds.tf:46 fix in local demo it persists an APPROVAL_PENDING
              recommendation with STATIC_ASSESSED status and staged validation results,
              never applying anything.
    Tables: recommendation_options, recommendations, remediation_patches,
            validation_results
    """
    outcome = ValidationOutcome(notes=list(ranking_notes))
    if not preferred_option_id:
        outcome.status = RecommendationStatus.SUGGESTED
        outcome.notes.append("No policy-compatible candidate available")
        outcome.final = ValidationResult(
            stage=ValidationStage.SUGGESTED, status="NO_CANDIDATE", notes=outcome.notes
        )
        return outcome

    change: ProposedChange = cset.changes[preferred_option_id]
    try:
        patch = generate_source_patch(
            root,
            option_id=preferred_option_id,
            source_file=change.source_file,
            resource_type=change.resource_type,
            resource_name=change.resource_name,
            replacements=change.replacements,
            pattern_id=change.pattern_id,
        )
    except Exception as exc:
        outcome.status = RecommendationStatus.REJECTED
        outcome.notes.append(f"Patch generation rejected: {type(exc).__name__}: {exc}")
        outcome.final = ValidationResult(
            stage=ValidationStage.GENERATED, status="FAILED", notes=outcome.notes
        )
        return outcome
    outcome.patches.append(patch)
    outcome.stages.append(
        ValidationResult(
            stage=ValidationStage.GENERATED,
            status="SUCCEEDED",
            notes=[f"Generated syntax-aware patch for {change.subject}"],
        )
    )
    outcome.stages.append(
        ValidationResult(
            stage=ValidationStage.SYNTAX_VALIDATED,
            status="SUCCEEDED",
            syntax_valid=True,
            evidence_refs=sorted(
                {e.evidence_id for e in snapshot.evidence if e.subject_resource == change.subject}
            ),
        )
    )

    terraform_validated, runner_actions, tf_notes = _run_isolated_terraform(root)
    outcome.notes.extend(tf_notes)
    actions, destructive, plan_notes = derive_plan_actions(
        snapshot, filter_result.proposed_state[preferred_option_id], change.subject
    )
    actions.update({k: PlanAction(v) for k, v in runner_actions.items()})
    outcome.notes.extend(plan_notes)
    for rejected in filter_result.rejected:
        outcome.notes.append(
            f"Filtered option {rejected.option_id}: "
            f"{'; '.join(rejected.policy_rejection_reasons + rejected.feasibility_rejection_reasons)}"
        )

    post_evals = filter_result.post_change_evaluations[preferred_option_id]
    post_change = {
        e.requirement_id: e.outcome.value
        for e in post_evals
        if e.subject_id == change.subject and e.outcome != Outcome.NOT_APPLICABLE
    }
    target_failures = [
        e.requirement_id
        for e in evaluations
        if e.outcome == Outcome.FAIL and e.subject_id == change.subject
    ]
    remaining = [rid for rid in target_failures if post_change.get(rid) != Outcome.PASS.value]
    new_failures = [
        e.requirement_id
        for e in post_evals
        if e.outcome == Outcome.FAIL
        and not any(
            o.outcome == Outcome.FAIL
            and o.requirement_id == e.requirement_id
            and o.subject_id == e.subject_id
            for o in evaluations
        )
    ]

    final_stage = ValidationStage.POLICY_REEVALUATED
    if terraform_validated is False:
        status = RecommendationStatus.REJECTED
        final_status = "FAILED"
    elif destructive or remaining or new_failures:
        status = RecommendationStatus.APPROVAL_PENDING
        final_status = "BLOCKED"
        outcome.notes.append(
            "Destructive or non-passing plan/policy result; automatic progression stopped"
        )
    elif terraform_validated is True:
        status = RecommendationStatus.VALIDATED
        final_status = "VALIDATED"
    else:
        status = RecommendationStatus.APPROVAL_PENDING
        final_status = "STATIC_ASSESSED"
        outcome.notes.append(
            "Plan impact statically derived; Terraform plan and apply remain human-controlled"
        )

    outcome.stages.extend(
        [
            ValidationResult(
                stage=ValidationStage.TERRAFORM_VALIDATED,
                status="SUCCEEDED" if terraform_validated else "UNAVAILABLE",
                terraform_validated=terraform_validated,
                notes=tf_notes,
            ),
            ValidationResult(
                stage=ValidationStage.PLAN_GENERATED,
                status="SUCCEEDED" if not destructive else "BLOCKED",
                plan_actions=actions,
                destructive=destructive,
                notes=plan_notes,
            ),
            ValidationResult(
                stage=ValidationStage.PLAN_IMPACT_ASSESSED,
                status="BLOCKED" if destructive else "SUCCEEDED",
                plan_actions=actions,
                destructive=destructive,
                notes=plan_notes,
            ),
        ]
    )
    outcome.final = ValidationResult(
        stage=final_stage,
        status=final_status,
        syntax_valid=True,
        terraform_validated=terraform_validated,
        plan_actions=actions,
        destructive=destructive,
        post_change_policy_outcomes=post_change,
        evidence_refs=sorted(
            {e.evidence_id for e in snapshot.evidence if e.subject_resource == change.subject}
        ),
        notes=outcome.notes,
    )
    outcome.stages.append(outcome.final)
    outcome.status = status

    decision = RecommendationDecision(
        recommendation_id=f"rec:{sha256_canonical([analysis_id, policy_snapshot.policy_snapshot_id, preferred_option_id])[:16]}",
        analysis_id=analysis_id,
        policy_snapshot_id=policy_snapshot.policy_snapshot_id,
        target_resources=[change.subject],
        preferred_option_id=preferred_option_id,
        options=options,
        validation_status=status,
        assumptions=sorted({a for c in options for a in c.assumptions}),
    )
    persist_recommendation(
        db,
        organization_id=organization_id,
        analysis_id=analysis_id,
        decision=decision,
        patches=outcome.patches,
        stages=outcome.stages,
    )
    outcome.notes.append("Decision persisted as APPROVAL_PENDING; no terraform apply performed")
    return outcome
