"""Evidence-grounded remediation candidate generation (§8.1, §8.2, §20.4.4).

Candidates are derived from failing policy evaluations, declared Terraform facts and
typed graph edges; no resource IDs, CIDRs or dependencies are invented.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
from typing import Any

from app.domains.recommendation_engine.impact_analysis import attach_impact
from app.domains.recommendation_engine.remediation_patterns import PATTERNS
from app.shared.contracts.infrastructure import (
    InfrastructureSnapshot,
    RelationshipType,
    Resource,
    ValueStatus,
)
from app.shared.contracts.policy import Outcome, PolicyEvaluation, PolicySnapshot
from app.shared.contracts.recommendation import RecommendationCandidate, RecommendationStatus
from app.shared.versioning import sha256_canonical

UNRESTRICTED_CIDRS = frozenset({"0.0.0.0/0", "::/0"})


@dataclass(frozen=True)
class ProposedChange:
    option_id: str
    pattern_id: str
    subject: str
    source_file: str
    resource_type: str
    resource_name: str
    replacements: dict[str, str | None]
    expected_attributes: dict[str, Any]
    preconditions: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    unknowns: tuple[str, ...] = ()
    conditional: bool = False


@dataclass
class CandidateSet:
    candidates: list[RecommendationCandidate] = field(default_factory=list)
    changes: dict[str, ProposedChange] = field(default_factory=dict)


def _private_cidrs(snapshot: InfrastructureSnapshot) -> list[str]:
    """Collect declared private CIDR ranges from VPCs and subnets.

    Purpose: Extracts non-global, non-0.0.0.0/0 cidr_block values from aws_vpc and
             aws_subnet resources to bound alternative remediation candidates.
    Use case: A private-CIDR alternative for a database ingress rule uses the VPC's
              declared 10.0.0.0/16 range.
    Tables: none (pure helper)
    """
    found: list[str] = []
    for res in snapshot.resources:
        if res.resource_type not in ("aws_subnet", "aws_vpc"):
            continue
        cidr = res.attr_value("cidr_block")
        if not isinstance(cidr, str):
            continue
        try:
            network = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            continue
        if network.is_global or cidr in UNRESTRICTED_CIDRS:
            continue
        found.append(cidr)
    # Prefer the most specific declared private CIDRs (application subnets over VPC)
    found.sort(key=lambda c: (-ipaddress.ip_network(c, strict=False).prefixlen, c))
    return found


def _application_security_groups(snapshot: InfrastructureSnapshot) -> list[str]:
    """Application SGs proven by a typed edge from an application workload.

        Prefer ECS task/service SGs over entry-tier load balancer SGs.

    Purpose: Traverses snapshot relationships to identify security groups attached to
             application workloads (preferring ECS task/service groups over load balancer
             groups) for app-to-database restriction patterns.
    Use case: The preferred fix for rds.tf:46 references aws_security_group.ecs_tasks.id
              because an ECS service edge proves it is the application tier.
    Tables: none (pure helper)
    """
    by_address = {r.terraform_address: r for r in snapshot.resources}
    sgs: set[str] = set()
    for edge in snapshot.relationships:
        src = by_address.get(edge.source_id)
        if src is None:
            continue
        if (
            edge.relationship_type == RelationshipType.ATTACHED_TO
            and src.resource_type
            in ("aws_ecs_service", "aws_lb", "aws_launch_template", "aws_lambda_function")
            and edge.target_id.startswith("aws_security_group.")
        ):
            sgs.add(edge.target_id)
    return sorted(
        sgs,
        key=lambda sg: (
            0
            if any(
                e.source_id.startswith("aws_ecs_service.")
                and e.target_id == sg
                and e.relationship_type == RelationshipType.ATTACHED_TO
                for e in snapshot.relationships
            )
            else 1,
            sg,
        ),
    )


def _app_to_database_grounded(snapshot: InfrastructureSnapshot, db_address: str | None) -> bool:
    """Require an explicit graph reference from an application workload to the database.

    Purpose: Returns true only when a relationship edge proves an application workload or
             its security group connects to the target database, preventing ungrounded
             assumptions.
    Use case: App-SG restriction is offered for the demo database only because the ECS
              tasks group is referenced as its ingress source.
    Tables: none (pure helper)
    """
    for edge in snapshot.relationships:
        if (
            edge.relationship_type == RelationshipType.REFERENCES
            and edge.target_id == db_address
            and edge.source_id.startswith(
                ("aws_ecs_task_definition.", "aws_lambda_function.", "aws_instance.")
            )
        ):
            return True
        if (
            edge.relationship_type == RelationshipType.ALLOWS_TRAFFIC_TO
            and edge.target_id == db_address
        ):
            return True
    return False


def _finding_ids(snapshot: InfrastructureSnapshot, subject: str) -> list[str]:
    """Return finding ids affecting a resource address.

    Purpose: Filters snapshot findings whose affected_resources include the subject
             address.
    Use case: Candidates generated for the ingress rule link back to the scanner finding
              on rds.tf.
    Tables: none (pure helper)
    """
    return sorted(f.finding_id for f in snapshot.findings if subject in f.affected_resources)


def _resource(snapshot: InfrastructureSnapshot, address: str) -> Resource | None:
    """Find a snapshot resource by Terraform address.

    Purpose: Linear lookup helper over snapshot.resources used when evaluating candidate
             feasibility.
    Use case: Candidate generation resolves the aws_security_group_rule subject by
              address.
    Tables: none (pure helper)
    """
    return next((r for r in snapshot.resources if r.terraform_address == address), None)


def _cidr_attribute(res: Resource) -> tuple[str | None, list[str], bool]:
    """Locate the ingress CIDR attribute on a security group rule.

    Purpose: Finds the cidr_blocks attribute path and its string values, reporting whether
             it is unresolved or contains non-string expressions.
    Use case: A rule whose cidr_blocks is a variable expression is marked unresolved so no
              unsafe replacement is generated.
    Tables: none (pure helper)
    """
    for path, attr in res.attributes.items():
        if path.endswith(".cidr_blocks") or path == "cidr_blocks":
            if attr.value_status in (ValueStatus.UNKNOWN, ValueStatus.SENSITIVE):
                return path, [], True
            vals = attr.value if isinstance(attr.value, list) else [attr.value]
            return path, [v for v in vals if isinstance(v, str)], False
    return None, [], False


def _target_db_from_rule(snapshot: InfrastructureSnapshot, res: Resource) -> str | None:
    """Resolve the target of a security-group-rule reference.

    Purpose: Follows the rule's security_group_id reference through graph edges to find
             the referenced target resource address.
    Use case: Restricting a stand-alone ingress rule targets the database security group
              it belongs to.
    Tables: none (pure helper)
    """
    sg_ref = res.attr_value("security_group_id")
    if not isinstance(sg_ref, str):
        return None
    for edge in snapshot.relationships:
        if (
            edge.source_id.startswith("aws_db_instance.")
            and edge.target_id in sg_ref
            and edge.relationship_type == RelationshipType.ATTACHED_TO
        ):
            return edge.source_id
    return None


def _make_candidate(
    *,
    change: ProposedChange,
    subject: str,
    summary: str,
    finding_ids: list[str],
) -> RecommendationCandidate:
    """Build a RecommendationCandidate from a proposed change.

    Purpose: Looks up the remediation pattern metadata and constructs the candidate with
             option id, summary, target resources, finding ids, preconditions, pattern id
             and verification expectations.
    Use case: The app-SG candidate is emitted with pattern sg-restrict-to-app-sg and its
              preconditions.
    Tables: none (pure helper)
    """
    pattern = PATTERNS[change.pattern_id]
    candidate = RecommendationCandidate(
        option_id=change.option_id,
        summary=summary,
        target_resources=[subject],
        related_finding_ids=finding_ids,
        preconditions=list(change.preconditions),
        pattern_id=change.pattern_id,
        pattern_version=pattern.version,
        assumptions=list(change.assumptions),
        unknowns=list(change.unknowns),
        validation_status=RecommendationStatus.SUGGESTED,
    )
    attach_impact(candidate, pattern_id=change.pattern_id, conditional=change.conditional)
    return candidate


def _add(cset: CandidateSet, change: ProposedChange, summary: str, finding_ids: list[str]) -> None:
    """Register a proposed change and its candidate in the set.

    Purpose: Stores the ProposedChange keyed by option id and appends the corresponding
             RecommendationCandidate to the CandidateSet.
    Use case: Generating multiple remediation patterns for one failing resource keeps each
              change addressable by option id.
    Tables: none (pure helper)
    """
    cset.changes[change.option_id] = change
    cset.candidates.append(
        _make_candidate(
            change=change, subject=change.subject, summary=summary, finding_ids=finding_ids
        )
    )


def _option_id(pattern_id: str, subject: str, replacements: dict[str, Any]) -> str:
    """Derive a deterministic option identifier from pattern, subject and replacements.

    Purpose: Hashes the pattern id, subject address and replacement map to produce stable
             opt: identifiers across reruns.
    Use case: Re-running the assessment for the same rds.tf:46 failure yields the same
              option_id so approvals and anchors stay comparable.
    Tables: none (pure helper)
    """
    return "opt:" + sha256_canonical([pattern_id, subject, replacements])[:12]


def generate_candidates(
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    *,
    root: Any,
) -> CandidateSet:
    """Generate deterministic candidates for FAIL results on applicable resources.

    Purpose: Iterates FAIL evaluations with subjects, selects applicable patterns by
             requirement category (unrestricted ingress, wildcard IAM, ECS role
             separation, log retention, etc.) and emits ProposedChange entries with
             expected attribute replacements and preconditions.
    Use case: For the failing ORG-NET-01 world-open ingress rule on rds.tf:46 it proposes
              app-SG restriction, private-CIDR restriction and other grounded
              alternatives.
    Tables: none (pure helper)
    """
    _ = root  # root binding enforced at patch generation time
    cset = CandidateSet()
    enforcement_by_req = {
        r.requirement_id: r.enforcement.value for r in policy_snapshot.requirements
    }
    failures = [e for e in evaluations if e.outcome == Outcome.FAIL and e.subject_id]

    seen: set[tuple[str, str]] = set()
    for ev in failures:
        if enforcement_by_req.get(ev.requirement_id) != "BLOCK":
            continue
        subject_id = ev.subject_id
        if subject_id is None:
            continue
        res = _resource(snapshot, subject_id)
        if res is None or not res.source_file:
            continue
        key = (ev.requirement_id, subject_id)
        if key in seen:
            continue
        seen.add(key)
        findings = _finding_ids(snapshot, res.terraform_address)

        if res.resource_type == "aws_security_group_rule" and ev.requirement_id.startswith(
            ("ORG-NET", "ORG-DB-INGRESS")
        ):
            cidr_path, cidrs, unknown = _cidr_attribute(res)
            if unknown or not any(c in UNRESTRICTED_CIDRS for c in cidrs):
                continue
            db_address = _target_db_from_rule(snapshot, res)
            app_sgs = _application_security_groups(snapshot)
            if app_sgs and db_address and _app_to_database_grounded(snapshot, db_address):
                app_sg = app_sgs[0]
                replacements = {
                    cidr_path or "cidr_blocks": None,
                    "source_security_group_id": f"{app_sg}.id",
                }
                expected = {
                    cidr_path or "cidr_blocks": None,
                    "source_security_group_id": f"{app_sg}.id",
                }
                change = ProposedChange(
                    option_id=_option_id(
                        "sg-restrict-to-app-sg", res.terraform_address, replacements
                    ),
                    pattern_id="sg-restrict-to-app-sg",
                    subject=res.terraform_address,
                    source_file=res.source_file,
                    resource_type=res.resource_type,
                    resource_name=res.terraform_address.rsplit(".", 1)[-1],
                    replacements=replacements,
                    expected_attributes=expected,
                    preconditions=(
                        f"Application security group {app_sg} is attached to an application workload",
                        f"Graph evidence connects the application to {db_address}",
                    ),
                    assumptions=(
                        "Application traffic to the database uses the application security group",
                    ),
                    unknowns=(
                        "Runtime connectivity and effective AWS network ACLs remain unverified in SOURCE_STATIC",
                        "Security group sharing across other workloads is not proven absent",
                    ),
                )
                _add(
                    cset,
                    change,
                    f"Restrict {res.terraform_address} ingress to application security group {app_sg}",
                    findings,
                )

            private_cidrs = _private_cidrs(snapshot)
            if private_cidrs:
                chosen = private_cidrs[0]
                replacements = {cidr_path or "cidr_blocks": f'["{chosen}"]'}
                change = ProposedChange(
                    option_id=_option_id(
                        "sg-restrict-to-private-cidr", res.terraform_address, replacements
                    ),
                    pattern_id="sg-restrict-to-private-cidr",
                    subject=res.terraform_address,
                    source_file=res.source_file,
                    resource_type=res.resource_type,
                    resource_name=res.terraform_address.rsplit(".", 1)[-1],
                    replacements=replacements,
                    expected_attributes={cidr_path or "cidr_blocks": [chosen]},
                    preconditions=(
                        f"Network design explicitly supports database access from declared private CIDR {chosen}",
                        "Application source addresses are contained within this private CIDR",
                    ),
                    assumptions=(
                        "Declared private subnet CIDRs represent the application source range",
                    ),
                    unknowns=(
                        "Whether direct CIDR-based database access is intentional remains a reviewer decision",
                    ),
                    conditional=True,
                )
                _add(
                    cset,
                    change,
                    f"Conditionally restrict {res.terraform_address} ingress to private CIDR {chosen}",
                    findings,
                )

        elif res.resource_type == "aws_db_instance" and ev.requirement_id in ("ORG-DB-02",):
            replacements = {"publicly_accessible": "false"}
            change = ProposedChange(
                option_id=_option_id(
                    "rds-disable-public-accessibility", res.terraform_address, replacements
                ),
                pattern_id="rds-disable-public-accessibility",
                subject=res.terraform_address,
                source_file=res.source_file,
                resource_type=res.resource_type,
                resource_name=res.terraform_address.rsplit(".", 1)[-1],
                replacements=replacements,
                expected_attributes={"publicly_accessible": False},
                preconditions=("No workload depends on direct public database access",),
            )
            _add(
                cset, change, f"Set publicly_accessible=false on {res.terraform_address}", findings
            )

        elif res.resource_type == "aws_db_instance" and ev.requirement_id in (
            "ORG-DB-03",
            "ORG-DB-ENC-01",
        ):
            replacements = {"storage_encrypted": "true"}
            change = ProposedChange(
                option_id=_option_id(
                    "rds-enable-storage-encryption", res.terraform_address, replacements
                ),
                pattern_id="rds-enable-storage-encryption",
                subject=res.terraform_address,
                source_file=res.source_file,
                resource_type=res.resource_type,
                resource_name=res.terraform_address.rsplit(".", 1)[-1],
                replacements=replacements,
                expected_attributes={"storage_encrypted": True},
                preconditions=(
                    "Approved KMS key configured if required",
                    "Plan inspected for RDS replacement",
                ),
                assumptions=(
                    "Storage encryption can be enabled without unacceptable data-loss risk",
                ),
            )
            _add(
                cset, change, f"Enable storage_encrypted=true on {res.terraform_address}", findings
            )

        elif res.resource_type == "aws_cloudwatch_log_group":
            replacements = {"retention_in_days": "30"}
            change = ProposedChange(
                option_id=_option_id(
                    "cw-log-retention-explicit", res.terraform_address, replacements
                ),
                pattern_id="cw-log-retention-explicit",
                subject=res.terraform_address,
                source_file=res.source_file,
                resource_type=res.resource_type,
                resource_name=res.terraform_address.rsplit(".", 1)[-1],
                replacements=replacements,
                expected_attributes={"retention_in_days": 30},
                preconditions=("30-day retention is acceptable for this workload",),
            )
            _add(
                cset,
                change,
                f"Declare explicit retention_in_days on {res.terraform_address}",
                findings,
            )

    return cset
