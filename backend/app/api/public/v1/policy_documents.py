"""Policy document upload, org-wide viewing and draft requirement publication (§6.3)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.policy import Policy, PolicyDocument, PolicyRequirementRecord, PolicyVersion
from app.db.models.tenancy import BusinessUnit, Environment, Project
from app.db.session import bind_tenant, get_db
from app.domains.policy_engine.document_storage import get_document_storage, stored_from_url
from app.shared.contracts.policy import PolicyRequirement
from app.shared.errors import InvalidInputError, NotFoundError
from app.shared.security.auth import require_capability, require_role
from app.shared.security.context import RequestContext, require_context
from app.workflows.policy_ingestion import (
    POLICY_SCOPE_TYPES,
    ingest_policy_document,
    publish_policy_requirements,
)

router = APIRouter(tags=["policy-documents"])

DOCUMENT_CAPABILITY = {
    "ORG": "policy.document.org.manage",
    "BUSINESS_UNIT": "policy.document.bu.manage",
    "PROJECT": "policy.document.project.manage",
    "ENVIRONMENT": "policy.document.project.manage",
}


def document_db(
    ctx: RequestContext = Depends(require_context), db: Session = Depends(get_db)
) -> Session:
    """Bind PostgreSQL RLS to the caller tenant for document endpoints.

    Purpose: FastAPI dependency that opens the request database session and binds
             app.current_org_id before any policy document query runs.
    Use case: Every /v1/policy-documents call under demo-org can only see demo-org policy
              documents and versions.
    Tables: none (pure helper)
    """
    bind_tenant(db, organization_id=ctx.organization_id)
    return db


def _scope_details(
    db: Session, *, org_key: str, scope_type: str, scope_key: str | None
) -> tuple[str, str | None, str | None]:
    """Return (scope_id, business_unit_id, project_id) after validating the scope object.

    Purpose: Resolves ORG, BUSINESS_UNIT, PROJECT or ENVIRONMENT scope keys to their
             canonical scope_id and parent business_unit_id/project_id so document
             capabilities can be checked at the right level.
    Use case: Uploading a PROJECT-scoped PDF for stage3-project resolves
              bu_key=demo-platform and project_key=stage3-project for the capability
              check.
    Tables: business_units, environments, projects
    """
    if scope_type not in POLICY_SCOPE_TYPES:
        raise InvalidInputError(f"Unsupported scope_type: {scope_type}")
    if scope_type == "ORG":
        return org_key, None, None
    key = scope_key or ""
    if not key:
        raise InvalidInputError(f"scope_key is required for {scope_type}")
    if scope_type == "BUSINESS_UNIT":
        bu = db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == org_key, BusinessUnit.key == key
            )
        ).scalar_one_or_none()
        if bu is None:
            raise NotFoundError("Business unit not found")
        return bu.key, bu.key, None
    if scope_type == "PROJECT":
        project = db.execute(
            select(Project).where(Project.organization_id == org_key, Project.key == key)
        ).scalar_one_or_none()
        if project is None:
            raise NotFoundError("Project not found")
        bu_key = None
        if project.business_unit_id:
            bu = db.execute(
                select(BusinessUnit).where(
                    BusinessUnit.organization_id == org_key,
                    BusinessUnit.id == project.business_unit_id,
                )
            ).scalar_one_or_none()
            bu_key = bu.key if bu else None
        return project.key, bu_key, project.key
    env = db.execute(
        select(Environment).where(Environment.organization_id == org_key, Environment.key == key)
    ).scalar_one_or_none()
    if env is None:
        raise NotFoundError("Environment not found")
    bu_key, project_key = None, None
    if env.project_id:
        project = db.execute(
            select(Project).where(Project.organization_id == org_key, Project.id == env.project_id)
        ).scalar_one_or_none()
        if project:
            project_key = project.key
            if project.business_unit_id:
                bu = db.execute(
                    select(BusinessUnit).where(
                        BusinessUnit.organization_id == org_key,
                        BusinessUnit.id == project.business_unit_id,
                    )
                ).scalar_one_or_none()
                bu_key = bu.key if bu else None
    return env.key, bu_key, project_key


def _document_out(doc: PolicyDocument, pv: PolicyVersion | None = None) -> dict[str, Any]:
    """Serialize a PolicyDocument row with optional version fields for API responses.

    Purpose: Builds the stable policy-document JSON shape (metadata, hash, S3 reference,
             scope, uploader, status and version status) shared by upload, list and detail
             endpoints.
    Use case: The Policy Documents table in the console renders filename, page/section
              counts, SHA-256 prefix, s3_url and DRAFT status from this serializer.
    Tables: policy_documents, policy_versions
    """
    return {
        "id": doc.id,
        "organization_id": doc.organization_id,
        "policy_id": doc.policy_id,
        "policy_version_id": doc.policy_version_id,
        "version": pv.version if pv else None,
        "version_status": pv.status if pv else None,
        "filename": doc.filename,
        "content_type": doc.content_type,
        "content_hash": doc.content_hash,
        "file_size_bytes": doc.file_size_bytes,
        "page_count": doc.page_count,
        "section_count": len(doc.parsed_sections or []),
        "s3_bucket": doc.s3_bucket,
        "s3_key": doc.s3_key,
        "s3_url": doc.s3_url,
        "scope_type": doc.scope_type,
        "scope_id": doc.scope_id,
        "uploaded_by": doc.uploaded_by,
        "status": doc.status,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


def _get_document(db: Session, *, document_id: str, organization_id: str) -> PolicyDocument:
    """Load a policy document in the caller tenant or raise 404.

    Purpose: Tenant-scoped helper used by detail, download and content endpoints so
             another organization's document ID returns NotFound.
    Use case: A VIEWER requests /v1/policy-documents/{id} for a document uploaded by
              ORG_ADMIN in the same organization.
    Tables: policy_documents
    """
    doc = db.execute(
        select(PolicyDocument).where(
            PolicyDocument.id == document_id,
            PolicyDocument.organization_id == organization_id,
        )
    ).scalar_one_or_none()
    if doc is None:
        raise NotFoundError("Policy document not found")
    return doc


@router.post("/policy-documents", status_code=201)
async def upload_policy_document(
    file: UploadFile = File(...),
    policy_key: str = Form(min_length=1, max_length=128),
    version: str = Form(min_length=1, max_length=64),
    scope_type: str = Form("ORG"),
    scope_key: str | None = Form(None),
    change_summary: str | None = Form(None),
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Upload a .pdf or .docx policy document; always yields an unapproved DRAFT version.

    Purpose: Implements POST /v1/policy-documents: validates scope and upload capability,
             enforces the 10 MB read cap, creates the Policy row if needed, and delegates
             to ingest_policy_document for private storage, parsing, advisory AI draft and
             DRAFT PolicyVersion creation.
    Use case: ORG_ADMIN uploads ORG-BASELINE v2.0 PDF in the console; the response returns
              the parsed document and DRAFT version ready for human requirements
              publication.
    Tables: audit_logs, business_units, environments, policies, policy_documents,
            policy_versions, projects
    """
    scope_id, bu_key, project_key = _scope_details(
        db, org_key=ctx.organization_id, scope_type=scope_type, scope_key=scope_key
    )
    require_capability(
        ctx,
        DOCUMENT_CAPABILITY[scope_type],
        organization_id=ctx.organization_id,
        scope_type=scope_type,
        scope_id=scope_id,
        business_unit_id=bu_key,
        project_id=project_key,
    )
    data = await file.read(settings.max_policy_doc_bytes + 1)
    policy = db.execute(
        select(Policy).where(
            Policy.organization_id == ctx.organization_id, Policy.key == policy_key
        )
    ).scalar_one_or_none()
    if policy is None:
        policy = Policy(
            organization_id=ctx.organization_id,
            key=policy_key,
            name=policy_key,
            owner=ctx.actor,
        )
        db.add(policy)
        db.flush()
    pv, doc, info = ingest_policy_document(
        db,
        organization_id=ctx.organization_id,
        policy_id=policy.id,
        version=version,
        actor=ctx.actor,
        filename=file.filename or "policy.pdf",
        data=data,
        scope_type=scope_type,
        scope_id=scope_id,
        change_summary=change_summary,
    )
    db.commit()
    return {
        "document": _document_out(doc, pv),
        "policy_version": {"id": pv.id, "version": pv.version, "status": pv.status},
        "ingestion": info,
        "ai_draft_advisory": True,
        "next_action": "Review and publish normalized requirements, then obtain human approval.",
    }


