"""Engine/session setup with PostgreSQL Row-Level Security tenant enforcement (§11.1)."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.shared.security.context import require_context


def make_engine(url: str | None = None) -> Engine:
    """Create a SQLAlchemy engine for the configured database URL.

    Purpose: Builds the engine with pool pre-ping and SQLite thread support for FastAPI
             and worker processes.
    Use case: API startup connects to the PostgreSQL container; tests build an in-memory
              SQLite engine.
    Tables: none (pure helper)
    """
    db_url = url or settings.database_url
    kwargs: dict[str, object] = {"pool_pre_ping": True, "future": True}
    if db_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(db_url, **kwargs)


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def bind_tenant(db: Session, *, organization_id: str | None = None) -> None:
    """Set RLS org variable on PostgreSQL; no-op on other dialects.

    Purpose: Sets the transaction-local app.current_org_id setting so every FORCE ROW
             LEVEL SECURITY policy filters by tenant; no-op on SQLite.
    Use case: Middleware and scoped dependencies bind demo-org before querying plan or
              document rows so other tenants are invisible.
    Tables: none (pure helper)
    """
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return
    org = organization_id or require_context().organization_id
    db.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {"org": org})


def get_db() -> Generator[Session, None, None]:
    """Yield a request-scoped database session and close it afterwards.

    Purpose: FastAPI dependency that opens a SessionLocal session, binds the current
             request tenant for RLS, and always closes it.
    Use case: Each public/internal API request receives a session bound to the
              authenticated organization.
    Tables: none (pure helper)
    """
    db = SessionLocal()
    try:
        bind_tenant(db)
        yield db
    finally:
        db.close()
