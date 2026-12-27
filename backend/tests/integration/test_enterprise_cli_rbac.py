"""Enterprise CLI bootstrap, org-domain policy auto-selection and scoped RBAC."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import config as app_config
from app.db.base import Base
from app.db.models.tenancy import Organization, OrganizationDomain
from app.db.session import get_db
from app.main import app
from tests.conftest import load_stage3_policies


def _client(monkeypatch) -> TestClient:
    from dataclasses import replace

    monkeypatch.setattr(
        app_config,
        "settings",
        replace(
            app_config.settings,
            runtime_profile="local",
            auth_mode="jwt",
            interactive_context_required=True,
            enterprise_rbac_enabled=True,
        ),
    )
    for module in ("app.shared.security.auth", "app.api.public.v1.cli", "app.main"):
        monkeypatch.setattr(module + ".settings", app_config.settings, raising=False)
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    db = session
    org = Organization(key="godigital", name="GoDigitalTC")
    db.add(org)
    db.flush()
    db.add(
        OrganizationDomain(
            organization_id=org.id,
            domain="godigitaltc.com",
            is_verified=True,
            verification_method="ADMIN_SEED",
            created_by="test",
        )
    )
    db.commit()
    load_stage3_policies(db, org="godigital")
    from app.db.models.tenancy import BusinessUnit, Environment, Project, Repository, TerraformRoot

    bu = BusinessUnit(organization_id=org.key, key="demo-platform", name="Platform")
    db.add(bu)
    db.flush()
    project = Project(
        organization_id=org.key, key="stage3-project", name="Stage3", business_unit_id=bu.id
    )
    db.add(project)
    db.flush()
    env = Environment(
        organization_id=org.key,
        project_id=project.id,
        key="production",
        account_ids=["111122223333"],
        regions=["us-east-1"],
    )
    db.add(env)
    db.flush()
    repo = Repository(
        organization_id=org.key, project_id=project.id, key="demo-infra", provider="local"
    )
    db.add(repo)
    db.flush()
    db.add(
        TerraformRoot(
            organization_id=org.id,
            repository_id=repo.id,
            root_path="stage3_ecs_alb_rds",
            workspace="default",
            environment_id=env.id,
            mapped=True,
        )
    )
    db.commit()

    def override_get_db():
        yield db

    import app.main as main_module

    monkeypatch.setattr(
        main_module,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return client


def test_email_domain_discovers_org_and_auto_selects_policy(monkeypatch):
    client = _client(monkeypatch)
    disc = client.post(
        "/v1/cli/bootstrap/discover", json={"email": "harshal.solanki@godigitaltc.com"}
    )
    assert disc.status_code == 200
    body = disc.json()
    assert body["discovery_status"] == "ORG_DISCOVERED"
    assert body["organization"]["name"] == "GoDigitalTC"
    assert body["default_org_policy"]["policy_key"] == "ORG-BASELINE"

    login = client.post(
        "/v1/cli/auth/demo", json={"email": "harshal.solanki@godigitaltc.com", "role": "ORG_ADMIN"}
    )
    assert login.status_code == 200
    token = login.json()["session_token"]
    assert token.startswith("ei_sess_")
    headers = {"Authorization": f"Bearer {token}"}

    # Domain intelligence blocked before context selection
    blocked = client.post(
        "/v1/analyses",
        json={"project_id": "stage3-project", "organization_id": "godigital"},
        headers=headers,
    )
    assert blocked.status_code == 409
    assert blocked.json()["error_code"] == "CLI_CONTEXT_REQUIRED"

    options = client.get("/v1/cli/context/options", headers=headers)
    assert options.status_code == 200
    assert options.json()["projects"][0]["key"] == "stage3-project"
    assert options.json()["default_org_policy"]["policy_version_id"]

    selected = client.post(
        "/v1/cli/context/select",
        json={"organization_key": "godigital", "project_key": "stage3-project"},
        headers=headers,
    )
    assert selected.status_code == 200
    assert selected.json()["effective_policy"]["org"]["selection_source"] == "AUTO_ORG_DOMAIN"
    assert selected.json()["missing"] == []

    assert (
        client.get("/v1/cli/context", headers=headers).json()["selected_policy_refs"]["org"][
            "policy_key"
        ]
        == "ORG-BASELINE"
    )


def test_scoped_roles_deny_above_scope_policy_assignment(monkeypatch):
    client = _client(monkeypatch)
    lead = client.post(
        "/v1/cli/auth/demo",
        json={
            "email": "lead@godigitaltc.com",
            "role": "PROJECT_LEAD",
            "project_key": "stage3-project",
        },
    ).json()["session_token"]
    lead_headers = {"Authorization": f"Bearer {lead}"}
    # Project lead may assign within own project
    own = client.put(
        "/v1/cli/policy-assignments",
        json={
            "organization_key": "godigital",
            "scope_type": "PROJECT",
            "scope_key": "stage3-project",
            "policy_key": "PROJECT-ADDON",
            "version": "v1.0",
        },
        headers=lead_headers,
    )
    assert own.status_code == 200
    # Project lead may not assign at org level
    denied = client.put(
        "/v1/cli/policy-assignments",
        json={
            "organization_key": "godigital",
            "scope_type": "ORG",
            "scope_key": "godigital",
            "policy_key": "ORG-BASELINE",
            "version": "v1.0",
        },
        headers=lead_headers,
    )
    assert denied.status_code == 403

    admin = client.post(
        "/v1/cli/auth/demo", json={"email": "admin@godigitaltc.com", "role": "ORG_ADMIN"}
    ).json()["session_token"]
    allowed = client.put(
        "/v1/cli/policy-assignments",
        json={
            "organization_key": "godigital",
            "scope_type": "ORG",
            "scope_key": "godigital",
            "policy_key": "ORG-BASELINE",
            "version": "v1.0",
        },
        headers={"Authorization": f"Bearer {admin}"},
    )
    assert allowed.status_code == 200


def test_repeated_context_selection_and_unknown_domain(monkeypatch):
    client = _client(monkeypatch)
    unknown = client.post("/v1/cli/bootstrap/discover", json={"email": "dev@unconfigured.example"})
    assert unknown.status_code == 200
    assert unknown.json()["discovery_status"] == "ORG_NOT_CONFIGURED"
    assert unknown.json()["default_org_policy"] is None

    token = client.post(
        "/v1/cli/auth/demo",
        json={"email": "harshal.solanki@godigitaltc.com", "role": "ORG_ADMIN"},
    ).json()["session_token"]
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "organization_key": "godigital",
        "business_unit_key": "demo-platform",
        "project_key": "stage3-project",
        "environment_key": "production",
        "repository_key": "demo-infra",
        "workspace_fingerprint": "abc123",
    }
    assert client.post("/v1/cli/context/select", json=payload, headers=headers).status_code == 200
    # A second selection must succeed with a project-scoped session (key-based scope).
    second = client.post(
        "/v1/cli/context/select",
        json=payload
        | {"policy_selection": {"project": {"policy_key": "PROJECT-ADDON", "version": "v1.0"}}},
        headers=headers,
    )
    assert second.status_code == 200
    assert second.json()["effective_policy"]["project"]["selection_source"] == "USER_SELECTED"
    catalog = client.get(
        "/v1/cli/policies/catalog",
        params={
            "organization_key": "godigital",
            "scope_type": "PROJECT",
            "scope_key": "stage3-project",
        },
        headers=headers,
    )
    assert catalog.status_code == 200
    assert all(
        v["status"] == "APPROVED"
        for item in catalog.json()["items"]
        for v in item["approved_versions"]
    )
