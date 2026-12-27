"""Deterministic normalized Terraform checks (§4.6, §17, §18.1, ADR-043)."""

from __future__ import annotations

import json
from typing import Any

from app.shared.contracts.infrastructure import (
    Coverage,
    CoverageStatus,
    Evidence,
    EvidenceClass,
    Finding,
    Resource,
    ValueStatus,
)
from app.shared.versioning import sha256_canonical

RULESET_VERSION = "1.0.0"
UNRESTRICTED = {"0.0.0.0/0", "::/0", "*"}


def _value(res: Resource, path: str) -> tuple[bool, Any, str]:
    """Read a known non-sensitive attribute value.

    Purpose: Returns (known, value, status) where missing/UNKNOWN/SENSITIVE attributes
             yield unknown so scanners never assert on unresolved values.
    Use case: Scanner rules require known CIDR values before emitting a public-ingress
              finding.
    Tables: none (pure helper)
    """
    attr = res.attributes.get(path)
    if attr is None or attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
        return False, None, "UNKNOWN"
    return True, attr.value, attr.value_status.value


def _evidence_for(res: Resource, path: str, value: Any) -> Evidence:
    """Create deterministic evidence for a scanned attribute.

    Purpose: Builds an Evidence record with evidence id ev:{address}:{path}, locator
             file#path, canonical digest of resource/path/value and classification
             TERRAFORM_DECLARED.
    Use case: Every scanner finding references the evidence for the exact cidr_blocks
              attribute that triggered it.
    Tables: none (pure helper)
    """
    locator = f"{res.source_file or 'unknown'}#{path}"
    digest = sha256_canonical({"resource": res.terraform_address, "path": path, "value": value})
    return Evidence(
        evidence_id=f"ev:{res.terraform_address}:{path}",
        source_type="terraform_attribute",
        source_locator=locator,
        subject_resource=res.terraform_address,
        digest=digest,
        classification=EvidenceClass.TERRAFORM_DECLARED,
        redaction_state="NONE",
        provenance="infrastructure_intelligence:scanners",
    )


