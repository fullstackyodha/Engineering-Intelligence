"""Minimal, provenance-preserving, content-addressed AI context (§7.4, §20.3.4, ADR-028)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.ai import AIContextSnapshotRecord
from app.domains.ai_intelligence.guardrails import isolate_untrusted
from app.shared.contracts.ai import AIContextSnapshot, AITask
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.policy import PolicyEvaluation, PolicySnapshot
from app.shared.versioning import sha256_canonical


def build_context(
    db: Session,
    *,
    snapshot: InfrastructureSnapshot,
    policy_snapshot: PolicySnapshot,
    evaluations: list[PolicyEvaluation],
    task: AITask,
    focus_resource_ids: list[str] | None = None,
    focus_finding_ids: list[str] | None = None,
    known_unknowns: list[str] | None = None,
) -> AIContextSnapshot:
    """Assemble the scoped, fingerprinted evidence context for an AI task.

    Purpose: Filters resources, relationships, findings, evidence, policy snapshot and
             evaluations to the task focus, records the exact IDs, hashes and known
             unknowns, and returns an immutable, content-hashed AIContext whose context_id
             is deterministic.
    Use case: Before policy explanation the builder selects only the failed rds.tf:46
              resources and their evidence so the model receives no unrelated tenant data.
    Tables: ai_context_snapshots
    """
    focus = set(focus_resource_ids or [])
    findings = [
        f for f in snapshot.findings if not focus_finding_ids or f.finding_id in focus_finding_ids
    ]
    if not focus:
        focus = {rid for f in findings for rid in f.affected_resources}
    resources = [r for r in snapshot.resources if not focus or r.terraform_address in focus]
    resource_ids = {r.resource_id for r in resources}
    relationships = [
        e
        for e in snapshot.relationships
        if e.source_id in resource_ids or e.target_id in resource_ids
    ]
    ev_ids = {ev_ref for f in findings for ev_ref in f.evidence_refs}
    ev_ids.update(e.evidence_id for e in snapshot.evidence if e.subject_resource in resource_ids)
    evals = [e for e in evaluations if not focus or e.subject_id in focus or e.subject_id is None]

    unknowns = list(known_unknowns or [])
    unknowns += snapshot.claim_envelope.limitations
    unknown_attrs = [
        f"{r.terraform_address}:{p}"
        for r in resources
        for p, a in r.attributes.items()
        if a.value_status.value == "UNKNOWN"
    ]
    unknowns += unknown_attrs[:20]

    def slim(obj: Any) -> dict[str, Any]:
        return obj.model_dump(mode="json") if hasattr(obj, "model_dump") else dict(obj)

    raw: dict[str, Any] = {
        "task": task.value,
        "analysis_id": snapshot.metadata.analysis_id,
        "policy_snapshot_id": policy_snapshot.policy_snapshot_id,
        "resources": [
            slim(
                {
                    "resource_id": r.resource_id,
                    "resource_type": r.resource_type,
                    "attributes": {
                        k: {
                            "value": a.value,
                            "status": a.value_status.value,
                            "provenance": a.provenance,
                        }
                        for k, a in r.attributes.items()
                    },
                }
            )
            for r in resources
        ],
        "relationships": [slim(e) for e in relationships[:50]],
        "findings": [
            slim(
                {
                    "finding_id": f.finding_id,
                    "rule_id": f.rule_id,
                    "description": isolate_untrusted(f.description)[0],
                    "evidence_refs": f.evidence_refs,
                }
            )
            for f in findings[:20]
        ],
        "policy_evaluations": [
            slim(
                {"requirement_id": e.requirement_id, "outcome": e.outcome.value, "reason": e.reason}
            )
            for e in evals[:30]
        ],
        "evidence_refs": sorted(ev_ids)[:50],
        "known_unknowns": unknowns[:30],
        "analysis_mode": snapshot.metadata.analysis_mode.value,
        "claim_envelope": slim(snapshot.claim_envelope),
    }
    serialized = sha256_canonical(raw)
    digest = sha256_canonical(serialized)
    ttl_tokens = len(serialized) // 4
    if ttl_tokens > settings.max_context_tokens:
        compact = {k: v for k, v in raw.items() if k not in ("relationships", "policy_evaluations")}
        raw = compact
        serialized = sha256_canonical(raw)
        digest = sha256_canonical(serialized)
    context = AIContextSnapshot(
        context_id=f"ctx:{digest[:24]}",
        analysis_id=snapshot.metadata.analysis_id,
        policy_snapshot_id=policy_snapshot.policy_snapshot_id,
        task=task,
        resources=raw["resources"],
        relationships=raw.get("relationships", []),
        findings=raw["findings"],
        policy_evaluations=raw.get("policy_evaluations", []),
        evidence_refs=raw["evidence_refs"],
        known_unknowns=raw["known_unknowns"],
        token_estimate=len(serialized) // 4,
    )
    exists = db.execute(
        select(AIContextSnapshotRecord).where(
            AIContextSnapshotRecord.organization_id == snapshot.metadata.organization_id,
            AIContextSnapshotRecord.content_hash == digest,
        )
    ).scalar_one_or_none()
    if exists is None:
        db.add(
            AIContextSnapshotRecord(
                organization_id=snapshot.metadata.organization_id,
                context_id=context.context_id,
                content_hash=digest,
                payload=context.model_dump(mode="json"),
            )
        )
        db.flush()
    return context
