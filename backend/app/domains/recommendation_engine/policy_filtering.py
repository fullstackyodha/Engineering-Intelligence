"""Hard policy/feasibility constraints applied before ranking (§8.3, §9.3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.domains.policy_engine.evaluators import evaluate_policy
from app.domains.recommendation_engine.candidate_generation import CandidateSet, ProposedChange
from app.shared.contracts.infrastructure import (
    InfrastructureSnapshot,
    ResourceAttribute,
    ValueStatus,
)
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import RecommendationCandidate


@dataclass
class FilterResult:
    feasible: list[RecommendationCandidate] = field(default_factory=list)
    rejected: list[RecommendationCandidate] = field(default_factory=list)
    proposed_state: dict[str, InfrastructureSnapshot] = field(default_factory=dict)
    post_change_evaluations: dict[str, list[PolicyEvaluation]] = field(default_factory=dict)


def simulate_proposed_state(
    snapshot: InfrastructureSnapshot, change: ProposedChange
) -> InfrastructureSnapshot:
    """Rebuild the normalized resource view for one proposed change without mutating inputs.

    Purpose: Clones the snapshot and rewrites the subject resource's attributes with the
             change's expected values so post-change policy evaluation can run without
             mutating inputs.
    Use case: After replacing 0.0.0.0/0 with the ECS tasks security group reference, the
              simulated snapshot is re-evaluated against ORG-NET-01.
    Tables: none (pure helper)
    """
    proposed = snapshot.model_copy(deep=True)
    for res in proposed.resources:
        if res.terraform_address != change.subject:
            continue
        for path, value in change.expected_attributes.items():
            if value is None:
                res.attributes.pop(path, None)
            else:
                res.attributes[path] = ResourceAttribute(
                    attribute_path=path,
                    value=value,
                    value_status=ValueStatus.DECLARED,
                    provenance="proposed_change",
                )
    return proposed


def _feasibility_errors(change: ProposedChange, root: Path) -> list[str]:
    """Check that a candidate's source file and expected changes are feasible.

    Purpose: Verifies the source file exists inside the snapshot root and that the change
             declares expected attribute updates, collecting rejection reasons.
    Use case: A candidate referencing a file removed from the snapshot is filtered out
              before ranking.
    Tables: none (pure helper)
    """
    errors: list[str] = []
    source = (root / change.source_file).resolve()
    if not source.is_relative_to(root.resolve()) or not source.is_file():
        errors.append(f"Source file '{change.source_file}' is not present in the snapshot root")
    if not change.expected_attributes:
        errors.append("Proposed change declares no expected attribute changes")
    return errors


def filter_candidates(
    cset: CandidateSet,
    *,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    root: Path,
) -> FilterResult:
    """Reject mandatory-policy violations and infeasible options before ranking.

    Purpose: For each candidate simulates the post-change state, re-evaluates effective
             policy, rejects feasibility errors, unresolved mandatory requirements and new
             FAIL conditions, and records accepted post-change evaluations for validation.
    Use case: A candidate that fixes public ingress but breaks another BLOCK requirement
              is rejected; the app-SG option survives for ranking.
    Tables: none (pure helper)
    """
    result = FilterResult()
    mandatory = {
        r.requirement_id: r for r in policy_snapshot.requirements if r.enforcement.value == "BLOCK"
    }
    original_by_key = {(e.requirement_id, e.subject_id): e for e in evaluations}

    for candidate in cset.candidates:
        change = cset.changes[candidate.option_id]
        feasibility = _feasibility_errors(change, root)
        proposed = simulate_proposed_state(snapshot, change)
        post_evals = evaluate_policy(policy_snapshot, proposed)
        result.proposed_state[candidate.option_id] = proposed
        result.post_change_evaluations[candidate.option_id] = post_evals

        policy_errors: list[str] = []
        for pe in post_evals:
            if pe.subject_id != change.subject or pe.requirement_id not in mandatory:
                continue
            if pe.outcome == Outcome.FAIL:
                policy_errors.append(f"{pe.requirement_id} FAIL: {pe.reason}")
            elif pe.outcome in (Outcome.INSUFFICIENT_EVIDENCE, Outcome.NOT_VERIFIABLE):
                prior = original_by_key.get((pe.requirement_id, pe.subject_id))
                # Unchanged non-improving unknowns are not introduced by this patch.
                if not prior or prior.outcome != pe.outcome:
                    policy_errors.append(f"{pe.requirement_id} {pe.outcome.value}: {pe.reason}")

        candidate.policy_compatible = not policy_errors
        candidate.policy_rejection_reasons = policy_errors
        candidate.feasibility_rejection_reasons = feasibility
        if policy_errors or feasibility:
            candidate.validation_status = "REJECTED"  # type: ignore[assignment]
            result.rejected.append(candidate)
        else:
            result.feasible.append(candidate)
    return result
