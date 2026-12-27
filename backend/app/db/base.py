"""Declarative base and portable JSONB column type (PostgreSQL JSONB, SQLite JSON)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, String, TypeDecorator
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def new_id() -> str:
    """Generate a UUID4 string primary key.

    Purpose: Default ID factory for every IDMixin table so identifiers are globally unique
             and tenant-independent without database sequences.
    Use case: Inserting a new Analysis or PolicyDocument row gets a fresh UUID string id
              automatically.
    Tables: none (pure helper)
    """
    return str(uuid.uuid4())


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp.

    Purpose: Single clock helper used by default created_at/updated_at/occurred_at columns
             and append-only records.
    Use case: Creating an audit_logs entry or a policy_snapshots row stamps it with a
              consistent UTC time.
    Tables: none (pure helper)
    """
    return datetime.now(UTC)


class JSONBType(TypeDecorator):
    """JSONB on PostgreSQL; JSON elsewhere for local/dev tests."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        """Select JSONB on PostgreSQL and JSON elsewhere.

        Purpose: Dialect-aware JSON column type so production uses PostgreSQL JSONB
                 indexes while SQLite tests still work.
        Use case: Selecting Analysis.coverage on Postgres uses JSONB while the pytest
                  SQLite database transparently uses plain JSON.
        Tables: none (pure helper)
        """
        if dialect.name == "postgresql":
            return dialect.type_descriptor(postgresql.JSONB())
        return dialect.type_descriptor(JSON())


class Base(DeclarativeBase):
    pass


class IDMixin:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class TenantMixin:
    organization_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