@router.get("/policy-documents")
def list_policy_documents(
    scope_type: str | None = Query(None),
    scope_id: str | None = Query(None),
    policy_key: str | None = Query(None),
    status: str | None = Query(None),
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Org-wide read access to policy document metadata and S3 references.

    Purpose: Implements GET /v1/policy-documents for any VIEWER or above, joining
             PolicyVersion and optionally Policy to filter by scope_type, scope_id, status
             or policy_key.
    Use case: A VIEWER opens the Policy Documents tab and sees every uploaded document in
              demo-org with its S3 reference and status.
    Tables: policies, policy_documents, policy_versions
    """
    require_role(ctx, "VIEWER")
    q = (
        select(PolicyDocument, PolicyVersion)
        .join(PolicyVersion, PolicyVersion.id == PolicyDocument.policy_version_id)
        .where(PolicyDocument.organization_id == ctx.organization_id)
    )
    if scope_type:
        q = q.where(PolicyDocument.scope_type == scope_type)
    if scope_id:
        q = q.where(PolicyDocument.scope_id == scope_id)
    if status:
        q = q.where(PolicyDocument.status == status)
    if policy_key:
        q = q.join(Policy, Policy.id == PolicyDocument.policy_id).where(Policy.key == policy_key)
    rows = db.execute(q.order_by(PolicyDocument.created_at.desc())).all()
    return {"items": [_document_out(doc, pv) for doc, pv in rows]}


@router.get("/policy-documents/{document_id}")
def get_policy_document(
    document_id: str,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Org-wide read access to parsed policy text, sections and the advisory AI draft.

    Purpose: Implements GET /v1/policy-documents/{id}, adding parsed_text,
             parsed_sections, ai_draft and model/prompt versions to the metadata for human
             review.
    Use case: Reviewer clicks Parsed content on ORG-BASELINE v2.0 to read the extracted
              sections and advisory AI draft before pasting requirements.
    Tables: policy_documents, policy_versions
    """
    require_role(ctx, "VIEWER")
    doc = _get_document(db, document_id=document_id, organization_id=ctx.organization_id)
    pv = db.get(PolicyVersion, doc.policy_version_id)
    result = _document_out(doc, pv)
    result.update(
        {
            "parsed_text": doc.parsed_text,
            "parsed_sections": doc.parsed_sections or [],
            "ai_draft": doc.ai_draft,
            "ai_draft_model_version": doc.ai_draft_model_version,
            "ai_draft_prompt_version": doc.ai_draft_prompt_version,
            "ai_draft_advisory": True,
        }
    )
    return result


@router.get("/policy-documents/{document_id}/download")
def download_policy_document(
    document_id: str,
    inline: bool = Query(True),
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Return a short-lived presigned S3 GET URL (or local /content path) for org members.

    Purpose: Implements GET /v1/policy-documents/{id}/download by asking the configured
             storage backend for a time-limited GET link (or the local /content path) plus
             expiry metadata.
    Use case: Console Preview/Download fetches a presigned S3 URL valid for
              PRESIGNED_URL_TTL_SECONDS, then downloads without sending auth headers to
              S3.
    Tables: policy_documents
    """
    require_role(ctx, "VIEWER")
    doc = _get_document(db, document_id=document_id, organization_id=ctx.organization_id)
    stored = stored_from_url(doc.s3_url, doc.s3_bucket, doc.content_type)
    url = get_document_storage().presigned_get(
        stored, document_id=doc.id, filename=doc.filename, inline=inline
    )
    return {
        "url": url,
        "backend": stored.backend,
        "content_type": doc.content_type,
        "filename": doc.filename,
        "expires_in_seconds": settings.presigned_url_ttl_seconds,
    }


@router.get("/policy-documents/{document_id}/content")
def policy_document_content(
    document_id: str,
    inline: bool = Query(True),
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> Response:
    """Stream original bytes for the local adapter; redirect to presigned S3 URL in S3 mode.

    Purpose: Implements GET /v1/policy-documents/{id}/content: in local storage mode it
             streams the file with safe Content-Disposition and nosniff headers; in S3
             mode it responds 307 to the presigned URL.
    Use case: Local Compose demo previews a DOCX from local artifact storage while AWS
              deployments redirect the browser to private S3.
    Tables: policy_documents
    """
    require_role(ctx, "VIEWER")
    doc = _get_document(db, document_id=document_id, organization_id=ctx.organization_id)
    backend = get_document_storage()
    stored = stored_from_url(doc.s3_url, doc.s3_bucket, doc.content_type)
    if stored.backend == "s3":
        return RedirectResponse(
            url=backend.presigned_get(
                stored, document_id=doc.id, filename=doc.filename, inline=inline
            ),
            status_code=307,
        )
    data = backend.read(stored, organization_id=ctx.organization_id)
    disposition = ("inline" if inline else "attachment") + f'; filename="{quote(doc.filename)}"'
    return Response(
        content=data,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": disposition,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


class RequirementsPublishRequest(BaseModel):
    requirements: list[dict[str, Any]] = Field(min_length=1)


@router.put("/policies/{version_id}/requirements")
def put_policy_requirements(
    version_id: str,
    payload: RequirementsPublishRequest,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Human-reviewed normalized requirements for a DRAFT version, bound to its source document.

    Purpose: Implements PUT /v1/policies/{version_id}/requirements: enforces publication
             capability at the document scope, validates each PolicyRequirement contract,
             and delegates to publish_policy_requirements, which binds
             source_provenance.document_id and appends the immutable requirement rows.
    Use case: ORG_ADMIN pastes ORG-NET-01 JSON in the console and publishes it to the
              DRAFT version before approving it.
    Tables: audit_logs, business_units, environments, policy_documents,
            policy_requirements, policy_versions, projects
    """
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == version_id, PolicyVersion.organization_id == ctx.organization_id
        )
    ).scalar_one_or_none()
    if pv is None:
        raise NotFoundError("Policy version not found")
    doc = db.execute(
        select(PolicyDocument).where(
            PolicyDocument.policy_version_id == pv.id,
            PolicyDocument.organization_id == ctx.organization_id,
        )
    ).scalar_one_or_none()
    scope_type = doc.scope_type if doc else "ORG"
    scope_id, bu_key, project_key = _scope_details(
        db,
        org_key=ctx.organization_id,
        scope_type=scope_type,
        scope_key=doc.scope_id if doc else None,
    )
    require_capability(
        ctx,
        "policy.requirements.publish",
        organization_id=ctx.organization_id,
        scope_type=scope_type,
        scope_id=scope_id,
        business_unit_id=bu_key,
        project_id=project_key,
    )
    try:
        requirements = [PolicyRequirement(**raw) for raw in payload.requirements]
    except ValueError as exc:
        raise InvalidInputError(f"Invalid PolicyRequirement payload: {exc}") from exc
    report = publish_policy_requirements(
        db,
        version_id=pv.id,
        organization_id=ctx.organization_id,
        actor=ctx.actor,
        requirements=requirements,
    )
    db.commit()
    return {
        "policy_version_id": pv.id,
        "status": pv.status,
        "source_document_id": doc.id if doc else None,
        **report,
    }


@router.get("/policies/{version_id}/requirements")
def get_version_requirements(
    version_id: str,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(document_db),
) -> dict[str, Any]:
    """Read normalized requirements for any version in the organization.

    Purpose: Implements GET /v1/policies/{version_id}/requirements for VIEWER and above,
             returning the persisted PolicyRequirement payloads and version status.
    Use case: Console loads existing requirements for the DRAFT version instead of the
              default template when the reviewer reopens Parsed content.
    Tables: policy_requirements, policy_versions
    """
    require_role(ctx, "VIEWER")
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == version_id, PolicyVersion.organization_id == ctx.organization_id
        )
    ).scalar_one_or_none()
    if pv is None:
        raise NotFoundError("Policy version not found")
    rows = (
        db.execute(
            select(PolicyRequirementRecord).where(
                PolicyRequirementRecord.policy_version_id == pv.id
            )
        )
        .scalars()
        .all()
    )
    return {
        "version_id": pv.id,
        "status": pv.status,
        "requirements": [r.payload for r in rows],
    }
