"""Policy document ingestion, requirement publication and human approval (§6.3, §9.2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.policy import (
    Policy,
    PolicyAssignment,
    PolicyDocument,
    PolicyRequirementRecord,
    PolicyVersion,
)
from app.db.models.tenancy import AuditLog
from app.domains.ai_intelligence.gateway import CompletionRequest, LLMGateway
from app.domains.ai_intelligence.guardrails import assert_no_credentials, isolate_untrusted
from app.domains.ai_intelligence.prompt_registry import get_prompt
from app.domains.policy_engine.document_parsing import parse_policy_document
from app.domains.policy_engine.document_storage import DocumentStorage, get_document_storage
from app.domains.policy_engine.requirement_normalization import validate_requirements
from app.shared.contracts.ai import AITask
from app.shared.contracts.policy import PolicyRequirement
from app.shared.errors import (
    ConflictError,
    InvalidInputError,
    ProviderError,
    UnauthorizedError,
)
from app.shared.security.auth import role_satisfies

POLICY_SCOPE_TYPES = frozenset({"ORG", "BUSINESS_UNIT", "PROJECT", "ENVIRONMENT"})


def ingest_policy_document(
    db: Session,
    *,
    organization_id: str,
    policy_id: str,
    version: str,
    actor: str,
    filename: str,
    data: bytes,
    scope_type: str = "ORG",
    scope_id: str | None = None,
    change_summary: str | None = None,
    storage: DocumentStorage | None = None,
    gateway: LLMGateway | None = None,
) -> tuple[PolicyVersion, PolicyDocument, dict[str, object]]:
    """Store a PDF/DOCX in private S3, parse it and create an unapproved DRAFT version.

    Purpose: Validates scope and policy, parses the document, rejects duplicate content
             hashes and version labels, sends isolated sections to the advisory extraction
             prompt, creates a DRAFT policy_versions row, stores original bytes via the
             configured storage backend, inserts policy_documents with
             s3_url/parsed_text/parsed_sections/ai_draft, compensates storage on flush
             failure and audits upload and draft events.
    Use case: Uploading ORG-BASELINE 2.0 PDF returns 201 with DRAFT version, parsed
              sections and s3:// reference; identical re-upload returns 409
              DUPLICATE_POLICY_DOCUMENT.
    Tables: audit_logs, policies, policy_documents, policy_versions
    """
    if scope_type not in POLICY_SCOPE_TYPES:
        raise InvalidInputError(f"Unsupported policy scope type: {scope_type}")
    policy = db.execute(
        select(Policy).where(Policy.id == policy_id, Policy.organization_id == organization_id)
    ).scalar_one_or_none()
    if policy is None:
        raise InvalidInputError("Policy not found in organization")
    parsed = parse_policy_document(data, filename)
    duplicate = db.execute(
        select(PolicyDocument).where(
            PolicyDocument.organization_id == organization_id,
            PolicyDocument.policy_id == policy_id,
            PolicyDocument.content_hash == parsed.content_hash,
        )
    ).scalar_one_or_none()
    if duplicate is not None:
        err = ConflictError("This policy document has already been uploaded for this policy")
        err.error_code = "DUPLICATE_POLICY_DOCUMENT"
        raise err
    existing_version = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.policy_id == policy_id, PolicyVersion.version == version
        )
    ).scalar_one_or_none()
    if existing_version is not None:
        err = ConflictError(f"Policy version {version} already exists")
        err.error_code = "DUPLICATE_POLICY_VERSION"
        raise err

    # AI extraction is strictly advisory: untrusted document text is isolated before any LLM call.
    prompt = get_prompt(AITask.POLICY_REQUIREMENT_EXTRACTION)
    untrusted = [
        {"heading": s.heading, "text": isolate_untrusted(s.text)[0], "location": s.location}
        for s in parsed.sections
    ]
    user_payload = json.dumps(
        {"task": AITask.POLICY_REQUIREMENT_EXTRACTION.value, "document_sections": untrusted},
        sort_keys=True,
    )
    assert_no_credentials(user_payload, prompt.instructions)
    response = (gateway or LLMGateway()).complete(
        CompletionRequest(
            task=AITask.POLICY_REQUIREMENT_EXTRACTION,
            system=prompt.instructions,
            user=user_payload,
        )
    )

    backend = storage or get_document_storage()
    pv = PolicyVersion(
        organization_id=organization_id,
        policy_id=policy_id,
        version=version,
        status="DRAFT",
        change_summary=change_summary
        or f"Draft from {parsed.filename} ({parsed.content_hash[:12]})",
        immutable=True,
    )
    db.add(pv)
    db.flush()

    try:
        stored = backend.put(
            organization_id=organization_id,
            policy_key=policy.key,
            document_id=pv.id,
            filename=parsed.filename,
            data=data,
            content_type=parsed.content_type,
            metadata={
                "organization-id": organization_id,
                "policy-id": policy_id,
                "policy-version-id": pv.id,
                "sha256": parsed.content_hash,
                "scope-type": scope_type,
                "scope-id": scope_id or organization_id,
            },
        )
    except Exception as exc:
        raise ProviderError("Policy document storage unavailable") from exc

    doc = PolicyDocument(
        organization_id=organization_id,
        policy_id=policy_id,
        policy_version_id=pv.id,
        filename=parsed.filename,
        content_type=parsed.content_type,
        content_hash=parsed.content_hash,
        file_size_bytes=parsed.file_size,
        page_count=parsed.page_count,
        s3_bucket=stored.bucket,
        s3_key=stored.key,
        s3_url=stored.s3_url,
        parsed_text=parsed.full_text,
        parsed_sections=[
            {"heading": s.heading, "text": s.text, "location": s.location} for s in parsed.sections
        ],
        ai_draft=response.content,
        ai_draft_model_version=response.model_version,
        ai_draft_prompt_version=prompt.version,
        scope_type=scope_type,
        scope_id=scope_id or organization_id,
        uploaded_by=actor,
        status="AVAILABLE",
    )
    db.add(doc)
    try:
        db.flush()
    except Exception:
        backend.delete(stored)
        raise
    db.add(
        AuditLog(
            organization_id=organization_id,
            actor=actor,
            action="policy_document_uploaded",
            resource_type="policy_document",
            resource_id=doc.id,
            details={
                "policy_id": policy_id,
                "policy_version_id": pv.id,
                "content_hash": parsed.content_hash,
                "s3_url": stored.s3_url,
                "scope_type": scope_type,
                "scope_id": scope_id or organization_id,
            },
        )
    )
    db.add(
        AuditLog(
            organization_id=organization_id,
            actor=actor,
            action="policy_version_drafted",
            resource_type="policy_version",
            resource_id=pv.id,
            details={"policy_id": policy_id, "content_hash": parsed.content_hash},
        )
    )
    db.flush()
    return (
        pv,
        doc,
        {
            "content_hash": parsed.content_hash,
            "sections": parsed.section_count,
            "page_count": parsed.page_count,
            "file_size_bytes": parsed.file_size,
            "s3_url": stored.s3_url,
            "ai_draft": response.content,
            "model_version": response.model_version,
            "prompt_version": prompt.version,
        },
    )


def publish_policy_requirements(
    db: Session,
    *,
    version_id: str,
    organization_id: str,
    actor: str,
    requirements: list[PolicyRequirement],
) -> dict[str, object]:
    """Human-reviewed normalized requirements for an immutable DRAFT version.

    Purpose: Requires a DRAFT version with no existing requirement rows, binds
             source_provenance.document_id to the uploaded document, validates
             requirements, appends policy_requirements rows and audits
             policy_requirements_published.
    Use case: ORG_ADMIN publishes ORG-NET-01 JSON from the parsed PDF; a second publish
              attempt returns 409 REQUIREMENTS_ALREADY_PUBLISHED.
    Tables: audit_logs, policy_documents, policy_requirements, policy_versions
    """
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == version_id, PolicyVersion.organization_id == organization_id
        )
    ).scalar_one_or_none()
    if pv is None:
        raise InvalidInputError("Policy version not found")
    if pv.status != "DRAFT":
        raise ConflictError("Requirements can only be published to a DRAFT policy version")
    existing = (
        db.execute(
            select(PolicyRequirementRecord).where(
                PolicyRequirementRecord.policy_version_id == pv.id
            )
        )
        .scalars()
        .first()
    )
    if existing is not None:
        err = ConflictError("Requirements are already published for this immutable draft")
        err.error_code = "REQUIREMENTS_ALREADY_PUBLISHED"
        raise err
    doc = db.execute(
        select(PolicyDocument).where(
            PolicyDocument.policy_version_id == pv.id,
            PolicyDocument.organization_id == organization_id,
        )
    ).scalar_one_or_none()
    normalized: list[PolicyRequirement] = []
    for req in requirements:
        data = req.model_dump(mode="json")
        data["policy_version_id"] = pv.id
        if doc is not None:
            provenance = data.setdefault("source_provenance", {}) or {}
            linked = provenance.get("document_id")
            if linked and linked != doc.id:
                raise InvalidInputError(
                    "source_provenance.document_id must match the uploaded document"
                )
            provenance["document_id"] = doc.id
        normalized.append(PolicyRequirement(**data))
    report = validate_requirements(normalized)
    for req in normalized:
        db.add(
            PolicyRequirementRecord(
                policy_version_id=pv.id,
                requirement_id=req.requirement_id,
                payload=req.model_dump(mode="json"),
                is_active=True,
            )
        )
    db.add(
        AuditLog(
            organization_id=organization_id,
            actor=actor,
            action="policy_requirements_published",
            resource_type="policy_version",
            resource_id=pv.id,
            details={
                "policy_id": pv.policy_id,
                "requirement_count": report["requirement_count"],
                "document_id": doc.id if doc else None,
            },
        )
    )
    db.flush()
    return report


def approve_policy_version(
    db: Session,
    *,
    version_id: str,
    organization_id: str,
    actor: str,
    actor_role: str,
) -> PolicyVersion:
    """Activate an approved immutable policy version; human authorization required.

    Purpose: Requires SECURITY_APPROVER rank or above, verifies the version is DRAFT and
             has active requirements, sets APPROVED with approver, approved_at and
             effective_from and writes an audit log.
    Use case: ORG_ADMIN approves ORG-BASELINE v2.0 after publication; approving twice
              returns 409.
    Tables: audit_logs, policy_requirements, policy_versions
    """
    if not role_satisfies(actor_role, "SECURITY_APPROVER"):
        raise UnauthorizedError(
            "Only an APPROVER, PROJECT_LEAD, BU_MANAGER or ORG_ADMIN may approve policy versions"
        )
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == version_id, PolicyVersion.organization_id == organization_id
        )
    ).scalar_one_or_none()
    if pv is None:
        raise InvalidInputError("Policy version not found")
    if pv.status != "DRAFT":
        raise ConflictError(f"Policy version status {pv.status} cannot be approved")
    has_requirements = db.execute(
        select(PolicyRequirementRecord.id).where(
            PolicyRequirementRecord.policy_version_id == pv.id,
            PolicyRequirementRecord.is_active.is_(True),
        )
    ).first()
    if has_requirements is None:
        err = ConflictError("Publish validated policy requirements before approval")
        err.error_code = "REQUIREMENTS_REQUIRED"
        raise err
    pv.status = "APPROVED"
    pv.approved_by = actor
    pv.approved_at = datetime.now(UTC)
    pv.effective_from = pv.approved_at
    db.add(
        AuditLog(
            organization_id=organization_id,
            actor=actor,
            action="policy_version_approved",
            resource_type="policy_version",
            resource_id=pv.id,
            details={"policy_id": pv.policy_id, "version": pv.version},
        )
    )
    db.flush()
    return pv


def load_policy_fixture(
    db: Session,
    *,
    organization_id: str,
    key: str,
    name: str,
    version: str,
    requirements_path: Path,
    approver: str = "fixture-reviewer",
    scope_type: str = "ORG",
    scope_id: str | None = None,
) -> tuple[Policy, PolicyVersion, PolicyAssignment]:
    """Load a normalized policy JSON into immutable approved records for fixture reproducibility.

    Purpose: Validates fixture requirements, idempotently creates the Policy, an APPROVED
             immutable PolicyVersion with requirement rows, and a PINNED active
             PolicyAssignment at the requested scope.
    Use case: The demo seed loads ORG-BASELINE requirements into demo-org and pins them
              for assessments.
    Tables: policies, policy_assignments, policy_requirements, policy_versions
    """
    requirements = [
        PolicyRequirement(**raw)
        for raw in json.loads(requirements_path.read_text(encoding="utf-8"))
    ]
    report = validate_requirements(requirements)
    if not report["valid"]:
        raise InvalidInputError(str(report["errors"]))
    policy = db.execute(
        select(Policy).where(Policy.organization_id == organization_id, Policy.key == key)
    ).scalar_one_or_none()
    if policy is None:
        policy = Policy(organization_id=organization_id, key=key, name=name, owner=approver)
        db.add(policy)
        db.flush()
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.policy_id == policy.id, PolicyVersion.version == version
        )
    ).scalar_one_or_none()
    if pv is None:
        now = datetime.now(UTC)
        pv = PolicyVersion(
            organization_id=organization_id,
            policy_id=policy.id,
            version=version,
            status="APPROVED",
            approved_by=approver,
            approved_at=now,
            effective_from=now,
            immutable=True,
        )
        db.add(pv)
        db.flush()
        for req in requirements:
            db.add(
                PolicyRequirementRecord(
                    policy_version_id=pv.id,
                    requirement_id=req.requirement_id,
                    payload=req.model_dump(mode="json"),
                    is_active=True,
                )
            )
    existing = db.execute(
        select(PolicyAssignment).where(
            PolicyAssignment.organization_id == organization_id,
            PolicyAssignment.policy_id == policy.id,
            PolicyAssignment.scope_type == scope_type,
            PolicyAssignment.scope_id == scope_id,
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = PolicyAssignment(
            organization_id=organization_id,
            policy_id=policy.id,
            scope_type=scope_type,
            scope_id=scope_id,
            version_strategy="PINNED",
            pinned_version_id=pv.id,
            active=True,
        )
        db.add(existing)
    else:
        existing.pinned_version_id = pv.id
        existing.version_strategy = "PINNED"
        existing.active = True
    db.flush()
    return policy, pv, existing
