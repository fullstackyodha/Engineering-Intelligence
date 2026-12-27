"""Static Terraform HCL parsing and normalization (§4.4, §20.2.4).

Unresolved expressions and variables remain UNKNOWN or INFERRED; values are never guessed.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import hcl2

from app.shared.contracts.infrastructure import (
    Coverage,
    CoverageStatus,
    Resource,
    ResourceAttribute,
    ValidationReport,
    ValueStatus,
)
from app.shared.security.redaction import redact_value
from app.shared.versioning import sha256_canonical

_REF_RE = re.compile(r"^(var|local|module|data)\.|^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,}$")
_INTERP_RE = re.compile(r"\$\{[^}]*\}")
_AWS_REF_ONLY_RE = re.compile(r"^(?:data\.)?aws_[a-z0-9_]+\.[A-Za-z0-9_.-]+$")
_AWS_REF_IN_INTERP_RE = re.compile(r"\$\{[^}]*(?:data\.)?aws_[a-z0-9_]+\.[A-Za-z0-9_.-]+[^}]*\}")


def unquote(value: Any) -> Any:
    """Normalize python-hcl2 string quoting while preserving expressions.

    Purpose: Decodes double-quoted HCL string wrapping while preserving interpolation
             expressions and stripping __is_block__ markers across lists and dicts.
    Use case: Parsed attributes such as cidr_blocks = ["0.0.0.0/0"] are stored without
              python-hcl2's extra quotes.
    Tables: none (pure helper)
    """
    if isinstance(value, str):
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            inner = value[1:-1]
            try:
                return json.loads('"' + inner.replace("\\", "\\\\").replace('"', '\\"') + '"')
            except json.JSONDecodeError:
                return inner
        return value
    if isinstance(value, list):
        return [unquote(v) for v in value]
    if isinstance(value, dict):
        return {unquote(k): unquote(v) for k, v in value.items() if k != "__is_block__"}
    return value


def is_expression(value: Any) -> bool:
    """Detect HCL interpolations or references in a value.

    Purpose: Returns true when a string contains ${...} interpolation or a bare
             variable/reference token, searching nested lists and dicts.
    Use case: var.db_port or aws_subnet.private.id is marked INFERRED/EXPRESSION rather
              than a literal value.
    Tables: none (pure helper)
    """
    if isinstance(value, str):
        return bool(_INTERP_RE.search(value) or _REF_RE.match(value))
    if isinstance(value, list):
        return any(is_expression(v) for v in value)
    if isinstance(value, dict):
        return any(is_expression(v) for v in value.values())
    return False


def flatten_block(block: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten a nested HCL block into dotted attribute paths.

    Purpose: Recursively converts block lists/dicts into flat path-to-value entries (for
             example ingress.0.cidr_blocks) used as resource attribute keys.
    Use case: Inline ingress blocks in aws_security_group become addressable
              ingress.N.cidr_blocks attributes for evaluation.
    Tables: none (pure helper)
    """
    out: dict[str, Any] = {}
    for key, value in block.items():
        if key == "__is_block__":
            continue
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            for idx, item in enumerate(value):
                out.update(flatten_block(item, f"{path}.{idx}"))
        elif isinstance(value, dict):
            out.update(flatten_block(value, path))
        else:
            out[path] = unquote(value)
    return out


@dataclass
class ParsedSnapshot:
    resources: list[Resource] = field(default_factory=list)
    coverage: list[Coverage] = field(default_factory=list)
    validation_report: ValidationReport = field(default_factory=ValidationReport)
    variables: dict[str, Any] = field(default_factory=dict)
    modules: list[dict[str, Any]] = field(default_factory=list)
    provider_versions: dict[str, str] = field(default_factory=dict)
    file_lines: dict[str, list[str]] = field(default_factory=dict)


