"""Contract and published JSON Schema consistency (§5, §10)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.shared.contracts import export_schemas
from app.shared.contracts.infrastructure import CoverageStatus, ResourceAttribute, ValueStatus
from app.shared.contracts.policy import Enforcement, PolicyRequirement

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "docs" / "contracts"


def test_published_schemas_match_contracts() -> None:
    schemas = export_schemas.build_schemas()
    for name, schema in schemas.items():
        published = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text(encoding="utf-8"))
        assert published == schema, f"Schema drift in {name}"


def test_contract_enums_are_closed() -> None:
    with pytest.raises(ValidationError):
        ResourceAttribute(attribute_path="x", value=None, value_status="INVENTED")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        PolicyRequirement.model_validate(
            {
                "requirement_id": "X",
                "title": "t",
                "description": "d",
                "enforcement": "SUGGESTED_ONLY",
                "severity": "HIGH",
            }
        )
    assert Enforcement.BLOCK.value == "BLOCK"
    assert CoverageStatus.NOT_ASSESSED.value == "NOT_ASSESSED"
    assert ValueStatus.UNKNOWN.value == "UNKNOWN"
