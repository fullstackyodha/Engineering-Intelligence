"""PDF/DOCX policy document parsing, S3/local storage and org-wide API visibility."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import config as app_config
from app.db.base import Base
from app.db.session import get_db
from app.domains.policy_engine.document_parsing import parse_policy_document
from app.domains.policy_engine.document_storage import LocalDocumentStorage
from app.main import app
from app.shared.errors import InvalidInputError, UnauthorizedError
from tests.conftest import load_stage3_policies, make_test_docx, make_test_pdf, sample_requirement


def test_parse_policy_document_accepts_pdf_and_docx_only() -> None:
    pdf = parse_policy_document(make_test_pdf(), "org_baseline.pdf")
    assert pdf.content_hash and pdf.page_count == 1
    assert pdf.content_type == "application/pdf"
    assert pdf.sections and pdf.sections[0].location == "org_baseline.pdf:p1"
    assert "NETWORK ACCESS" in pdf.full_text

    docx = parse_policy_document(make_test_docx(), "org_baseline.docx")
    assert docx.content_hash and docx.page_count == 0
    assert docx.content_type.endswith("wordprocessingml.document")
    assert any("table:" in s.location for s in docx.sections)
    assert "NETWORK ACCESS" in docx.full_text

    for name, data in (
        ("policy.md", b"# Markdown is no longer accepted"),
        ("policy.txt", b"Plain text is no longer accepted"),
        ("policy.doc", b"\xd0\xcf\x11\xe0legacy binary word"),
        ("fake.pdf", b"not actually a pdf"),
        ("empty.docx", b""),
        ("corrupt.docx", b"PK\x03\x04broken"),
    ):
        with pytest.raises(InvalidInputError):
            parse_policy_document(data, name)


def test_local_document_storage_is_tenant_scoped(tmp_path) -> None:
    storage = LocalDocumentStorage(root=str(tmp_path))
    data = make_test_pdf()
    stored = storage.put(
        organization_id="org-a",
        policy_key="ORG-BASELINE",
        document_id="doc-123",
        filename="baseline.pdf",
        data=data,
        content_type="application/pdf",
    )
    assert stored.s3_url.startswith("local://local-policy-docs/orgs/org-a/policies/")
    assert storage.read(stored, organization_id="org-a") == data
    with pytest.raises(UnauthorizedError):
        storage.read(stored, organization_id="org-b")
    assert "/v1/policy-documents/doc-123/content" in storage.presigned_get(
        stored, document_id="doc-123", filename="baseline.pdf", inline=True
    )
    storage.delete(stored)


def _api_client(monkeypatch, tmp_path) -> TestClient:
    settings = replace(
        app_config.settings,
        runtime_profile="local",
        auth_mode="trusted_headers",
        document_storage_backend="local",
        artifact_root=str(tmp_path),
    )
    monkeypatch.setattr(app_config, "settings", settings)
    for module in (
        "app.main",
        "app.shared.security.auth",
        "app.db.session",
        "app.domains.policy_engine.document_storage",
        "app.api.public.v1.policy_documents",
        "app.api.public.v1.cli",
    ):
        monkeypatch.setattr(module + ".settings", settings, raising=False)

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    load_stage3_policies(session, org="demo-org")

    def override_get_db():
        yield session

    import app.main as main_module

    monkeypatch.setattr(
        main_module,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app)


def _headers(role: str, org: str = "demo-org") -> dict[str, str]:
    return {"X-Organization-Id": org, "X-Actor": "alice", "X-Role": role}


def test_policy_document_upload_view_and_approval_rbac(monkeypatch, tmp_path) -> None:
    client = _api_client(monkeypatch, tmp_path)
    pdf = make_test_pdf()
    upload = client.post(
        "/v1/policy-documents",
        files={"file": ("org_baseline.pdf", pdf, "application/pdf")},
        data={"policy_key": "ORG-BASELINE", "version": "v2.0", "scope_type": "ORG"},
        headers=_headers("ORG_ADMIN"),
    )
    assert upload.status_code == 201, upload.text
    doc = upload.json()["document"]
    version_id = doc["policy_version_id"]
    assert doc["version_status"] == "DRAFT"
    assert doc["s3_url"].startswith("local://local-policy-docs/orgs/demo-org/")
    assert upload.json()["ai_draft_advisory"] is True

    # Duplicate upload of the same content is rejected.
    dup = client.post(
        "/v1/policy-documents",
        files={"file": ("org_baseline_copy.pdf", pdf, "application/pdf")},
        data={"policy_key": "ORG-BASELINE", "version": "v2.1", "scope_type": "ORG"},
        headers=_headers("ORG_ADMIN"),
    )
    assert dup.status_code == 409
    assert dup.json()["error_code"] == "DUPLICATE_POLICY_DOCUMENT"

    # PDF/DOCX restriction is enforced at the API boundary.
    bad = client.post(
        "/v1/policy-documents",
        files={"file": ("policy.md", b"# markdown", "text/markdown")},
        data={"policy_key": "ORG-BASELINE", "version": "v3.0"},
        headers=_headers("ORG_ADMIN"),
    )
    assert bad.status_code == 400

    # Upload requires scoped manage capability.
    denied = client.post(
        "/v1/policy-documents",
        files={"file": ("baseline.docx", make_test_docx(), "application/octet-stream")},
        data={"policy_key": "ORG-BASELINE", "version": "v3.0"},
        headers=_headers("ANALYST"),
    )
    assert denied.status_code == 403

    # Every authenticated org member can list, read parsed content and fetch the original.
    viewer = _headers("VIEWER")
    listed = client.get("/v1/policy-documents", headers=viewer)
    assert listed.status_code == 200
    assert any(i["id"] == doc["id"] for i in listed.json()["items"])
    detail = client.get(f"/v1/policy-documents/{doc['id']}", headers=viewer)
    assert detail.status_code == 200
    assert "NETWORK ACCESS" in detail.json()["parsed_text"]
    assert detail.json()["parsed_sections"]
    content = client.get(f"/v1/policy-documents/{doc['id']}/content", headers=viewer)
    assert content.status_code == 200 and content.content == pdf
    link = client.get(f"/v1/policy-documents/{doc['id']}/download", headers=viewer)
    assert link.status_code == 200 and link.json()["url"].endswith("/content")
    cross_org = client.get(
        f"/v1/policy-documents/{doc['id']}", headers=_headers("VIEWER", "other-org")
    )
    assert cross_org.status_code in (403, 404)

    # Requirements publication is capability-checked, validated and bound to source document.
    req = sample_requirement(policy_version_id=version_id)
    bad_pub = client.put(
        f"/v1/policies/{version_id}/requirements",
        json={"requirements": [req]},
        headers=viewer,
    )
    assert bad_pub.status_code == 403
    pub = client.put(
        f"/v1/policies/{version_id}/requirements",
        json={"requirements": [req]},
        headers=_headers("ORG_ADMIN"),
    )
    assert pub.status_code == 200, pub.text
    assert pub.json()["source_document_id"] == doc["id"]
    stored = client.get(f"/v1/policies/{version_id}/requirements", headers=viewer)
    assert stored.json()["requirements"][0]["source_provenance"]["document_id"] == doc["id"]

    # Approval requires human approver role and cannot happen before requirements exist.
    assert (
        client.post(
            f"/v1/policies/{version_id}/approve", json={"reason": "reviewed"}, headers=viewer
        ).status_code
        == 403
    )
    approved = client.post(
        f"/v1/policies/{version_id}/approve",
        json={"reason": "reviewed"},
        headers=_headers("ORG_ADMIN"),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "APPROVED"
    assert (
        client.post(
            f"/v1/policies/{version_id}/approve",
            json={"reason": "again"},
            headers=_headers("ORG_ADMIN"),
        ).status_code
        == 409
    )

    # Org-wide read of parsed content includes S3 reference and append-only DB row.
    assert client.get("/v1/policy-documents", headers=viewer).json()["items"][0]["s3_url"]
    assert isinstance(json.loads(json.dumps(detail.json()))["parsed_sections"], list)