def _is_declared_aws_reference(value: Any) -> bool:
    """True for declared references to AWS resources (value never guessed).

    Purpose: Recognizes strings or lists of strings that are declared aws_* references or
             data sources, never guessing unknown values.
    Use case: source_security_group_id = aws_security_group.ecs_tasks.id is classified as
              INFERRED with its declared expression preserved.
    Tables: none (pure helper)
    """
    if isinstance(value, str):
        return bool(
            _AWS_REF_ONLY_RE.match(value)
            or (_AWS_REF_IN_INTERP_RE.search(value) and "jsonencode" not in value)
        )
    if isinstance(value, list):
        return bool(value) and all(
            isinstance(v, str)
            and (
                _AWS_REF_ONLY_RE.match(v)
                or (_AWS_REF_IN_INTERP_RE.search(v) and "jsonencode" not in v)
            )
            for v in value
        )
    return False


def _status_for(value: Any, variables: dict[str, Any]) -> tuple[ValueStatus, Any, str | None]:
    """Return (status, effective_value, expression).

    Purpose: Returns (ValueStatus, effective value, expression): redacts secrets to
             SENSITIVE, resolves var defaults to DEFAULTED, declared AWS references to
             INFERRED, other expressions to UNKNOWN and literals to DECLARED.
    Use case: var.cidr with a default resolves to DEFAULTED while an unresolved module
              output stays UNKNOWN so coverage records a gap.
    Tables: none (pure helper)
    """
    cleaned, redacted = redact_value(value)
    if redacted:
        return ValueStatus.SENSITIVE, "[REDACTED]", None
    if isinstance(value, str) and value.startswith("var."):
        name = value[4:]
        if name in variables and "default" in variables[name]:
            return ValueStatus.DEFAULTED, variables[name]["default"], value
    if _is_declared_aws_reference(value):
        # Preserve the declared reference expression so the typed graph can derive
        # edges; the resolved runtime attribute value remains unknown.
        return ValueStatus.INFERRED, cleaned, str(cleaned)
    if is_expression(value):
        expr = value if isinstance(value, str) else None
        return ValueStatus.UNKNOWN, None, expr or sha256_canonical(value)[:16]
    return ValueStatus.DECLARED, cleaned, None


def _parse_document(text: str, filename: str, parsed: ParsedSnapshot, module_path: str) -> None:
    """Parse one .tf file into resources, attributes, modules and evidence.

    Purpose: Runs python-hcl2, records parse errors and parse coverage explicitly,
             converts resource/data/module/variable/output blocks into Resource and
             Evidence entries with source lines, flattened typed attributes and redaction,
             and recurses into local modules.
    Use case: rds.tf produces the aws_security_group_rule resource at line 46 with its
              cidr_blocks attribute and evidence locator.
    Tables: none (pure helper)
    """
    try:
        doc = hcl2.load(io.StringIO(text))
    except Exception as exc:  # parser failures must be explicit coverage, not silent
        parsed.validation_report.parse_errors.append(f"{filename}: {type(exc).__name__}: {exc}")
        parsed.coverage.append(
            Coverage(
                scope=filename,
                capability="hcl_parse",
                status=CoverageStatus.UNSUPPORTED,
                reason=str(exc),
            )
        )
        return
    parsed.coverage.append(
        Coverage(scope=filename, capability="hcl_parse", status=CoverageStatus.ASSESSED)
    )
    parsed.file_lines[filename] = text.splitlines()

    for raw in doc.get("variable", []):
        for name, body in unquote(raw).items():
            parsed.variables[str(name)] = body if isinstance(body, dict) else {}

    for raw in doc.get("locals", []):
        for name, value in unquote(raw).items():
            parsed.variables[f"local.{name}"] = {"default": value}

    for raw in doc.get("terraform", []):
        for key, val in unquote(raw).items():
            if key == "required_providers" and isinstance(val, dict):
                for prov, spec in val.items():
                    if isinstance(spec, dict) and spec.get("version"):
                        parsed.provider_versions[str(prov)] = str(spec["version"])

    for raw in doc.get("provider", []):
        for prov_name, body in unquote(raw).items():
            if isinstance(body, dict) and body.get("alias"):
                parsed.provider_versions[f"{prov_name}.{body['alias']}"] = str(
                    body.get("region", "default")
                )

    for raw in doc.get("module", []):
        for mod_name, body in unquote(raw).items():
            parsed.modules.append(
                {
                    "module_path": f"{module_path}.module.{mod_name}"
                    if module_path != "root"
                    else f"module.{mod_name}",
                    "source": body.get("source"),
                    "version": body.get("version"),
                    "resolution_status": "UNRESOLVED",
                }
            )

    for kind, prefix in (("resource", ""), ("data", "data.")):
        for entry in doc.get(kind, []):
            if not isinstance(entry, dict):
                continue
            for type_key, names in entry.items():
                rtype = unquote(type_key)
                if not isinstance(names, dict):
                    continue
                for name_key, body in names.items():
                    rname = unquote(name_key)
                    address = f"{prefix}{rtype}.{rname}"
                    attrs: dict[str, ResourceAttribute] = {}
                    for path, raw_value in flatten_block(body).items():
                        status, effective, expr = _status_for(raw_value, parsed.variables)
                        provenance = f"{filename}:{path}"
                        if status == ValueStatus.UNKNOWN:
                            parsed.coverage.append(
                                Coverage(
                                    scope=address,
                                    capability=f"attribute:{path}",
                                    status=CoverageStatus.UNKNOWN,
                                    reason=f"Unresolved expression at {provenance}",
                                )
                            )
                        attrs[path] = ResourceAttribute(
                            attribute_path=path,
                            value=effective,
                            value_status=status,
                            expression=expr,
                            provenance=provenance,
                            sensitivity="sensitive"
                            if status == ValueStatus.SENSITIVE
                            else "public",
                        )
                    parsed.resources.append(
                        Resource(
                            resource_id=address,
                            terraform_address=address,
                            resource_type=rtype,
                            module_path=module_path,
                            source_file=filename,
                            source_line_range=[1, len(parsed.file_lines.get(filename, []))],
                            classification="data_source" if kind == "data" else "resource",
                            attributes=attrs,
                        )
                    )


