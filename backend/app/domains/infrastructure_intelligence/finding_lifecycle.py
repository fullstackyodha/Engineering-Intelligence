"""Stable finding identity, occurrences, status transitions and reconciliation (§20.3.3, ADR-050)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.infrastructure import Finding, FindingOccurrence, FindingStatusHistory
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.errors import ConflictError, NotFoundError
from app.shared.security.audit import record_audit

VALID_STATUSES = frozenset(
    {
        "NEW",
        "OPEN",
        "IN_PROGRESS",
        "ACCEPTED_RISK",
        "EXCEPTION",
        "RESOLVED",
        "REOPENED",
        "SUPERSEDED",
    }
)
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "NEW": frozenset({"OPEN", "ACCEPTED_RISK", "EXCEPTION", "SUPERSEDED"}),
    "OPEN": frozenset({"IN_PROGRESS", "ACCEPTED_RISK", "EXCEPTION", "RESOLVED", "SUPERSEDED"}),
    "IN_PROGRESS": frozenset({"OPEN", "RESOLVED", "ACCEPTED_RISK", "EXCEPTION", "SUPERSEDED"}),
    "ACCEPTED_RISK": frozenset({"OPEN", "REOPENED", "RESOLVED", "SUPERSEDED"}),
    "EXCEPTION": frozenset({"OPEN", "REOPENED", "RESOLVED", "SUPERSEDED"}),
    "RESOLVED": frozenset({"REOPENED", "SUPERSEDED"}),
    "REOPENED": frozenset({"OPEN", "IN_PROGRESS", "RESOLVED", "ACCEPTED_RISK", "EXCEPTION"}),
    "SUPERSEDED": frozenset({"REOPENED"}),
}


def reconcile_findings(
    db: Session, *, organization_id: str, snapshot: InfrastructureSnapshot
) -> int:
    """Upsert long-lived Finding rows and per-analysis occurrences from scanner findings.

    Purpose: Finds or creates a Finding keyed by organization and fingerprint (status
             NEW), then inserts or updates the per-analysis FindingOccurrence carrying
             rule/category/severity/resources/evidence and returns the number of new
             Finding rows.
    Use case: Re-running an assessment reuses the same finding row for the world-open
              ingress fingerprint and adds a new occurrence linked to the new analysis.
    Tables: finding_occurrences, findings
    """
    created = 0
    for finding in snapshot.findings:
        row = db.execute(
            select(Finding).where(
                Finding.organization_id == organization_id,
                Finding.fingerprint == finding.fingerprint,
            )
        ).scalar_one_or_none()
        if row is None:
            row = Finding(
                organization_id=organization_id,
                fingerprint=finding.fingerprint,
                rule_family=finding.rule_id,
                title=finding.description[:512],
                status="NEW",
            )
            db.add(row)
            db.flush()
            created += 1
        occurrence = db.execute(
            select(FindingOccurrence).where(
                FindingOccurrence.analysis_id == snapshot.metadata.analysis_id,
                FindingOccurrence.fingerprint == finding.fingerprint,
            )
        ).scalar_one_or_none()
        if occurrence is None:
            db.add(
                FindingOccurrence(
                    analysis_id=snapshot.metadata.analysis_id,
                    finding_id=row.id,
                    occurrence_id=finding.occurrence_id,
                    fingerprint=finding.fingerprint,
                    rule_id=finding.rule_id,
                    rule_version=finding.rule_version,
                    category=finding.category,
                    severity=finding.severity,
                    affected_resources=finding.affected_resources,
                    source_location=finding.source_location,
                    description=finding.description,
                    evidence_refs=finding.evidence_refs,
                    lifecycle_status="NEW",
                )
            )
        else:
            occurrence.lifecycle_status = row.status
    db.flush()
    return created


def transition_finding(
    db: Session,
    *,
    finding_id: str,
    organization_id: str,
    to_status: str,
    actor: str,
    reason: str,
    analysis_id: str | None = None,
    recommendation_id: str | None = None,
    exception_id: str | None = None,
) -> Finding:
    """Apply an allowed finding status transition with history and audit.

    Purpose: Validates the target status and allowed state machine
             (NEW/OPEN/IN_PROGRESS/ACCEPTED_RISK/EXCEPTION/RESOLVED/REOPENED/SUPERSEDED),
             updates Finding.status, inserts FindingStatusHistory with actor, reason and
             optional analysis/recommendation/exception links, records an audit log and
             commits.
    Use case: An analyst moves a finding from OPEN to RESOLVED through POST
              /v1/findings/{id}/transition while preserving the full status history.
    Tables: audit_logs, finding_status_history, findings
    """
    if to_status not in VALID_STATUSES:
        raise ConflictError(f"Unknown finding status {to_status}")
    row = db.execute(
        select(Finding).where(Finding.id == finding_id, Finding.organization_id == organization_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Finding not found")
    if to_status not in ALLOWED_TRANSITIONS.get(row.status, frozenset()):
        raise ConflictError(f"Transition {row.status} -> {to_status} is not allowed")
    from_status = row.status
    row.status = to_status
    db.add(
        FindingStatusHistory(
            finding_id=row.id,
            analysis_id=analysis_id,
            actor=actor,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            recommendation_id=recommendation_id,
            exception_id=exception_id,
        )
    )
    record_audit(
        db,
        action="finding_status_transition",
        resource_type="finding",
        resource_id=row.id,
        reason=reason,
        details={"from": from_status, "to": to_status, "analysis_id": analysis_id},
        actor=actor,
        organization_id=organization_id,
    )
    db.commit()
    return row
