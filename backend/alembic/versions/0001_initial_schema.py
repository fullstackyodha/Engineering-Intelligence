"""Single initial schema: all tables, tenant RLS, immutable/append-only triggers, indexes.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-26

Fresh-database migration. Start from an empty Postgres database (restart/recreate the
DB volume) whenever the model set changes; no chained migrations are maintained.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text

from app.db.base import Base
import app.db.models  # noqa: F401 - register all tables

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

IMMUTABLE_TABLES = (
    "ai_context_snapshots",
    "approval_decisions",
    "authorized_executions",
    "decision_packages",
    "policy_assignment_selections",
    "policy_snapshots",
    "policy_versions",
    "recommendation_anchors",
    "repository_snapshots",
)
APPEND_ONLY_TABLES = (
    "ai_claims",
    "audit_logs",
    "evidence",
    "finding_occurrences",
    "policy_documents",
    "policy_requirements",
    "remediation_patches",
    "validation_results",
)
EXTRA_INDEXES = (
    ("ix_anchors_workspace", "recommendation_anchors (workspace_fingerprint)"),
    ("ix_stage_next_retry", "stage_executions (status, next_retry_at)"),
    ("ix_org_domains_domain_verified", "organization_domains (domain, is_verified)"),
    ("ix_cli_sessions_org_actor", "cli_sessions (organization_id, actor)"),
    ("ix_memberships_scope", "memberships (organization_id, scope_type, scope_id)"),
)


def _tenant_tables() -> list[str]:
    return sorted(t.name for t in Base.metadata.sorted_tables if "organization_id" in t.columns)


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind)
    if bind.dialect.name != "postgresql":
        return

    for table in _tenant_tables():
        op.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        op.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        op.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
        op.execute(text(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (organization_id = current_setting('app.current_org_id', true)) "
            "WITH CHECK (organization_id = current_setting('app.current_org_id', true))"
        ))

    op.execute(text("""
        CREATE OR REPLACE FUNCTION ei_enforce_immutable() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND (to_jsonb(OLD)->>'status') = 'DRAFT'
               AND (to_jsonb(NEW)->>'status') = 'APPROVED' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'immutable artifact in % cannot be modified or deleted', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
    """))
    op.execute(text("""
        CREATE OR REPLACE FUNCTION ei_enforce_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'append-only artifact in % cannot be modified or deleted', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
    """))
    for table in IMMUTABLE_TABLES:
        op.execute(text(f"DROP TRIGGER IF EXISTS trg_immutable_{table} ON {table}"))
        op.execute(text(
            f"CREATE TRIGGER trg_immutable_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW WHEN (OLD.immutable = true) "
            "EXECUTE FUNCTION ei_enforce_immutable()"
        ))
    for table in APPEND_ONLY_TABLES:
        op.execute(text(f"DROP TRIGGER IF EXISTS trg_append_only_{table} ON {table}"))
        op.execute(text(
            f"CREATE TRIGGER trg_append_only_{table} BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION ei_enforce_append_only()"
        ))

    op.execute(text(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_membership_scope_role "
        "ON memberships (organization_id, actor, scope_type, scope_id, role)"
    ))
    for name, definition in EXTRA_INDEXES:
        op.execute(text(f"CREATE INDEX IF NOT EXISTS {name} ON {definition}"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in APPEND_ONLY_TABLES:
            op.execute(text(f"DROP TRIGGER IF EXISTS trg_append_only_{table} ON {table}"))
        for table in IMMUTABLE_TABLES:
            op.execute(text(f"DROP TRIGGER IF EXISTS trg_immutable_{table} ON {table}"))
        op.execute(text("DROP FUNCTION IF EXISTS ei_enforce_append_only()"))
        op.execute(text("DROP FUNCTION IF EXISTS ei_enforce_immutable()"))
        for table in _tenant_tables():
            op.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
            op.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
    Base.metadata.drop_all(bind)
