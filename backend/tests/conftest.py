"""Shared test fixtures: isolated SQLite DB and fixture repository roots."""

from __future__ import annotations

import logging
from collections.abc import Generator
from io import BytesIO
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.db.models  # noqa: F401
from app.db.base import Base
from app.db.models.workflow import Analysis
from app.workflows.policy_ingestion import load_policy_fixture

logging.disable(logging.CRITICAL)

FIXTURES = (Path(__file__).resolve().parents[2] / "fixtures").resolve()
STAGE3_ROOT = FIXTURES / "stage3_ecs_alb_rds"
RDS_SLICE_ROOT = FIXTURES / "rds_slice"
AWS_CASES = sorted((FIXTURES / "aws_cases").glob("aws*.tf"))


@pytest.fixture
def db() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def load_stage3_policies(db: Session, root: Path = STAGE3_ROOT, *, org: str = "org-test") -> None:
    load_policy_fixture(
        db,
        organization_id=org,
        key="ORG-BASELINE",
        name="Org Baseline",
        version="v1.0",
        requirements_path=root / "policies" / "org_baseline.json",
        scope_type="ORG",
    )
    load_policy_fixture(
        db,
        organization_id=org,
        key="PROJECT-ADDON",
        name="Project Addon",
        version="v1.0",
        requirements_path=root / "policies" / "project_addon.json",
        scope_type="PROJECT",
        scope_id="stage3-project",
    )


def make_test_pdf(lines: list[str] | None = None) -> bytes:
    """Build a minimal valid single-page PDF containing extractable text."""
    lines = lines or [
        "NETWORK ACCESS (MUST)",
        "Production databases MUST NOT contain 0.0.0.0/0 ingress.",
    ]
    content = "BT /F1 12 Tf 72 720 Td "
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx:
            content += "0 -20 Td "
        content += f"({escaped}) Tj "
    content += "ET"
    body = b"%PDF-1.4\n"
    offsets = [0]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}\nendstream".encode(
            "latin-1"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for num, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{num} 0 obj\n".encode("latin-1") + obj + b"\nendobj\n"
    xref_start = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1")
    for off in offsets[1:]:
        body += f"{off:010d} 00000 n \n".encode("latin-1")
    body += (
        f"trailer\n<< /Root 1 0 R /Size {len(objects) + 1} >>\nstartxref\n{xref_start}\n%%EOF\n"
    ).encode("latin-1")
    return body


def make_test_docx(lines: list[str] | None = None) -> bytes:
    """Build a valid DOCX with a heading, paragraph and table."""
    from docx import Document

    lines = lines or [
        "NETWORK ACCESS (MUST)",
        "Production databases MUST NOT contain 0.0.0.0/0 ingress.",
    ]
    doc = Document()
    doc.add_heading(lines[0], level=1)
    doc.add_paragraph(lines[1])
    for text in lines[2:]:
        doc.add_paragraph(text)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Clause"
    table.cell(0, 1).text = "Requirement"
    table.cell(1, 0).text = "NET-DB-INGRESS"
    table.cell(1, 1).text = "No public database ingress"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def sample_requirement(
    requirement_id: str = "ORG-NET-01",
    policy_version_id: str = "ORG-BASELINE-v2.0",
    document_id: str | None = None,
) -> dict:
    return {
        "requirement_id": requirement_id,
        "policy_version_id": policy_version_id,
        "title": "Production RDS security groups deny public ingress",
        "description": "No database ingress from 0.0.0.0/0 or ::/0.",
        "category": "network_security",
        "subject_selector": {"resource_type": "aws_security_group_rule"},
        "condition": {
            "attribute": "cidr_blocks",
            "operator": "NOT_IN",
            "expected_value": ["0.0.0.0/0", "::/0"],
        },
        "evaluation_method": "DETERMINISTIC",
        "severity": "CRITICAL",
        "enforcement": "BLOCK",
        "evidence_requirements": ["terraform_attribute"],
        "source_provenance": {"document_id": document_id, "section": "NET-DB-INGRESS"},
        "evaluator": {"id": "graph-no-unrestricted-ingress", "version": "1.0.0"},
        "remediation_guidance": "Use source_security_group_id.",
    }


def create_analysis(
    db: Session,
    root: Path,
    *,
    org: str = "org-test",
    project: str = "stage3-project",
) -> Analysis:
    analysis = Analysis(
        organization_id=org,
        project_id=project,
        environment_id="production",
        analysis_mode="SOURCE_STATIC",
        status="QUEUED",
        claim_envelope={"scope": {"snapshot_root": str(root)}},
    )
    db.add(analysis)
    db.flush()
    return analysis
