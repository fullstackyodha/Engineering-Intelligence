"""Stage orchestration for Infrastructure Intelligence (§4.3, §20.2)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models.workflow import Analysis
from app.domains.infrastructure_intelligence.coverage import build_claim_envelope
from app.domains.infrastructure_intelligence.graph import build_graph
from app.domains.infrastructure_intelligence.parser import parse_repository
from app.domains.infrastructure_intelligence.repository import persist_snapshot
from app.domains.infrastructure_intelligence.scanners import scan_resources
from app.shared.contracts.infrastructure import (
    AnalysisMetadata,
    AnalysisMode,
    Coverage,
    CoverageStatus,
    Evidence,
    EvidenceClass,
)
from app.shared.security.intake import build_snapshot_manifest
from app.shared.versioning import sha256_canonical

PARSER_VERSION = "1.0.0"


def analyze_repository(db: Session, analysis: Analysis) -> object:
    """Parse, scan, graph and persist the infrastructure snapshot for an analysis.

    Purpose: Builds the snapshot manifest and content hash, parses the repository, creates
             base evidence per resource, builds declared graph relationships, runs static
             scanners, aggregates coverage (including an explicit NOT_ASSESSED live_aws
             gap), builds the claim envelope and persists the snapshot.
    Use case: The infrastructure_scan stage calls this on the seeded workspace to store
              resources, findings (EI-NET-001), relationships and claim envelope for
              analysis.
    Tables: analyses, coverage_records, evidence, finding_occurrences, findings, modules,
            repository_snapshots, resource_attributes, resource_relationships, resources,
            terraform_files, validation_reports
    """
    scope = analysis.claim_envelope.get("scope", {})
    root = (
        Path(str(scope["snapshot_root"]))
        if "snapshot_root" in scope
        else Path(analysis.root_module or ".")
    )
    manifest = build_snapshot_manifest(root)
    content_hash = sha256_canonical([m["sha256"] for m in manifest])
    parsed = parse_repository(root, manifest)

    # Base evidence per resource (traceable source locator and digest)
    evidence: list[Evidence] = []
    for res in parsed.resources:
        locator = f"{res.source_file or 'unknown'}:{res.source_line_range[0] if res.source_line_range else 1}"
        digest = sha256_canonical(
            {
                "address": res.terraform_address,
                "attrs": {k: v.value for k, v in res.attributes.items()},
            }
        )
        evidence.append(
            Evidence(
                evidence_id=f"ev:{res.terraform_address}",
                source_type="terraform_block",
                source_locator=locator,
                subject_resource=res.terraform_address,
                digest=digest,
                classification=EvidenceClass.TERRAFORM_DECLARED,
            )
        )
    evidence_index = {e.evidence_id: e for e in evidence}
    relationships = build_graph(parsed.resources, evidence_index)
    findings, finding_evidence, finding_coverage = scan_resources(parsed.resources)
    evidence.extend(finding_evidence)

    coverage = list(parsed.coverage) + list(finding_coverage)
    coverage.append(
        Coverage(
            scope="live_aws",
            capability="cloud_observation",
            status=CoverageStatus.NOT_ASSESSED,
            reason="No live AWS evidence in SOURCE_STATIC mode",
        )
    )
    vr = parsed.validation_report
    if vr.parse_errors or vr.unresolved_dependencies or finding_coverage:
        vr.partial_result_reasons.append(
            "Static analysis contains parse errors, unresolved references or unknown attributes"
        )
    metadata = AnalysisMetadata(
        analysis_id=analysis.id,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        repository_id=analysis.repository_id,
        commit_sha=analysis.commit_sha,
        root_module=analysis.root_module,
        analysis_mode=AnalysisMode(analysis.analysis_mode),
        tool_versions={"parser": PARSER_VERSION, "ruleset": "1.0.0", "normalizer": PARSER_VERSION},
    )
    envelope = build_claim_envelope(metadata, coverage, vr)
    return persist_snapshot(
        db,
        organization_id=analysis.organization_id,
        analysis_id=analysis.id,
        content_hash=content_hash,
        manifest=manifest,
        snapshot_root=str(root),
        commit_sha=analysis.commit_sha,
        metadata=metadata,
        claim_envelope=envelope,
        resources=parsed.resources,
        relationships=relationships,
        findings=findings,
        evidence=evidence,
        coverage=coverage,
        validation_report=vr,
        modules=parsed.modules,
    )
