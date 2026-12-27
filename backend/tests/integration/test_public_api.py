"""Public API: tenant scope, JWT/API-key auth, IDE anchors, human approval and advisory endpoints."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db.models  # noqa: F401
from app.config import settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.shared.security.auth import verify_hs256_jwt
from tests.conftest import STAGE3_ROOT, load_stage3_policies

logging.disable(logging.CRITICAL)


def _client(org: str = "org-a") -> tuple[TestClient, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    load_stage3_policies(db, org=org)
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), engine


def _jwt(org: str, role: str, actor: str, secret: str) -> str:
    def enc(obj: dict) -> str:
        return (
            base64.urlsafe_b64encode(json.dumps(obj, sort_keys=True).encode()).decode().rstrip("=")
        )

    header = enc({"alg": "HS256", "typ": "JWT"})
    payload = enc(
        {
            "org": org,
            "role": role,
            "sub": actor,
            "exp": int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()),
            "iss": "ei-test",
            "aud": ["ei-api"],
        }
    )
    sig = (
        base64.urlsafe_b64encode(
            hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
        )
        .decode()
        .rstrip("=")
    )
    return f"{header}.{payload}.{sig}"


def test_hs256_jwt_verification() -> None:
    secret = "test-secret"
    token = _jwt("org-a", "APPROVER", "alice", secret)
    claims = verify_hs256_jwt(token, secret, issuer="ei-test", audience="ei-api")
    assert claims["org"] == "org-a" and claims["role"] == "APPROVER"
    try:
        verify_hs256_jwt(token, "wrong-secret", issuer="ei-test", audience="ei-api")
    except Exception as exc:
        assert "signature" in str(exc).lower()
    else:
        raise AssertionError("Invalid signature accepted")


def test_public_analysis_anchors_approval_and_advisory_endpoints() -> None:
    client, engine = _client()
    try:
        headers = {"X-Organization-Id": "org-a", "X-Actor": "alice", "X-Role": "ANALYST"}
        approver = {"X-Organization-Id": "org-a", "X-Actor": "bob", "X-Role": "APPROVER"}

        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/ready").status_code == 200
        assert client.get("/metrics").status_code == 200

        # Explicit hierarchy mapping
        assert (
            client.post(
                "/v1/scope/business-units",
                json={"key": "bu-payments", "name": "Payments"},
                headers=approver,
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/scope/projects",
                json={
                    "key": "stage3-project",
                    "name": "Stage3",
                    "business_unit_key": "bu-payments",
                },
                headers=approver,
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/scope/environments",
                json={
                    "key": "production",
                    "project_key": "stage3-project",
                    "account_ids": ["111122223333"],
                    "regions": ["us-east-1"],
                },
                headers=approver,
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/scope/repositories",
                json={"key": "infra", "project_key": "stage3-project", "root_path": "envs/prod"},
                headers=approver,
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/v1/scope/cloud-connections",
                json={
                    "key": "org-ro",
                    "role_arn": "arn:aws:iam::111122223333:role/ei-ro",
                    "external_id": "ei-ext",
                    "account_ids": ["111122223333"],
                    "regions": ["us-east-1"],
                },
                headers={"X-Organization-Id": "org-a", "X-Actor": "root", "X-Role": "ADMIN"},
            ).status_code
            == 201
        )
        ctx = client.get("/v1/context", headers=headers).json()
        assert ctx["business_units"][0]["key"] == "bu-payments"
        assert ctx["projects"][0]["business_unit_id"]

        created = client.post(
            "/v1/analyses",
            json={
                "project_id": "stage3-project",
                "environment_id": "production",
                "repository_id": "infra",
                "analysis_mode": "SOURCE_STATIC",
                "snapshot_root": str(STAGE3_ROOT),
                "run_async": False,
            },
            headers=headers,
        )
        assert created.status_code == 201
        analysis_id = created.json()["analysis_id"]

        detail = client.get(f"/v1/analyses/{analysis_id}", headers=headers).json()
        assert len(detail["stages"]) == 8
        fp = detail["workspace_fingerprint"]
        assert fp and len(fp) == 64

        pkg = client.get(f"/v1/analyses/{analysis_id}/decision-package", headers=headers).json()
        assert pkg["validation"]["status"] == "STATIC_ASSESSED"
        preferred = pkg["recommendation"]["preferred_option_id"]
        assert preferred

        anchors = client.get(f"/v1/analyses/{analysis_id}/anchors", headers=headers).json()
        assert anchors["count"] >= 1
        anchor = next(a for a in anchors["anchors"] if a["is_preferred"])
        assert anchor["file_path"] == "rds.tf"
        assert anchor["line_start"] == 46
        assert anchor["tf_address"] == "aws_security_group_rule.db_ingress_bad"
        assert anchor["requirement_id"] == "ORG-NET-01"
        assert anchor["policy_scope"] == "ORG"
        assert anchor["policy_version_id"] == "ORG-BASELINE-v1.0"
        assert anchor["organization_id"] == "org-a"
        assert anchor["project_id"] == "stage3-project"
        assert anchor["workspace_fingerprint"] == fp
        assert "source_security_group_id" in anchor["unified_diff"]
        assert anchor["plan_action"] == "update"
        assert anchor["evidence_refs"]
        assert anchor["ai_assumptions"] and anchor["evidence_gaps"] and anchor["reviewer_questions"]

        ide = client.get(
            f"/v1/anchors?workspace_fingerprint={fp}&file_path=rds.tf&preferred_only=true",
            headers=headers,
        ).json()
        assert ide["count"] == 1 and ide["anchors"][0]["option_id"] == preferred
        assert (
            client.get("/v1/anchors?workspace_fingerprint=unknown", headers=headers).json()["count"]
            == 0
        )

        # Cross-tenant isolation
        assert (
            client.get("/v1/analyses", headers={"X-Organization-Id": "org-b"}).json()["items"] == []
        )
        assert (
            client.get(
                f"/v1/analyses/{analysis_id}", headers={"X-Organization-Id": "org-b"}
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/v1/anchors?workspace_fingerprint={fp}", headers={"X-Organization-Id": "org-b"}
            ).json()["count"]
            == 0
        )

        # Human approval + PR artifact (apply forbidden by default)
        denied = client.post(
            f"/v1/analyses/{analysis_id}/approvals",
            json={"option_id": preferred, "reason": "reviewed"},
            headers=headers,
        )
        assert denied.status_code == 403

        approved = client.post(
            f"/v1/analyses/{analysis_id}/approvals",
            json={"option_id": preferred, "reason": "reviewed with team"},
            headers=approver,
        )
        assert approved.status_code == 201
        approval_id = approved.json()["id"]

        assert (
            client.post(
                f"/v1/approvals/{approval_id}/execute", json={"mode": "APPLY"}, headers=approver
            ).status_code
            == 409
        )
        pr = client.post(
            f"/v1/approvals/{approval_id}/execute", json={"mode": "PR"}, headers=approver
        )
        assert pr.status_code == 200 and pr.json()["status"] == "SUCCEEDED"

        # Findings, copilot, pipeline builder, graph, audit and AI claims
        findings = client.get("/v1/findings", headers=headers).json()["items"]
        assert findings
        assert (
            client.post(
                f"/v1/findings/{findings[0]['id']}/transition",
                json={"to_status": "OPEN", "reason": "triaged"},
                headers=headers,
            ).json()["status"]
            == "OPEN"
        )

        copilot = client.post(
            "/v1/copilot/ask",
            json={"analysis_id": analysis_id, "question": "Why is ORG-NET-01 failing?"},
            headers=headers,
        )
        assert copilot.status_code == 200
        assert copilot.json()["advisory_only"] is True
        assert copilot.json()["coverage_warning"]

        pipeline = client.post(
            "/v1/pipelines/generate",
            json={"analysis_id": analysis_id, "repository": "acme/infra"},
            headers=headers,
        ).json()
        assert pipeline["apply_allowed"] is False
        assert "terraform plan" in pipeline["workflow_yaml"]
        assert "terraform apply" not in pipeline["workflow_yaml"]

        graph = client.get(f"/v1/graph/{analysis_id}", headers=headers).json()
        assert graph["backend"] == "relational" and graph["nodes"]
        assert client.get("/v1/audit-logs", headers=headers).json()["items"]
        assert client.get(f"/v1/ai-claims/{analysis_id}", headers=headers).status_code == 200
        assert (
            client.get("/v1/orchestration/plan", headers=headers).json()["autonomous_apply"]
            is False
        )
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ui_static_serving_and_path_traversal(tmp_path: object) -> None:
    from pathlib import Path

    from fastapi import FastAPI

    from app.main import mount_ui

    dist = Path(tmp_path) / "browser"
    dist.mkdir()
    (dist / "index.html").write_text("<html>console</html>", encoding="utf-8")
    (dist / "app.js").write_text("console.log('ei')", encoding="utf-8")
    ui_app = FastAPI()
    mount_ui(ui_app, dist)
    client = TestClient(ui_app)
    assert "console" in client.get("/ui/").text
    assert "console.log" in client.get("/ui/app.js").text
    assert client.get("/ui/../../etc/passwd").status_code == 404  # path traversal blocked, no leak


def test_production_guardrails_require_jwt() -> None:
    import pytest

    from app.main import assert_production_guardrails

    original = (
        settings.runtime_profile,
        settings.auth_mode,
        settings.jwt_secret,
        settings.jwt_issuer,
        settings.jwt_audience,
    )
    try:
        object.__setattr__(settings, "runtime_profile", "production")
        object.__setattr__(settings, "auth_mode", "trusted_headers")
        with pytest.raises(RuntimeError, match="AUTH_MODE=jwt"):
            assert_production_guardrails()
        object.__setattr__(settings, "auth_mode", "jwt")
        with pytest.raises(RuntimeError, match="JWT_SECRET"):
            assert_production_guardrails()
        object.__setattr__(settings, "jwt_secret", "s")
        object.__setattr__(settings, "jwt_issuer", "i")
        object.__setattr__(settings, "jwt_audience", "a")
        assert_production_guardrails()
    finally:
        for name, value in zip(
            ("runtime_profile", "auth_mode", "jwt_secret", "jwt_issuer", "jwt_audience"),
            original,
            strict=True,
        ):
            object.__setattr__(settings, name, value)


def test_jwt_and_api_key_auth_modes() -> None:
    client, engine = _client()
    original = (
        settings.auth_mode,
        settings.jwt_secret,
        settings.jwt_issuer,
        settings.jwt_audience,
        settings.api_keys,
    )
    try:
        object.__setattr__(settings, "auth_mode", "jwt")
        object.__setattr__(settings, "jwt_secret", "test-secret")
        object.__setattr__(settings, "jwt_issuer", "ei-test")
        object.__setattr__(settings, "jwt_audience", "ei-api")
        token = _jwt("org-a", "APPROVER", "alice", "test-secret")
        assert (
            client.get("/v1/context", headers={"Authorization": f"Bearer {token}"}).status_code
            == 200
        )
        assert client.get("/v1/context", headers={"X-Organization-Id": "org-a"}).status_code == 403
        object.__setattr__(
            settings,
            "api_keys",
            json.dumps({"key-123": {"organization_id": "org-a", "role": "VIEWER", "actor": "svc"}}),
        )
        assert client.get("/v1/context", headers={"X-API-Key": "key-123"}).status_code == 200
    finally:
        for name, value in zip(
            ("auth_mode", "jwt_secret", "jwt_issuer", "jwt_audience", "api_keys"),
            original,
            strict=True,
        ):
            object.__setattr__(settings, name, value)
        app.dependency_overrides.clear()
        engine.dispose()
