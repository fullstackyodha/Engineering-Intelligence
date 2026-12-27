"""Versioned deterministic policy evaluators (§6.8, §6.9, §20.3.2)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.domains.policy_engine.exceptions import exception_applies
from app.shared.contracts.infrastructure import (
    InfrastructureSnapshot,
    Resource,
    ValueStatus,
)
from app.shared.contracts.policy import (
    Condition,
    ConditionOperator,
    EvaluatorRef,
    Outcome,
    PolicyEvaluation,
    PolicyRequirement,
    PolicySnapshot,
)
from app.shared.versioning import sha256_canonical

EVALUATOR_VERSION = "1.0.0"
UNRESTRICTED = {"0.0.0.0/0", "::/0", "*"}


def _attr_value(res: Resource, path: str) -> tuple[bool, Any, str]:
    """Return a resource attribute value only when known and non-sensitive.

    Purpose: Treats missing, UNKNOWN or SENSITIVE attributes as insufficient evidence and
             otherwise returns the value with its value_status.
    Use case: Computed CIDR blocks that cannot be resolved yield INSUFFICIENT_EVIDENCE
              instead of a false PASS.
    Tables: none (pure helper)
    """
    attr = res.attributes.get(path)
    if attr is None or attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
        return False, None, "INSUFFICIENT_EVIDENCE"
    return True, attr.value, attr.value_status.value


def _evaluate_condition(cond: Condition, res: Resource) -> tuple[Outcome, str]:
    """Evaluate a generic requirement condition against a resource.

    Purpose: Handles EVIDENCE_REQUIRED, EXISTS and attribute-operator conditions,
             returning NOT_VERIFIABLE or INSUFFICIENT_EVIDENCE when evidence is missing
             rather than assuming compliance.
    Use case: A requirement forbidding public ingress checks the attribute operator and
              returns UNKNOWN-safe outcomes when the value is unresolved.
    Tables: none (pure helper)
    """
    if cond.operator == ConditionOperator.EVIDENCE_REQUIRED:
        return Outcome.NOT_VERIFIABLE, "Required external evidence is not available"
    if cond.operator == ConditionOperator.EXISTS:
        present = cond.attribute in res.attributes and res.attributes[
            cond.attribute
        ].value_status not in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE)
        return (
            Outcome.PASS if present else Outcome.INSUFFICIENT_EVIDENCE
        ), "Attribute existence check"
    assert cond.attribute is not None
    known, actual, _ = _attr_value(res, cond.attribute)
    if not known:
        return Outcome.INSUFFICIENT_EVIDENCE, f"Attribute '{cond.attribute}' missing or unknown"
    expected = cond.expected_value
    op = cond.operator
    if op == ConditionOperator.EQUALS:
        ok = actual == expected
    elif op == ConditionOperator.NOT_EQUALS:
        ok = actual != expected
    elif op == ConditionOperator.GTE:
        ok = isinstance(actual, (int, float)) and actual >= expected
    elif op == ConditionOperator.LTE:
        ok = isinstance(actual, (int, float)) and actual <= expected
    elif op == ConditionOperator.IN:
        ok = actual in (expected or [])
    elif op == ConditionOperator.NOT_IN:
        ok = actual not in (expected or [])
    elif op == ConditionOperator.CONTAINS:
        ok = expected in actual if isinstance(actual, (str, list, dict)) else False
    elif op == ConditionOperator.NOT_CONTAINS:
        ok = expected not in actual if isinstance(actual, (str, list, dict)) else False
    else:
        return Outcome.NOT_VERIFIABLE, f"Unsupported operator {op}"
    return (
        Outcome.PASS if ok else Outcome.FAIL
    ), f"{cond.attribute}={actual!r} operator {op.value} expected {expected!r}"


def _eval_unrestricted_ingress(cond: Condition, res: Resource) -> tuple[Outcome, str]:
    """Detect 0.0.0.0/0 or ::/0 ingress rules on security-group semantics.

    Purpose: Specialised evaluator for unrestricted ingress: returns NOT_APPLICABLE for
             egress, FAIL for world-open CIDRs, PASS for restricted rules and
             INSUFFICIENT_EVIDENCE when CIDRs are unknown.
    Use case: The seeded demo security group rule with cidr_blocks = ["0.0.0.0/0"] on
              rds.tf:46 fails ORG-NET-01.
    Tables: none (pure helper)
    """
    cidrs: list[Any] = []
    unknown = False
    is_ingress = (
        res.resource_type == "aws_security_group"
        or str(res.attr_value("type") or "ingress").lower() == "ingress"
    )
    if not is_ingress:
        return Outcome.NOT_APPLICABLE, "Rule is not an ingress rule"
    for path, attr in res.attributes.items():
        if not path.endswith(".cidr_blocks") and path != "cidr_blocks":
            continue
        if res.resource_type == "aws_security_group" and not path.startswith("ingress."):
            continue
        if attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
            unknown = True
        else:
            cidrs.extend(attr.value if isinstance(attr.value, list) else [attr.value])
    if any(c in UNRESTRICTED for c in cidrs if isinstance(c, str)):
        return Outcome.FAIL, "Unrestricted ingress CIDR declared"
    if unknown:
        return Outcome.INSUFFICIENT_EVIDENCE, "Ingress CIDR expression unresolved"
    return Outcome.PASS, "No unrestricted ingress CIDR declared"


def _eval_iam_wildcard(cond: Condition, res: Resource) -> tuple[Outcome, str]:
    """Detect wildcard actions or resources in IAM policy documents.

    Purpose: Parses policy attributes and returns FAIL when Action or Resource contains
             '*', PASS when explicit, and INSUFFICIENT_EVIDENCE when the policy is
             unresolved or sensitive.
    Use case: An IAM role with Action '*' in its inline policy is flagged by the
              IAM-LEAST-PRIVILEGE requirement.
    Tables: none (pure helper)
    """
    for path, attr in res.attributes.items():
        if path != "policy":
            continue
        if attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
            return Outcome.INSUFFICIENT_EVIDENCE, "IAM policy document unresolved"
        text = attr.value if isinstance(attr.value, str) else json.dumps(attr.value)
        if (
            '"Resource": "*"' in text
            or '"Resource":"*"' in text
            or '"Action": "*"' in text
            or '"Action":"*"' in text
        ):
            return Outcome.FAIL, "Wildcard IAM action or resource declared"
    return Outcome.PASS, "No wildcard IAM action or resource in declared policy"


def _eval_ecs_role_separation(cond: Condition, res: Resource) -> tuple[Outcome, str]:
    """Check that ECS execution and task role ARNs are distinct and known.

    Purpose: Returns INSUFFICIENT_EVIDENCE when either role ARN is missing/unresolved,
             FAIL when they are identical and PASS when they differ.
    Use case: An ECS task definition reusing one role for execution and task is flagged by
              the ECS-Roles-Separation requirement.
    Tables: none (pure helper)
    """
    exec_attr = res.attributes.get("execution_role_arn")
    task_attr = res.attributes.get("task_role_arn")
    if (
        not exec_attr
        or not task_attr
        or any(
            a.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE)
            for a in (exec_attr, task_attr)
        )
    ):
        return Outcome.INSUFFICIENT_EVIDENCE, "Task or execution role ARN is missing or unresolved"
    if exec_attr.value == task_attr.value:
        return Outcome.FAIL, "Task role and execution role are identical"
    return Outcome.PASS, "Task role and execution role are distinct"


def _eval_cloudwatch_log_retention(cond: Condition, res: Resource) -> tuple[Outcome, str]:
    """Require an explicit CloudWatch log retention period.

    Purpose: Returns INSUFFICIENT_EVIDENCE when retention_in_days is absent or unknown and
             PASS when explicitly set.
    Use case: A log group using the default never-expire setting is reported as
              insufficient evidence rather than compliant.
    Tables: none (pure helper)
    """
    attr = res.attributes.get("retention_in_days")
    if attr is None or attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
        return Outcome.INSUFFICIENT_EVIDENCE, "Log retention is not explicitly configured"
    return Outcome.PASS, f"Log retention explicitly configured as {attr.value!r}"


EVALUATORS: dict[str, Callable[[Condition, Resource], tuple[Outcome, str]]] = {
    "generic-attribute-evaluator": _evaluate_condition,
    "graph-no-unrestricted-ingress": _eval_unrestricted_ingress,
    "iam-no-wildcard": _eval_iam_wildcard,
    "ecs-role-separation": _eval_ecs_role_separation,
    "cloudwatch-log-retention": _eval_cloudwatch_log_retention,
}


def _applicable(req: PolicyRequirement, res: Resource, env_id: str | None, project_id: str) -> bool:
    """Check requirement applicability against resource and scope filters.

    Purpose: Matches resource_types, environments, projects, accounts and regions filters
             in the requirement applicability block so out-of-scope resources are skipped.
    Use case: A production-only requirement is not evaluated against staging resources.
    Tables: none (pure helper)
    """
    app = req.applicability
    if app.resource_types and res.resource_type not in app.resource_types:
        return False
    if app.environments and env_id not in app.environments:
        return False
    if app.projects and project_id not in app.projects:
        return False
    if app.accounts and res.account_id and res.account_id not in app.accounts:
        return False
    if app.regions and res.region and res.region not in app.regions:
        return False
    return True


def evaluate_policy(
    snapshot: PolicySnapshot, infra: InfrastructureSnapshot
) -> list[PolicyEvaluation]:
    """Evaluate a policy snapshot against the infrastructure snapshot.

    Purpose: Maps each effective requirement to matching subject resources, applies
             project/environment applicability and active exceptions, runs the specialised
             or generic condition evaluator with evidence references and returns
             PolicyEvaluation records with deterministic outcomes (no unknown-as-pass).
    Use case: ORG-NET-01 produces FAIL for the world-open rule at rds.tf:46 while
              unrelated resources are NOT_APPLICABLE or PASS.
    Tables: none (pure helper)
    """
    results: list[PolicyEvaluation] = []
    evidence_by_subject: dict[str, list[str]] = {}
    for ev in infra.evidence:
        evidence_by_subject.setdefault(ev.subject_resource or "", []).append(ev.evidence_id)
    env_id = infra.metadata.environment_id or infra.claim_envelope.scope.get("environment_id")
    project_id = infra.metadata.project_id
    at = infra.metadata.captured_at

    for req in snapshot.requirements:
        rtype = req.subject_selector.resource_type
        subjects = [
            r
            for r in infra.resources
            if r.classification == "resource"
            and (not rtype or r.resource_type == rtype)
            and _applicable(req, r, env_id, project_id)
        ]
        if not subjects:
            results.append(
                PolicyEvaluation(
                    evaluation_id=f"eval:{sha256_canonical([snapshot.policy_snapshot_id, req.requirement_id, 'NA'])[:16]}",
                    analysis_id=infra.metadata.analysis_id,
                    policy_snapshot_id=snapshot.policy_snapshot_id,
                    requirement_id=req.requirement_id,
                    outcome=Outcome.NOT_APPLICABLE,
                    reason="No applicable resource for requirement scope",
                    evaluator=EvaluatorRef(id=req.evaluator.id, version=req.evaluator.version),
                )
            )
            continue
        evaluator = EVALUATORS.get(req.evaluator.id, _evaluate_condition)
        for res in subjects:
            if req.evaluation_method.value == "MANUAL":
                outcome, reason = Outcome.PENDING_REVIEW, "Manual review required"
            elif req.evaluation_method.value == "AI_ASSISTED":
                outcome, reason = (
                    Outcome.PENDING_REVIEW,
                    "AI-assisted requirement is not an authority",
                )
            elif req.evaluation_method.value == "EVIDENCE_ASSISTED":
                outcome, reason = (
                    Outcome.NOT_VERIFIABLE,
                    "Evidence-assisted requirement requires approved external evidence",
                )
            else:
                outcome, reason = evaluator(req.condition, res)
            ev_refs = evidence_by_subject.get(res.terraform_address, [])
            if req.condition.attribute:
                ev_refs = [f"ev:{res.terraform_address}:{req.condition.attribute}"] + ev_refs
            results.append(
                PolicyEvaluation(
                    evaluation_id=f"eval:{sha256_canonical([snapshot.policy_snapshot_id, req.requirement_id, res.terraform_address])[:16]}",
                    analysis_id=infra.metadata.analysis_id,
                    policy_snapshot_id=snapshot.policy_snapshot_id,
                    requirement_id=req.requirement_id,
                    subject_id=res.terraform_address,
                    outcome=outcome,
                    reason=reason,
                    evidence_refs=sorted(set(ev_refs)),
                    evaluator=EvaluatorRef(id=req.evaluator.id, version=req.evaluator.version),
                )
            )
            if outcome == Outcome.FAIL:
                for exc in snapshot.resolved_exceptions:
                    if exception_applies(
                        exc,
                        requirement_id=req.requirement_id,
                        project_id=project_id,
                        environment_id=env_id,
                        analysis_time=at,
                    ):
                        results.append(
                            PolicyEvaluation(
                                evaluation_id=f"eval:{sha256_canonical([snapshot.policy_snapshot_id, req.requirement_id, res.terraform_address, exc.exception_id])[:16]}",
                                analysis_id=infra.metadata.analysis_id,
                                policy_snapshot_id=snapshot.policy_snapshot_id,
                                requirement_id=req.requirement_id,
                                subject_id=res.terraform_address,
                                outcome=Outcome.EXCEPTION_APPROVED,
                                reason=f"Approved exception {exc.exception_id} covers retained FAIL; "
                                f"compensating controls: {', '.join(exc.compensating_controls)}",
                                evidence_refs=sorted(set(ev_refs)),
                                evaluator=EvaluatorRef(
                                    id=req.evaluator.id, version=req.evaluator.version
                                ),
                            )
                        )
    return results
