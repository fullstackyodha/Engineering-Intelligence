"""Controlled typed expression vocabulary and publication validation (§20.3.1, ADR-049)."""

from __future__ import annotations

from app.shared.contracts.policy import ConditionOperator, PolicyRequirement
from app.shared.errors import InvalidRuleError

SUPPORTED_ATTRIBUTES: dict[str, frozenset[str]] = {
    "aws_db_instance": frozenset(
        {
            "publicly_accessible",
            "storage_encrypted",
            "backup_retention_period",
            "deletion_protection",
            "kms_key_id",
            "vpc_security_group_ids",
            "db_subnet_group_name",
        }
    ),
    "aws_security_group": frozenset({"ingress", "egress"}),
    "aws_security_group_rule": frozenset(
        {"cidr_blocks", "from_port", "to_port", "type", "security_group_id"}
    ),
    "aws_s3_bucket_public_access_block": frozenset(
        {
            "block_public_acls",
            "block_public_policy",
            "ignore_public_acls",
            "restrict_public_buckets",
        }
    ),
    "aws_s3_bucket_policy": frozenset({"policy"}),
    "aws_cloudwatch_log_group": frozenset({"retention_in_days"}),
    "aws_cloudfront_distribution": frozenset({"origin", "origin_access_control_id"}),
    "aws_ecs_task_definition": frozenset(
        {"execution_role_arn", "task_role_arn", "container_definitions"}
    ),
    "aws_ecs_service": frozenset({"network_configuration", "load_balancer"}),
    "aws_iam_role_policy": frozenset({"policy"}),
    "aws_dynamodb_table": frozenset({"point_in_time_recovery"}),
    "aws_launch_template": frozenset({"network_interfaces"}),
    "aws_lb_listener": frozenset({"protocol", "port", "load_balancer_arn"}),
    "*": frozenset({"*"}),
}

ALLOWED_OPERATORS = frozenset(op.value for op in ConditionOperator)


def validate_requirement(req: PolicyRequirement) -> list[str]:
    """Reject unsupported operators/attributes during publication, not at evaluation time.

    Purpose: Rejects unsupported condition operators, attributes not in the evaluator's
             supported map for a resource type, and unknown specialised evaluators during
             publication rather than at assessment time.
    Use case: Publishing a requirement with an unsupported operator returns errors before
              any policy_version becomes approvable.
    Tables: none (pure helper)
    """
    errors: list[str] = []
    if req.condition.operator.value not in ALLOWED_OPERATORS:
        errors.append(f"Unsupported operator: {req.condition.operator}")
    rtype = req.subject_selector.resource_type
    attr = req.condition.attribute
    if attr and rtype and rtype != "*":
        supported = SUPPORTED_ATTRIBUTES.get(rtype)
        if supported is None:
            errors.append(f"Unsupported subject resource_type: {rtype}")
        else:
            root_attr = attr.split(".")[0]
            if root_attr not in supported and "*" not in supported:
                errors.append(f"Unsupported attribute '{attr}' for {rtype}")
    if (
        req.evaluation_method.value in ("AI_ASSISTED", "MANUAL")
        and req.enforcement.value == "BLOCK"
    ):
        errors.append("AI-assisted or manual requirement cannot have BLOCK enforcement")
    return errors


def validate_requirements(requirements: list[PolicyRequirement]) -> dict[str, object]:
    """Validate a requirement list and raise on publication errors.

    Purpose: Runs validate_requirement on every item, detects duplicate requirement IDs,
             builds a validation report and raises InvalidRuleError when any error exists.
    Use case: PUT /v1/policies/{version}/requirements rejects duplicate ORG-NET-01 entries
              before persisting anything.
    Tables: none (pure helper)
    """
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    for req in requirements:
        errors.extend(f"{req.requirement_id}: {e}" for e in validate_requirement(req))
        key = (req.policy_version_id, req.requirement_id)
        if key in seen:
            errors.append(f"Duplicate requirement id in version: {key}")
        seen.add(key)
    report = {"valid": not errors, "errors": errors, "requirement_count": len(requirements)}
    if errors:
        raise InvalidRuleError("Policy publication rejected: " + "; ".join(errors))
    return report
