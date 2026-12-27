"""Internal API orchestration, tenant isolation and RFC 9457 errors (§20.7, §11)."""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db.models  # noqa: F401
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from tests.conftest import STAGE3_ROOT, load_stage3_policies

logging.disable(logging.CRITICAL)


def _client() -> tuple[TestClient, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    load_stage3_policies(db, org="org-a")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), engine


def test_internal_analyses_lifecycle_and_decision_package() -> None:
    client, engine = _client()
    try:
        headers = {"X-Organization-Id": "org-a", "X-Actor": "alice", "X-Role": "ANALYST"}
        payload = {
            "project_id": "stage3-project",
            "environment_id": "production",
            "analysis_mode": "SOURCE_STATIC",
            "snapshot_root": str(STAGE3_ROOT),
            "idempotency_key": "idem-1",
        }
        first = client.post("/internal/v1/analyses", json=payload, headers=headers)
        assert first.status_code == 201
        analysis_id = first.json()["analysis_id"]
        assert first.json()["duplicate"] is False

        duplicate = client.post("/internal/v1/analyses", json=payload, headers=headers)
        assert duplicate.status_code == 201 and duplicate.json()["duplicate"] is True
        assert duplicate.json()["analysis_id"] == analysis_id

        status = client.get(f"/internal/v1/analyses/{analysis_id}", headers=headers)
        assert status.status_code == 200
        from app.workflows.security_assessment import STAGES

        assert len(status.json()["stages"]) == len(STAGES) == 8

        run = client.post(f"/internal/v1/analyses/{analysis_id}/run", headers=headers)
        assert run.status_code == 200
        assert run.json()["validation_status"] == "APPROVAL_PENDING"
        assert run.json()["preferred_option_id"]

        pkg = client.get(f"/internal/v1/analyses/{analysis_id}/decision-package", headers=headers)
        assert pkg.status_code == 200
        assert pkg.json()["organization_id"] == "org-a"
        assert len(pkg.json()["recommendation"]["options"]) >= 2

        # Cross-tenant access is blocked
        other = {"X-Organization-Id": "org-b"}
        assert client.get(f"/internal/v1/analyses/{analysis_id}", headers=other).status_code == 404
        assert (
            client.get(
                f"/internal/v1/analyses/{analysis_id}/decision-package", headers=other
            ).status_code
            == 404
        )

        # Missing tenant header produces RFC 9457 problem response
        bad = client.get(f"/internal/v1/analyses/{analysis_id}")
        assert bad.status_code == 403
        assert bad.headers["content-type"].startswith("application/problem+json")
        assert "detail" in bad.json()
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_approval_requires_approver_role() -> None:
    client, engine = _client()
    try:
        headers = {"X-Organization-Id": "org-a", "X-Actor": "alice", "X-Role": "ANALYST"}
        denied = client.post("/internal/v1/policies/nonexistent/approve", json={}, headers=headers)
        assert denied.status_code == 403
        assert denied.headers["content-type"].startswith("application/problem+json")
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