def scan_resources(
    resources: list[Resource],
) -> tuple[list[Finding], list[Evidence], list[Coverage]]:
    """Run deterministic static security rules over parsed resources.

    Purpose: Evaluates built-in rules (EI-NET-001 public ingress, EI-EC2-001, EI-DB-003,
             EI-S3-001/002, EI-CF-001, EI-IAM-001 wildcard, EI-DDB-001,
             EI-ECS-001/002/003, EI-ALB-001) over classified resources, emitting findings
             with content fingerprints, evidence and coverage gaps for unknown values.
    Use case: The world-open cidr_blocks on rds.tf:46 produces an EI-NET-001 finding with
              fingerprint, evidence and coverage for the seeded analysis.
    Tables: none (pure helper)
    """
    findings: list[Finding] = []
    evidence: list[Evidence] = []
    coverage: list[Coverage] = []

    def emit(
        rule_id: str,
        rule_family: str,
        severity: str,
        category: str,
        res: Resource,
        path: str,
        description: str,
        condition: dict[str, Any],
    ) -> None:
        ev = _evidence_for(res, path, description)
        evidence.append(ev)
        fingerprint = sha256_canonical(
            {
                "rule_family": rule_family,
                "resource_id": res.resource_id,
                "condition": condition,
                "scope": "",
            }
        )
        findings.append(
            Finding(
                finding_id=f"finding:{fingerprint[:16]}",
                occurrence_id=f"occ:{fingerprint[:16]}",
                fingerprint=fingerprint,
                rule_id=rule_id,
                rule_version=RULESET_VERSION,
                category=category,
                severity=severity,
                affected_resources=[res.resource_id],
                source_location=ev.source_locator,
                description=description,
                evidence_refs=[ev.evidence_id],
            )
        )

    def unknown(res: Resource, path: str, reason: str) -> None:
        coverage.append(
            Coverage(
                scope=res.terraform_address,
                capability=path,
                status=CoverageStatus.UNKNOWN,
                reason=reason,
            )
        )

    for res in resources:
        if res.classification != "resource":
            continue
        rtype = res.resource_type

        # Security group ingress rules (inline blocks or standalone rule resources)
        if rtype in ("aws_security_group", "aws_security_group_rule"):
            if (
                rtype == "aws_security_group_rule"
                and str(res.attr_value("type") or "ingress").lower() != "ingress"
            ):
                continue
            for path, attr in res.attributes.items():
                if rtype == "aws_security_group" and not path.startswith("ingress."):
                    continue
                if rtype == "aws_security_group_rule" and attr.value_status == ValueStatus.UNKNOWN:
                    unknown(res, path, "Unresolved security group rule attribute")
                    continue
                if (
                    not (path.endswith(".cidr_blocks") or path == "cidr_blocks")
                    or attr.value_status == ValueStatus.UNKNOWN
                ):
                    continue
                cidrs = attr.value if isinstance(attr.value, list) else [attr.value]
                if any(c in UNRESTRICTED for c in cidrs if isinstance(c, str)):
                    ports = [
                        res.attributes[p].value
                        for p in res.attributes
                        if p.endswith("from_port") or p.endswith("to_port")
                    ]
                    is_db = any(p in (5432, 3306) for p in ports if isinstance(p, int))
                    emit(
                        "EI-NET-001",
                        "unrestricted_ingress",
                        "HIGH" if is_db else "MEDIUM",
                        "network_exposure",
                        res,
                        path,
                        f"{res.terraform_address} allows unrestricted ingress {cidrs} on {path}",
                        {"rule": "EI-NET-001", "cidrs": cidrs, "ports": ports, "path": path},
                    )

        if rtype == "aws_launch_template":
            known, val, _ = _value(res, "network_interfaces.0.associate_public_ip_address")
            if not known:
                unknown(
                    res,
                    "network_interfaces.0.associate_public_ip_address",
                    "Public IP setting not declared",
                )
            elif val is True:
                emit(
                    "EI-EC2-001",
                    "instance_public_ip",
                    "HIGH",
                    "network_exposure",
                    res,
                    "network_interfaces.0.associate_public_ip_address",
                    f"{res.terraform_address} assigns a public IP",
                    {"public_ip": True},
                )

        if rtype == "aws_db_instance":
            for path, rule_family, severity, expected, desc in (
                (
                    "publicly_accessible",
                    "rds_public_accessibility",
                    "HIGH",
                    False,
                    "RDS instance is not explicitly private",
                ),
                (
                    "storage_encrypted",
                    "rds_storage_encryption",
                    "HIGH",
                    True,
                    "RDS storage encryption is not explicitly enabled",
                ),
                (
                    "deletion_protection",
                    "rds_deletion_protection",
                    "LOW",
                    True,
                    "RDS deletion protection is not explicitly enabled",
                ),
            ):
                known, val, _ = _value(res, path)
                if not known:
                    unknown(res, path, f"Attribute {path} missing or unresolved")
                elif val != expected:
                    emit(
                        f"EI-DB-{rule_family}",
                        rule_family,
                        severity,
                        "data_protection",
                        res,
                        path,
                        f"{res.terraform_address}: {desc} (declared {val!r}, expected {expected!r})",
                        {"attribute": path, "expected": expected, "actual": val},
                    )
            known, val, _ = _value(res, "backup_retention_period")
            if known and isinstance(val, (int, float)) and val < 7:
                emit(
                    "EI-DB-003",
                    "rds_backup_retention",
                    "MEDIUM",
                    "recovery",
                    res,
                    "backup_retention_period",
                    f"{res.terraform_address} backup retention {val} is below 7 days",
                    {"attribute": "backup_retention_period", "min": 7, "actual": val},
                )

        if rtype == "aws_s3_bucket_public_access_block":
            for flag in (
                "block_public_acls",
                "block_public_policy",
                "ignore_public_acls",
                "restrict_public_buckets",
            ):
                known, val, _ = _value(res, flag)
                if not known:
                    unknown(res, flag, "S3 Block Public Access flag not declared")
                elif val is not True:
                    emit(
                        "EI-S3-001",
                        "s3_public_access_block",
                        "HIGH",
                        "data_exposure",
                        res,
                        flag,
                        f"{res.terraform_address} has {flag}={val!r}",
                        {"attribute": flag, "expected": True},
                    )

        if rtype == "aws_s3_bucket_policy":
            for path, attr in res.attributes.items():
                if path != "policy":
                    continue
                text = attr.value if isinstance(attr.value, str) else json.dumps(attr.value)
                if attr.value_status == ValueStatus.UNKNOWN:
                    unknown(res, path, "Bucket policy document not resolvable")
                elif '"Principal": "*"' in text or '"Principal":"*"' in text or '"*":' in text:
                    emit(
                        "EI-S3-002",
                        "s3_public_principal",
                        "HIGH",
                        "data_exposure",
                        res,
                        path,
                        f"{res.terraform_address} bucket policy allows public principal",
                        {"principal": "*"},
                    )

        if rtype == "aws_cloudfront_distribution":
            known, val, _ = _value(res, "origin.0.origin_access_control_id")
            if not known:
                unknown(
                    res,
                    "origin.0.origin_access_control_id",
                    "OAC binding not declared; origin access unverified",
                )
            origin_domain = res.attr_value("origin.0.domain_name") or ""
            if isinstance(origin_domain, str) and "website" in origin_domain:
                emit(
                    "EI-CF-001",
                    "cloudfront_website_origin",
                    "MEDIUM",
                    "origin_access",
                    res,
                    "origin.0.domain_name",
                    f"{res.terraform_address} uses S3 website endpoint; OAC pattern does not apply",
                    {"origin_type": "s3_website_endpoint"},
                )

        if rtype == "aws_iam_role_policy" or rtype == "aws_iam_policy":
            for path, attr in res.attributes.items():
                if path != "policy" or attr.value_status == ValueStatus.UNKNOWN:
                    continue
                text = attr.value if isinstance(attr.value, str) else json.dumps(attr.value)
                if (
                    '"Resource": "*"' in text
                    or '"Resource":"*"' in text
                    or '"Action": "*"' in text
                    or '"Action":"*"' in text
                ):
                    emit(
                        "EI-IAM-001",
                        "iam_wildcard_permission",
                        "HIGH",
                        "least_privilege",
                        res,
                        path,
                        f"{res.terraform_address} grants wildcard IAM action or resource",
                        {"wildcard": True},
                    )

        if rtype == "aws_dynamodb_table":
            known, val, _ = _value(res, "point_in_time_recovery.0.enabled")
            if known and val is not True:
                emit(
                    "EI-DDB-001",
                    "dynamodb_pitr",
                    "MEDIUM",
                    "recovery",
                    res,
                    "point_in_time_recovery.0.enabled",
                    f"{res.terraform_address} does not enable point-in-time recovery",
                    {"attribute": "point_in_time_recovery.enabled", "expected": True},
                )

        if rtype == "aws_ecs_task_definition":
            exec_role = res.attr_value("execution_role_arn")
            task_role = res.attr_value("task_role_arn")
            if exec_role and task_role and exec_role == task_role:
                emit(
                    "EI-ECS-001",
                    "ecs_role_separation",
                    "HIGH",
                    "least_privilege",
                    res,
                    "task_role_arn",
                    f"{res.terraform_address} merges execution and task roles",
                    {"execution_role": exec_role, "task_role": task_role},
                )
            cdefs = res.attr_value("container_definitions")
            if isinstance(cdefs, str) and ":latest" in cdefs:
                emit(
                    "EI-ECS-002",
                    "ecs_immutable_image",
                    "MEDIUM",
                    "supply_chain",
                    res,
                    "container_definitions",
                    f"{res.terraform_address} uses a mutable :latest image reference",
                    {"image": "latest"},
                )

        if rtype == "aws_ecs_service":
            known, val, _ = _value(res, "network_configuration.0.assign_public_ip")
            if known and val is True:
                emit(
                    "EI-ECS-003",
                    "ecs_public_ip",
                    "HIGH",
                    "network_exposure",
                    res,
                    "network_configuration.0.assign_public_ip",
                    f"{res.terraform_address} assigns public IPs to Fargate tasks",
                    {"assign_public_ip": True},
                )

        if rtype == "aws_cloudwatch_log_group":
            known, val, _ = _value(res, "retention_in_days")
            if not known:
                unknown(res, "retention_in_days", "Log retention not explicitly configured")

        if rtype == "aws_lb_listener" and res.attr_value("protocol") == "HTTP":
            emit(
                "EI-ALB-001",
                "alb_http_listener",
                "MEDIUM",
                "transport_security",
                res,
                "protocol",
                f"{res.terraform_address} uses HTTP without TLS",
                {"protocol": "HTTP"},
            )

    return findings, evidence, coverage
