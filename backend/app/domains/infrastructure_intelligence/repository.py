"""Persistence and batch loading of Infrastructure Intelligence snapshots."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.infrastructure import (
    CoverageRecord,
    DBResource,
    EvidenceRecord,
    Finding,
    FindingOccurrence,
    Module,
    RepositorySnapshot,
    ResourceAttribute,
    ResourceRelationship,
    TerraformFile,
    ValidationReportRecord,
)
from app.shared.contracts.infrastructure import (
    AnalysisMetadata,
    AnalysisMode,
    ClaimEnvelope,
    Coverage,
    Evidence,
    InfrastructureSnapshot,
    Relationship,
    Resource,
    ValidationReport,
)
from app.shared.contracts.infrastructure import Finding as FindingContract


def persist_snapshot(
    db: Session,
    *,
    organization_id: str,
    analysis_id: str,
    content_hash: str,
    manifest: list[dict[str, object]],
    snapshot_root: str,
    commit_sha: str | None,
    metadata: AnalysisMetadata,
    claim_envelope: ClaimEnvelope,
    resources: list[Resource],
    relationships: list[Relationship],
    findings: list[FindingContract],
    evidence: list[Evidence],
    coverage: list[Coverage],
    validation_report: ValidationReport,
    modules: list[dict[str, object]],
) -> InfrastructureSnapshot:
    """Persist the normalized infrastructure snapshot for an analysis.

    Purpose: Writes repository_snapshots, terraform_files, modules, resources,
             resource_attributes, resource_relationships, evidence, findings,
             finding_occurrences, coverage_records and validation_reports rows for an
             analysis with tenant metadata and snapshot provenance.
    Use case: After parsing, the seeded analysis stores its resources (including the
              ingress rule), evidence and graph relationships for later retrieval and
              decision packages.
    Tables: coverage_records, evidence, finding_occurrences, findings, modules,
            repository_snapshots, resource_attributes, resource_relationships, resources,
            terraform_files, validation_reports
    """
    snap = RepositorySnapshot(
        organization_id=organization_id,
        project_id=metadata.project_id,
        commit_sha=commit_sha,
        content_hash=content_hash,
        manifest=manifest,
        snapshot_root=snapshot_root,
    )
    db.add(snap)
    db.flush()
    for item in manifest:
        db.add(
            TerraformFile(
                snapshot_id=snap.id,
                path=str(item["path"]),
                sha256=str(item["sha256"]),
                size_bytes=int(str(item["size"])),
                line_count=int(str(item["line_count"])),
                redactions=int(str(item.get("redactions", 0))),
            )
        )
    for mod in modules:
        db.add(
            Module(
                analysis_id=analysis_id,
                module_path=str(mod["module_path"]),
                source=mod.get("source"),
                version=mod.get("version"),
                resolution_status=str(mod.get("resolution_status", "UNRESOLVED")),
            )
        )
    row_by_address: dict[str, str] = {}
    for res in resources:
        row = DBResource(
            analysis_id=analysis_id,
            organization_id=organization_id,
            resource_id=res.resource_id,
            terraform_address=res.terraform_address,
            resource_type=res.resource_type,
            provider_source=res.provider_source,
            provider_alias=res.provider_alias,
            module_path=res.module_path,
            source_file=res.source_file,
            source_line_range=res.source_line_range,
            classification=res.classification,
        )
        db.add(row)
        db.flush()
        row_by_address[res.terraform_address] = row.id
        for attr in res.attributes.values():
            db.add(
                ResourceAttribute(
                    analysis_id=analysis_id,
                    resource_row_id=row.id,
                    attribute_path=attr.attribute_path,
                    value={"v": attr.value},
                    value_status=attr.value_status.value,
                    expression=attr.expression,
                    provenance=attr.provenance,
                    sensitivity=attr.sensitivity,
                )
            )
    db.add_all(
        [
            ResourceRelationship(
                analysis_id=analysis_id,
                edge_id=e.edge_id,
                source_id=e.source_id,
                target_id=e.target_id,
                relationship_type=e.relationship_type.value,
                direction=e.direction,
                derivation_method=e.derivation_method,
                status=e.status.value,
                evidence_refs=e.evidence_refs,
                confidence=e.confidence,
                limitations=e.limitations,
            )
            for e in relationships
        ]
    )
    db.add_all(
        [
            EvidenceRecord(
                analysis_id=analysis_id,
                organization_id=organization_id,
                evidence_id=ev.evidence_id,
                source_type=ev.source_type,
                source_locator=ev.source_locator,
                subject_resource=ev.subject_resource,
                captured_at=ev.captured_at,
                observed_at=ev.observed_at,
                digest=ev.digest,
                classification=ev.classification.value,
                redaction_state=ev.redaction_state,
                provenance=ev.provenance,
                content=ev.content,
            )
            for ev in evidence
        ]
    )
    seen_fingerprints: set[str] = set()
    for f in findings:
        if f.fingerprint in seen_fingerprints:
            continue
        seen_fingerprints.add(f.fingerprint)
        logical = db.execute(
            select(Finding).where(
                Finding.organization_id == organization_id, Finding.fingerprint == f.fingerprint
            )
        ).scalar_one_or_none()
        if logical is None:
            logical = Finding(
                organization_id=organization_id,
                fingerprint=f.fingerprint,
                rule_family=f.rule_id,
                title=f.description[:512],
            )
            db.add(logical)
            db.flush()
        db.add(
            FindingOccurrence(
                analysis_id=analysis_id,
                finding_id=logical.id,
                occurrence_id=f.occurrence_id,
                fingerprint=f.fingerprint,
                rule_id=f.rule_id,
                rule_version=f.rule_version,
                category=f.category,
                severity=f.severity,
                affected_resources=f.affected_resources,
                source_location=f.source_location,
                description=f.description,
                evidence_refs=f.evidence_refs,
                lifecycle_status="NEW",
            )
        )
    db.add_all(
        [
            CoverageRecord(
                analysis_id=analysis_id,
                scope=c.scope,
                capability=c.capability,
                status=c.status.value,
                reason=c.reason,
                attempted_at=c.attempted_at,
                limitation=c.source_or_permission_limitation,
            )
            for c in coverage
        ]
    )
    db.add(
        ValidationReportRecord(
            analysis_id=analysis_id, report=validation_report.model_dump(mode="json")
        )
    )
    db.flush()
    return InfrastructureSnapshot(
        metadata=metadata,
        claim_envelope=claim_envelope,
        resources=resources,
        relationships=relationships,
        findings=findings,
        evidence=evidence,
        coverage=coverage,
        validation_report=validation_report,
    )


def load_snapshot(db: Session, analysis_id: str) -> InfrastructureSnapshot | None:
    """Batch load with selectin-style eager query sets; avoids N+1.

    Purpose: Reads validation_reports, resources, resource_attributes,
             resource_relationships, evidence, finding_occurrences, coverage_records and
             analyses rows grouped by analysis to rebuild the InfrastructureSnapshot
             contract without N+1 queries, returning None if absent.
    Use case: POST /v1/graph/{id}/sync and copilot queries call load_snapshot to
              reconstruct the sealed analysis snapshot.
    Tables: analyses, coverage_records, evidence, finding_occurrences,
            resource_attributes, resource_relationships, resources, validation_reports
    """
    meta_row = db.execute(
        select(ValidationReportRecord).where(ValidationReportRecord.analysis_id == analysis_id)
    ).scalar_one_or_none()
    if meta_row is None:
        return None
    resource_rows = (
        db.execute(select(DBResource).where(DBResource.analysis_id == analysis_id)).scalars().all()
    )
    attr_rows = (
        db.execute(select(ResourceAttribute).where(ResourceAttribute.analysis_id == analysis_id))
        .scalars()
        .all()
    )
    from app.shared.contracts.infrastructure import ResourceAttribute as AttrContract
    from app.shared.contracts.infrastructure import ValueStatus

    attrs_by_row: dict[str, dict[str, AttrContract]] = {}
    for a in attr_rows:
        attrs_by_row.setdefault(a.resource_row_id, {})[a.attribute_path] = AttrContract(
            attribute_path=a.attribute_path,
            value=(a.value or {}).get("v"),
            value_status=ValueStatus(a.value_status),
            expression=a.expression,
            provenance=a.provenance,
            sensitivity=a.sensitivity,
        )
    resources = [
        Resource(
            resource_id=r.resource_id,
            terraform_address=r.terraform_address,
            resource_type=r.resource_type,
            provider_source=r.provider_source,
            provider_alias=r.provider_alias,
            module_path=r.module_path,
            source_file=r.source_file,
            source_line_range=r.source_line_range,
            account_id=r.account_id,
            region=r.region,
            physical_id=r.physical_id,
            classification=r.classification,
            attributes=attrs_by_row.get(r.id, {}),
        )
        for r in resource_rows
    ]
    from app.shared.contracts.infrastructure import Coverage as CovC
    from app.shared.contracts.infrastructure import (
        CoverageStatus,
        EdgeStatus,
        EvidenceClass,
        RelationshipType,
    )
    from app.shared.contracts.infrastructure import Evidence as EvC
    from app.shared.contracts.infrastructure import Finding as FindC
    from app.shared.contracts.infrastructure import Relationship as RelC
    from app.shared.contracts.infrastructure import ValidationReport as VR

    edges = [
        RelC(
            edge_id=e.edge_id,
            source_id=e.source_id,
            target_id=e.target_id,
            relationship_type=RelationshipType(e.relationship_type),
            direction=e.direction,
            derivation_method=e.derivation_method,
            status=EdgeStatus(e.status),
            evidence_refs=e.evidence_refs,
            confidence=e.confidence,
            limitations=e.limitations,
        )
        for e in db.execute(
            select(ResourceRelationship).where(ResourceRelationship.analysis_id == analysis_id)
        )
        .scalars()
        .all()
    ]
    evs = [
        EvC(
            evidence_id=e.evidence_id,
            source_type=e.source_type,
            source_locator=e.source_locator,
            subject_resource=e.subject_resource,
            captured_at=e.captured_at,
            observed_at=e.observed_at,
            digest=e.digest,
            classification=EvidenceClass(e.classification),
            redaction_state=e.redaction_state,
            provenance=e.provenance,
            content=e.content,
        )
        for e in db.execute(select(EvidenceRecord).where(EvidenceRecord.analysis_id == analysis_id))
        .scalars()
        .all()
    ]
    finds = [
        FindC(
            finding_id=f.finding_id,
            occurrence_id=f.occurrence_id,
            fingerprint=f.fingerprint,
            rule_id=f.rule_id,
            rule_version=f.rule_version,
            category=f.category,
            severity=f.severity,
            affected_resources=f.affected_resources,
            source_location=f.source_location,
            description=f.description,
            evidence_refs=f.evidence_refs,
            lifecycle_status=f.lifecycle_status,
        )
        for f in db.execute(
            select(FindingOccurrence).where(FindingOccurrence.analysis_id == analysis_id)
        )
        .scalars()
        .all()
    ]
    covs = [
        CovC(
            scope=c.scope,
            capability=c.capability,
            status=CoverageStatus(c.status),
            reason=c.reason,
            attempted_at=c.attempted_at,
            source_or_permission_limitation=c.limitation,
        )
        for c in db.execute(select(CoverageRecord).where(CoverageRecord.analysis_id == analysis_id))
        .scalars()
        .all()
    ]
    from app.db.models.workflow import Analysis

    arow = db.execute(select(Analysis).where(Analysis.id == analysis_id)).scalar_one()
    metadata = AnalysisMetadata(
        analysis_id=analysis_id,
        organization_id=arow.organization_id,
        project_id=arow.project_id,
        environment_id=arow.environment_id,
        repository_id=arow.repository_id,
        commit_sha=arow.commit_sha,
        root_module=arow.root_module,
        analysis_mode=AnalysisMode(arow.analysis_mode),
        tool_versions=arow.versions,
    )
    envelope = ClaimEnvelope(
        analysis_mode=metadata.analysis_mode,
        scope=arow.coverage,
        coverage={c.capability: c.status for c in covs},
        limitations=arow.limitations,
        versions=arow.versions,
    )
    return InfrastructureSnapshot(
        metadata=metadata,
        claim_envelope=envelope,
        resources=resources,
        relationships=edges,
        findings=finds,
        evidence=evs,
        coverage=covs,
        validation_report=VR(**meta_row.report),
    )
