"""Publish and check versioned JSON Schemas from typed contracts (§10)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.shared.contracts import (
    AIContextSnapshot,
    AnalysisMetadata,
    ClaimEnvelope,
    Coverage,
    Evidence,
    Finding,
    InfrastructureSnapshot,
    PolicyEvaluation,
    PolicyRequirement,
    PolicySnapshot,
    ReasoningResult,
    RecommendationAnchor,
    RecommendationDecision,
    Relationship,
    Resource,
    ResourceAttribute,
    ValidationReport,
    ValidationResult,
)

CONTRACTS: dict[str, type[BaseModel]] = {
    "AnalysisMetadata": AnalysisMetadata,
    "ClaimEnvelope": ClaimEnvelope,
    "Resource": Resource,
    "ResourceAttribute": ResourceAttribute,
    "Relationship": Relationship,
    "Finding": Finding,
    "Evidence": Evidence,
    "Coverage": Coverage,
    "ValidationReport": ValidationReport,
    "InfrastructureSnapshot": InfrastructureSnapshot,
    "PolicyRequirement": PolicyRequirement,
    "PolicySnapshot": PolicySnapshot,
    "PolicyEvaluation": PolicyEvaluation,
    "AIContextSnapshot": AIContextSnapshot,
    "ReasoningResult": ReasoningResult,
    "RecommendationDecision": RecommendationDecision,
    "RecommendationAnchor": RecommendationAnchor,
    "ValidationResult": ValidationResult,
}


def build_schemas() -> dict[str, dict[str, Any]]:
    """Build JSON Schemas for every exported contract model.

    Purpose: Collects model_json_schema() for each model in the CONTRACTS registry so
             contract schemas can be published.
    Use case: `python -m app.shared.contracts.export_schemas` regenerates
              docs/contracts/*.schema.json for CLI, extension and API consumers.
    Tables: none (pure helper)
    """
    return {name: model.model_json_schema() for name, model in CONTRACTS.items()}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point that writes or verifies schema files.

    Purpose: Writes each contract schema to its output directory, or with --check verifies
             existing files match and returns non-zero on drift.
    Use case: CI runs export_schemas --check and fails the build if a contract changed
              without regenerating docs/contracts.
    Tables: none (pure helper)
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="docs/contracts")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    out = Path(args.out)
    schemas = build_schemas()
    if args.check:
        missing = [name for name in schemas if not (out / f"{name}.schema.json").is_file()]
        if missing:
            print("Missing published schemas:", ", ".join(missing))
            return 1
        for name, schema in schemas.items():
            published = json.loads((out / f"{name}.schema.json").read_text(encoding="utf-8"))
            if published != schema:
                print(f"Schema drift in {name}; run export without --check")
                return 1
        print(f"OK: {len(schemas)} contract schemas match")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    for name, schema in schemas.items():
        (out / f"{name}.schema.json").write_text(
            json.dumps(schema, indent=2, sort_keys=True), encoding="utf-8"
        )
    print(f"Exported {len(schemas)} schemas to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
