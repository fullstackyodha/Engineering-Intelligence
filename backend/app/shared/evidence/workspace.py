"""Deterministic workspace fingerprint and explicit scope mapping (§20.2.5, ADR-047)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.tenancy import BusinessUnit, Environment, Project, Repository, TerraformRoot
from app.shared.errors import ConflictError

TF_SUFFIXES = (".tf", ".tfvars", ".tf.json")


def compute_workspace_fingerprint(root: Path) -> str:
    """Content-addressed fingerprint of Terraform files in a workspace snapshot.

    Purpose: Hashes sorted relative paths and per-file SHA-256 digests of
             .tf/.tfvars/.tf.json files to produce a content-addressed workspace identity.
    Use case: The seeded stage3 project workspace produces fingerprint
              1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8 used to
              bind CLI sessions and anchors.
    Tables: none (pure helper)
    """
    digest = hashlib.sha256()
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name.endswith(TF_SUFFIXES))
    for path in files:
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def resolve_scope_mapping(
    db: Session,
    *,
    organization_id: str,
    project_id: str,
    environment_id: str | None = None,
    repository_id: str | None = None,
    root_path: str | None = None,
) -> dict[str, str | bool | None]:
    """Resolve org/BU/project/env/root mapping explicitly; never by name similarity.

    Purpose: Looks up the project and its BU key, verifies the environment belongs to the
             project organization and that the repository root is mapped, returning
             mapping flags and correlation_allowed without guessing by name.
    Use case: Creating an analysis for demo-org/stage3-project/production records
              project_id, business_unit_id and whether live correlation is permitted.
    Tables: business_units, environments, projects, repositories, terraform_roots
    """
    project = db.execute(
        select(Project).where(Project.organization_id == organization_id, Project.key == project_id)
    ).scalar_one_or_none()
    business_unit_id: str | None = None
    if project is not None and project.business_unit_id:
        bu = db.execute(
            select(BusinessUnit).where(BusinessUnit.id == project.business_unit_id)
        ).scalar_one_or_none()
        business_unit_id = bu.key if bu else None
    env_mapped = False
    if environment_id:
        env = db.execute(
            select(Environment).where(
                Environment.organization_id == organization_id,
                Environment.project_id == (project.id if project else None),
                Environment.key == environment_id,
            )
        ).scalar_one_or_none()
        env_mapped = env is not None
    root_mapped = False
    if repository_id and root_path:
        repo = db.execute(
            select(Repository).where(
                Repository.organization_id == organization_id, Repository.key == repository_id
            )
        ).scalar_one_or_none()
        if repo is not None:
            tf_root = db.execute(
                select(TerraformRoot).where(
                    TerraformRoot.repository_id == repo.id, TerraformRoot.root_path == root_path
                )
            ).scalar_one_or_none()
            root_mapped = bool(tf_root and tf_root.mapped)
    return {
        "organization_id": organization_id,
        "business_unit_id": business_unit_id,
        "project_id": project_id,
        "environment_id": environment_id,
        "environment_mapped": env_mapped,
        "repository_id": repository_id,
        "root_mapped": root_mapped,
        "correlation_allowed": bool(env_mapped and (root_mapped or root_path is None)),
    }


def assert_mapping_for_correlation(mapping: dict[str, str | bool | None]) -> None:
    """Block live correlation when explicit mappings are incomplete.

    Purpose: Allows SOURCE_STATIC unconditionally but raises ConflictError for
             RESOLVED_CONFIG/LIVE_CLOUD modes when correlation_allowed is false.
    Use case: A LIVE_CLOUD analysis for an unmapped environment is rejected with 409
              before any AWS collector call.
    Tables: none (pure helper)
    """
    if mapping.get("analysis_mode") in (None, "SOURCE_STATIC"):
        return
    if not mapping.get("correlation_allowed"):
        raise ConflictError(
            "Explicit repository/root/environment/account mapping is required before correlation"
        )