def parse_repository(root: Path, manifest: list[dict[str, object]]) -> ParsedSnapshot:
    """Parse all Terraform files in a snapshot and build the graph.

    Purpose: Iterates manifest .tf files in sorted order through _parse_document, records
             coverage and module resolution outcomes, builds relationships with
             build_graph and returns a ParsedSnapshot with resources, evidence,
             relationships, validation report and coverage.
    Use case: The infrastructure_scan stage parses the seeded stage3 workspace into the
              normalized snapshot used for scanning and policy evaluation.
    Tables: none (pure helper)
    """
    parsed = ParsedSnapshot()
    tf_files = [str(m["path"]) for m in manifest if str(m["path"]).endswith(".tf")]
    for rel in sorted(tf_files):
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        _parse_document(text, rel, parsed, "root")
    if not tf_files:
        parsed.validation_report.parse_errors.append("No .tf files found in snapshot")
        parsed.coverage.append(
            Coverage(
                scope="repository",
                capability="hcl_parse",
                status=CoverageStatus.NOT_ASSESSED,
                reason="No .tf files",
            )
        )
    for mod in parsed.modules:
        src = mod.get("source")
        if isinstance(src, str) and src.startswith("./"):
            candidate = root / src.lstrip("./")
            if candidate.is_dir():
                for sub in sorted(candidate.glob("*.tf")):
                    rel = sub.relative_to(root).as_posix()
                    _parse_document(
                        sub.read_text(encoding="utf-8", errors="replace"),
                        rel,
                        parsed,
                        str(mod["module_path"]),
                    )
                mod["resolution_status"] = "RESOLVED"
                continue
        parsed.coverage.append(
            Coverage(
                scope=str(mod["module_path"]),
                capability="module_resolution",
                status=CoverageStatus.UNSUPPORTED,
                reason=f"Module source '{src}' not resolved in SOURCE_STATIC mode",
            )
        )
        parsed.validation_report.unresolved_dependencies.append(str(mod["module_path"]))
    return parsed
