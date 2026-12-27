"""Typed resource graph with provenance and confidence (§4.5, §20.2.3, ADR-040)."""

from __future__ import annotations

import re
from typing import Any

from app.shared.contracts.infrastructure import (
    EdgeStatus,
    Evidence,
    Relationship,
    RelationshipType,
    Resource,
)

_REF_EXTRACT = re.compile(r"\b((?:data\.)?aws_[a-z0-9_]+\.[A-Za-z0-9_-]+)\b")


def _ref_to_address(ref: str) -> str:
    """Normalize a Terraform reference into a resource address.

    Purpose: Keeps data.* references intact and truncates attribute chains such as
             aws_security_group.ecs_tasks.id to the two-part resource address.
    Use case: A rule reference aws_security_group.ecs_tasks.id resolves to
              aws_security_group.ecs_tasks when building graph edges.
    Tables: none (pure helper)
    """
    if ref.startswith("data."):
        return ref
    parts = ref.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else ref


def build_graph(
    resources: list[Resource], evidence_index: dict[str, Evidence]
) -> list[Relationship]:
    """Derive declared relationships between parsed resources.

    Purpose: Scans resource attribute references to declared and data AWS resources,
             emitting typed Relationship edges (references, attached-to, ingress-from,
             etc.) with derivation method, evidence refs, declared status and confidence
             while ignoring unresolved expressions.
    Use case: The security-group-rule referencing aws_security_group.ecs_tasks becomes a
              declared ingress-from edge that candidate generation and graph views rely
              on.
    Tables: none (pure helper)
    """
    by_address = {r.terraform_address: r for r in resources}
    edges: dict[tuple[str, str, str], Relationship] = {}

    def add(
        src: str,
        dst: str,
        rtype: RelationshipType,
        method: str,
        ev_refs: list[str],
        status: EdgeStatus = EdgeStatus.DECLARED,
        confidence: str = "HIGH",
        limitations: list[str] | None = None,
    ) -> None:
        if src == dst or (dst not in by_address and not dst.startswith(("0.0.0.0", "::"))):
            return
        key = (src, dst, rtype.value)
        if key not in edges:
            edges[key] = Relationship(
                edge_id=f"edge:{src}->{dst}:{rtype.value}",
                source_id=src,
                target_id=dst,
                relationship_type=rtype,
                derivation_method=method,
                status=status,
                evidence_refs=sorted(set(ev_refs)),
                confidence=confidence,
                limitations=limitations or [],
            )

    for res in resources:
        ev_for_res = [
            e.evidence_id
            for e in evidence_index.values()
            if e.subject_resource == res.terraform_address
        ]
        rtype = res.resource_type
        attrs = res.attributes

        # Explicit typed attachments / associations
        typed_specs: list[tuple[str, RelationshipType]] = []
        if rtype == "aws_db_instance":
            typed_specs = [
                ("db_subnet_group_name", RelationshipType.ATTACHED_TO),
                ("vpc_security_group_ids", RelationshipType.ATTACHED_TO),
                ("kms_key_id", RelationshipType.CRYPTO_ASSOCIATION),
            ]
        elif rtype == "aws_lb":
            typed_specs = [
                ("security_groups", RelationshipType.ATTACHED_TO),
                ("subnets", RelationshipType.ATTACHED_TO),
            ]
        elif rtype == "aws_lb_listener":
            typed_specs = [
                ("load_balancer_arn", RelationshipType.ATTACHED_TO),
                ("default_action.0.target_group_arn", RelationshipType.SERVES),
            ]
        elif rtype == "aws_ecs_service":
            typed_specs = [
                ("task_definition", RelationshipType.REFERENCES),
                ("load_balancer.0.target_group_arn", RelationshipType.SERVES),
                ("network_configuration.0.security_groups", RelationshipType.ATTACHED_TO),
                ("network_configuration.0.subnets", RelationshipType.ATTACHED_TO),
            ]
        elif rtype == "aws_ecs_task_definition":
            typed_specs = [
                ("execution_role_arn", RelationshipType.ASSUMES_ROLE),
                ("task_role_arn", RelationshipType.ASSUMES_ROLE),
            ]
        elif rtype == "aws_iam_role_policy":
            typed_specs = [("role", RelationshipType.GRANTS_IAM)]
        elif rtype == "aws_lambda_function":
            typed_specs = [("role", RelationshipType.ASSUMES_ROLE)]
        elif rtype == "aws_s3_bucket_policy":
            typed_specs = [("bucket", RelationshipType.ATTACHED_TO)]
        elif rtype == "aws_s3_bucket_public_access_block":
            typed_specs = [("bucket", RelationshipType.ATTACHED_TO)]
        elif rtype == "aws_cloudfront_distribution":
            typed_specs = [
                ("origin.0.origin_access_control_id", RelationshipType.ATTACHED_TO),
                ("origin.0.domain_name", RelationshipType.SERVES),
            ]

        matched_paths: set[str] = set()
        for path, edge_type in typed_specs:
            attr = attrs.get(path)
            if not attr:
                continue
            matched_paths.add(path)
            val: Any = attr.value
            candidates = val if isinstance(val, list) else [val]
            for cand in candidates:
                if not isinstance(cand, str):
                    continue
                for ref in _REF_EXTRACT.findall(cand):
                    addr = _ref_to_address(ref)
                    if addr in by_address:
                        add(
                            res.terraform_address,
                            addr,
                            edge_type,
                            f"attribute:{path}",
                            ev_for_res,
                            status=EdgeStatus.INFERRED
                            if attr.value_status.value == "INFERRED"
                            else EdgeStatus.DECLARED,
                            confidence="MEDIUM"
                            if attr.value_status.value == "INFERRED"
                            else "HIGH",
                            limitations=[
                                "Declared reference expression; runtime value unresolved in SOURCE_STATIC"
                            ]
                            if attr.value_status.value == "INFERRED"
                            else None,
                        )

        # Inline security group rules -> ALLOWS_TRAFFIC_TO to referenced source SG
        if rtype == "aws_security_group":
            for path, attr in attrs.items():
                if not (path.startswith("ingress.") or path.startswith("egress.")):
                    continue
                if path.endswith(".security_groups") and isinstance(attr.value, list):
                    for cand in attr.value:
                        if isinstance(cand, str):
                            for ref in _REF_EXTRACT.findall(cand):
                                add(
                                    res.terraform_address,
                                    _ref_to_address(ref),
                                    RelationshipType.ALLOWS_TRAFFIC_TO,
                                    f"inline_rule:{path}",
                                    ev_for_res,
                                )
                matched_paths.add(path)
        elif rtype == "aws_security_group_rule":
            for path, attr in attrs.items():
                if isinstance(attr.value, str):
                    for ref in _REF_EXTRACT.findall(attr.value):
                        addr = _ref_to_address(ref)
                        if addr in by_address:
                            add(
                                res.terraform_address,
                                addr,
                                RelationshipType.ALLOWS_TRAFFIC_TO,
                                f"rule_attribute:{path}",
                                ev_for_res,
                            )

        for path, attr in attrs.items():
            if path in matched_paths:
                continue
            if isinstance(attr.value, str):
                refs = _REF_EXTRACT.findall(attr.value)
            elif isinstance(attr.value, list):
                refs = [
                    r
                    for item in attr.value
                    if isinstance(item, str)
                    for r in _REF_EXTRACT.findall(item)
                ]
            else:
                refs = []
            for ref in refs:
                addr = _ref_to_address(ref)
                if addr in by_address:
                    add(
                        res.terraform_address,
                        addr,
                        RelationshipType.REFERENCES,
                        f"expression:{path}",
                        ev_for_res,
                        status=EdgeStatus.INFERRED,
                        confidence="MEDIUM",
                    )
            # Unresolved function expressions (e.g. jsonencode) can still declare
            # syntactic references; record them as INFERRED with explicit limitations.
            if attr.value_status.value == "UNKNOWN" and isinstance(attr.expression, str):
                for ref in _REF_EXTRACT.findall(attr.expression):
                    addr = _ref_to_address(ref)
                    if addr in by_address:
                        add(
                            res.terraform_address,
                            addr,
                            RelationshipType.REFERENCES,
                            f"unresolved_expression:{path}",
                            ev_for_res,
                            status=EdgeStatus.INFERRED,
                            confidence="MEDIUM",
                            limitations=[
                                f"Reference extracted from unresolved expression at {path}; "
                                "runtime value not resolved in SOURCE_STATIC"
                            ],
                        )
    return sorted(edges.values(), key=lambda e: e.edge_id)
