"""Deterministic Effective Policy Resolver (§6.7, §20.3.2, ADR-032/031)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.policy import (
    PolicyAssignment,
    PolicyExceptionRecord,
    PolicyRequirementRecord,
    PolicySnapshotRecord,
    PolicyVersion,
)
from app.db.models.tenancy import BusinessUnit, Project
from app.shared.contracts.policy import PolicyException, PolicyRequirement, PolicySnapshot
from app.shared.errors import ConflictError
from app.shared.versioning import sha256_canonical

AUTHORITY_RANK = {"PLATFORM": 0, "ORG": 1, "BUSINESS_UNIT": 2, "PROJECT": 3, "ENVIRONMENT": 4}


def _select_version(
    db: Session, assignment: PolicyAssignment, at: datetime
) -> PolicyVersion | None:
    """Choose the APPROVED policy version for an assignment at a point in time.

    Purpose: For PINNED assignments returns the pinned version only if APPROVED; for
             EFFECTIVE_DATE or CONTROLLED_UPGRADE returns the latest APPROVED version
             effective at the analysis time.
    Use case: An EFFECTIVE_DATE assignment picks ORG-BASELINE v1.0 for an analysis before
              v2.0's effective_from date and v2.0 afterwards.
    Tables: policy_assignments, policy_versions
    """
    if assignment.version_strategy == "PINNED" and assignment.pinned_version_id:
        return db.execute(
            select(PolicyVersion).where(
                PolicyVersion.id == assignment.pinned_version_id, PolicyVersion.status == "APPROVED"
            )
        ).scalar_one_or_none()
    versions = (
        db.execute(
            select(PolicyVersion).where(
                PolicyVersion.policy_id == assignment.policy_id,
                PolicyVersion.status == "APPROVED",
                (PolicyVersion.effective_from.is_(None)) | (PolicyVersion.effective_from <= at),
            )
        )
        .scalars()
        .all()
    )
    if assignment.version_strategy in ("EFFECTIVE_DATE", "CONTROLLED_UPGRADE"):
        return max(
            versions,
            key=lambda v: (v.effective_from or datetime.min.replace(tzinfo=UTC), v.created_at),
            default=None,
        )
    return None


def resolve_effective_policy(
    db: Session,
    *,
    organization_id: str,
    project_id: str,
    environment_id: str | None,
    analysis_id: str,
    analysis_time: datetime | None = None,
    business_unit_id: str | None = None,
) -> PolicySnapshot:
    """Resolve the deterministic effective policy snapshot for an analysis.

    Purpose: Collects active assignments at PLATFORM/ORG/BUSINESS_UNIT/PROJECT/ENVIRONMENT
             scopes, selects approved versions, deduplicates equivalent requirements,
             resolves conflicts by authority rank (preventing lower scopes weakening BLOCK
             requirements), attaches active exceptions and inserts the immutable
             policy_snapshots row with a content-derived snapshot_id.
    Use case: During assessment the seeded org ORG-BASELINE requirement ORG-NET-01 is
              resolved into snapshot:... and persisted for policy_evaluations to cite.
    Tables: business_units, policy_assignments, policy_exceptions, policy_requirements,
            policy_snapshots, policy_versions, projects
    """
    at = analysis_time or datetime.now(UTC)
    if business_unit_id is None:
        project = db.execute(
            select(Project).where(
                Project.organization_id == organization_id, Project.key == project_id
            )
        ).scalar_one_or_none()
        if project is not None and project.business_unit_id:
            bu = db.execute(
                select(BusinessUnit).where(BusinessUnit.id == project.business_unit_id)
            ).scalar_one_or_none()
            business_unit_id = bu.key if bu else None
    assignments = (
        db.execute(
            select(PolicyAssignment).where(
                PolicyAssignment.organization_id == organization_id,
                PolicyAssignment.active.is_(True),
            )
        )
        .scalars()
        .all()
    )

    scoped = [
        a
        for a in assignments
        if (
            a.scope_type in ("PLATFORM", "ORG")
            or (a.scope_type == "PROJECT" and a.scope_id == project_id)
            or (
                a.scope_type == "BUSINESS_UNIT"
                and business_unit_id is not None
                and a.scope_id == business_unit_id
            )
            or (a.scope_type == "ENVIRONMENT" and environment_id and a.scope_id == environment_id)
        )
    ]
    scoped.sort(key=lambda a: AUTHORITY_RANK.get(a.scope_type, 99))

    collected: list[tuple[int, str, PolicyRequirement, str]] = []
    resolved_versions: dict[str, str] = {}
    decisions: list[str] = []
    conflicts: list[dict[str, object]] = []

    for assignment in scoped:
        version = _select_version(db, assignment, at)
        if version is None:
            decisions.append(
                f"No approved version for policy {assignment.policy_id} ({assignment.version_strategy})"
            )
            continue
        resolved_versions[version.policy_id] = version.version
        decisions.append(
            f"Selected policy {assignment.policy_id} version {version.version} "
            f"via {assignment.version_strategy} at {assignment.scope_type} scope"
        )
        rows = (
            db.execute(
                select(PolicyRequirementRecord).where(
                    PolicyRequirementRecord.policy_version_id == version.id,
                    PolicyRequirementRecord.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        for row in rows:
            collected.append(
                (
                    AUTHORITY_RANK.get(assignment.scope_type, 99),
                    assignment.scope_type,
                    PolicyRequirement(**row.payload),
                    version.version,
                )
            )

    by_req: dict[str, list[tuple[int, str, PolicyRequirement, str]]] = {}
    for item in collected:
        by_req.setdefault(item[2].requirement_id, []).append(item)

    effective: list[PolicyRequirement] = []
    requirement_scopes: dict[str, str] = {}
    for req_id, group in sorted(by_req.items()):
        unique_conditions = {
            sha256_canonical(g[2].condition.model_dump(mode="json")) for g in group
        }
        unique_enforcement = {g[2].enforcement.value for g in group}
        if len(unique_conditions) == 1 and len(unique_enforcement) == 1:
            effective.append(group[0][2])
            requirement_scopes[req_id] = "/".join(sorted({g[1] for g in group}))
            if len(group) > 1:
                decisions.append(
                    f"Deduplicated equivalent requirement {req_id} preserving all sources"
                )
            continue
        group.sort(key=lambda g: g[0])
        high_auth, high_scope, high_req, high_ver = group[0]
        mandatory_same_level = [
            g for g in group if g[0] == high_auth and g[2].enforcement.value == "BLOCK"
        ]
        if len(mandatory_same_level) > 1:
            conflicts.append(
                {
                    "type": "same_scope_mandatory_conflict",
                    "requirement_id": req_id,
                    "authority": high_scope,
                    "versions": [g[3] for g in mandatory_same_level],
                }
            )
            continue
        if high_auth <= 1 and high_req.enforcement.value == "BLOCK":
            conflicts.append(
                {
                    "type": "weakening_attempt_blocked",
                    "requirement_id": req_id,
                    "kept_authority": high_scope,
                    "kept_version": high_ver,
                }
            )
            effective.append(high_req)
            requirement_scopes[req_id] = high_scope
            continue
        conflicts.append(
            {"type": "cross_scope_conflict", "requirement_id": req_id, "kept_authority": high_scope}
        )
        effective.append(high_req)
        requirement_scopes[req_id] = high_scope

    if any(c["type"] == "same_scope_mandatory_conflict" for c in conflicts):
        raise ConflictError(f"Unresolved mandatory policy conflict: {conflicts}")

    exception_rows = (
        db.execute(
            select(PolicyExceptionRecord).where(
                PolicyExceptionRecord.organization_id == organization_id,
                PolicyExceptionRecord.status == "ACTIVE",
                PolicyExceptionRecord.valid_from <= at,
                PolicyExceptionRecord.expires_at > at,
            )
        )
        .scalars()
        .all()
    )
    exceptions = [
        PolicyException(
            exception_id=e.exception_id,
            requirement_id=e.requirement_id,
            organization_id=e.organization_id,
            scope=e.scope,
            reason=e.reason,
            compensating_controls=e.compensating_controls,
            approver=e.approver,
            approved_at=e.created_at,
            valid_from=e.valid_from,
            expires_at=e.expires_at,
            status=e.status,
        )
        for e in exception_rows
    ]

    snapshot = PolicySnapshot(
        policy_snapshot_id=f"snapshot:{sha256_canonical([analysis_id, resolved_versions, [r.model_dump(mode='json') for r in effective]])[:20]}",
        analysis_id=analysis_id,
        organization_id=organization_id,
        policy_versions=resolved_versions,
        requirement_scopes=requirement_scopes,
        requirements=effective,
        resolved_exceptions=exceptions,
        conflicts=conflicts,
        resolution_decisions=decisions,
    )
    existing = db.execute(
        select(PolicySnapshotRecord).where(
            PolicySnapshotRecord.analysis_id == analysis_id,
            PolicySnapshotRecord.organization_id == organization_id,
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            PolicySnapshotRecord(
                organization_id=organization_id,
                analysis_id=analysis_id,
                snapshot_id=snapshot.policy_snapshot_id,
                payload=snapshot.model_dump(mode="json"),
            )
        )
        db.flush()
    return snapshot
