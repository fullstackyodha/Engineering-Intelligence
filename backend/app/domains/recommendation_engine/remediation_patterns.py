"""Syntax-aware remediation patterns and patch generation (§8.2, §20.3.5).

Patches are generated only from verified graph evidence and validated by re-parsing
the modified HCL; arbitrary string substitution is rejected.
"""

from __future__ import annotations

import difflib
import io
import re
from dataclasses import dataclass
from pathlib import Path

import hcl2

from app.shared.contracts.recommendation import RemediationPatch
from app.shared.errors import InvalidInputError

PATTERN_VERSION = "1.0.0"
_BLOCK_RE = re.compile(r'^\s*resource\s+"(?P<type>[^"]+)"\s+"(?P<name>[^"]+)"\s*\{')
_ASSIGN_RE = re.compile(r"^(?P<indent>\s*)(?P<key>[a-zA-Z0-9_.-]+)\s*=")


@dataclass(frozen=True)
class RemediationPattern:
    pattern_id: str
    version: str
    summary: str
    preconditions: tuple[str, ...]


PATTERNS: dict[str, RemediationPattern] = {
    "sg-restrict-to-app-sg": RemediationPattern(
        pattern_id="sg-restrict-to-app-sg",
        version=PATTERN_VERSION,
        summary="Replace unrestricted CIDR ingress with the application security group reference",
        preconditions=(
            "Graph-proven application security group",
            "Unrestricted ingress CIDR declared",
        ),
    ),
    "sg-restrict-to-private-cidr": RemediationPattern(
        pattern_id="sg-restrict-to-private-cidr",
        version=PATTERN_VERSION,
        summary="Replace unrestricted CIDR ingress with a declared private application CIDR",
        preconditions=(
            "Explicit private CIDR in network design",
            "Conditional on direct CIDR access design",
        ),
    ),
    "rds-disable-public-accessibility": RemediationPattern(
        pattern_id="rds-disable-public-accessibility",
        version=PATTERN_VERSION,
        summary="Set publicly_accessible = false on the RDS instance",
        preconditions=("RDS instance block owned by snapshot",),
    ),
    "rds-enable-storage-encryption": RemediationPattern(
        pattern_id="rds-enable-storage-encryption",
        version=PATTERN_VERSION,
        summary="Set storage_encrypted = true on the RDS instance",
        preconditions=(
            "RDS instance block owned by snapshot",
            "Approved KMS key if required by policy",
        ),
    ),
    "cw-log-retention-explicit": RemediationPattern(
        pattern_id="cw-log-retention-explicit",
        version=PATTERN_VERSION,
        summary="Declare explicit CloudWatch log retention in days",
        preconditions=("Log group block owned by snapshot", "Approved retention period"),
    ),
}


def _strip_comments_and_strings(line: str) -> str:
    """Blank out strings and comments while keeping HCL braces.

    Purpose: Scanner helper that walks characters tracking quotes and comment markers so
             brace counting ignores braces inside strings or comments.
    Use case: locate_block correctly finds the end of a resource block containing a
              description string with braces.
    Tables: none (pure helper)
    """
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
        elif ch == "#" or (ch == "/" and i + 1 < len(line) and line[i + 1] == "/"):
            break
        out.append(ch)
        i += 1
    return "".join(out)


def locate_block(lines: list[str], resource_type: str, resource_name: str) -> tuple[int, int]:
    """Return inclusive 0-based (start, end) line indices of a resource block.

    Purpose: Scans source lines for the resource or data block matching type and name,
             tracks brace depth and returns 0-based start/end indices.
    Use case: The rds.tf aws_security_group_rule block lines 44-52 are located before
              generating replacements.
    Tables: none (pure helper)
    """
    start: int | None = None
    depth = 0
    for idx, raw in enumerate(lines):
        line = _strip_comments_and_strings(raw)
        if start is None:
            match = _BLOCK_RE.match(line)
            if (
                match
                and match.group("type") == resource_type
                and match.group("name") == resource_name
            ):
                start = idx
                depth = line.count("{") - line.count("}")
                if depth == 0:
                    return start, idx
            continue
        depth += line.count("{") - line.count("}")
        if depth <= 0:
            return start, idx
    raise InvalidInputError(
        f"Resource block {resource_type}.{resource_name} not found for patch generation"
    )


def assert_hcl_valid(text: str, *, resource_type: str, resource_name: str) -> None:
    """Validate that patched text remains parseable HCL containing the block.

    Purpose: Runs python-hcl2 over the patched file text and checks the target resource
             block still exists, raising InvalidInputError otherwise.
    Use case: A generated replacement that breaks quoting or braces is rejected before a
              patch is attached to the decision package.
    Tables: none (pure helper)
    """
    try:
        doc = hcl2.load(io.StringIO(text))
    except Exception as exc:
        raise InvalidInputError(
            f"Generated patch failed HCL syntax validation: {type(exc).__name__}: {exc}"
        ) from exc

    def _unquote(key: str) -> str:
        return key[1:-1] if len(key) >= 2 and key[0] == key[-1] == '"' else key

    found = any(
        any(
            _unquote(type_key) == resource_type
            and isinstance(names, dict)
            and any(_unquote(name_key) == resource_name for name_key in names)
            for type_key, names in entry.items()
        )
        for entry in doc.get("resource", [])
        if isinstance(entry, dict)
    )
    if not found:
        raise InvalidInputError("Generated patch removed or altered the target resource identity")


def generate_source_patch(
    root: Path,
    *,
    option_id: str,
    source_file: str,
    resource_type: str,
    resource_name: str,
    replacements: dict[str, str | None],
    pattern_id: str,
) -> RemediationPatch:
    """Generate a reviewable, syntax-validated unified diff for one resource block.

    Purpose: Confines the target path to the snapshot root, locates the resource block,
             applies pattern-specific attribute replacements, validates resulting HCL,
             computes before/after ranges and returns a reviewable RemediationPatch with a
             unified diff.
    Use case: The preferred ORG-NET-01 option produces a unified diff replacing
              cidr_blocks = ["0.0.0.0/0"] with source_security_group_id =
              aws_security_group.ecs_tasks.id at rds.tf line 46.
    Tables: none (pure helper)
    """
    path = (root / source_file).resolve()
    root_resolved = root.resolve()
    if not path.is_relative_to(root_resolved):
        raise InvalidInputError("Patch target escapes snapshot root")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    start, end = locate_block(lines, resource_type, resource_name)
    block = lines[start : end + 1]
    assert_hcl_valid(text, resource_type=resource_type, resource_name=resource_name)

    new_block: list[str] = []
    seen_keys: set[str] = set()
    indent = "  "
    insert_at: int | None = None
    for raw in block:
        stripped = _strip_comments_and_strings(raw)
        match = _ASSIGN_RE.match(stripped)
        if match and match.group("key") in replacements:
            key = match.group("key")
            seen_keys.add(key)
            indent = match.group("indent")
            replacement = replacements[key]
            if replacement is None:
                continue
            new_block.append(f"{indent}{replacement}")
            insert_at = len(new_block)
            continue
        new_block.append(raw)
    missing = [k for k, v in replacements.items() if v is not None and k not in seen_keys]
    if missing:
        if insert_at is None:
            insert_at = max(len(new_block) - 1, 0)
        for key in missing:
            new_block.insert(insert_at, f"{indent}{key} = {replacements[key]}")
            insert_at += 1
    if not replacements or all(v is None for v in replacements.values()):
        raise InvalidInputError("Patch has no effective change")

    updated_lines = lines[:start] + new_block + lines[end + 1 :]
    updated_text = "\n".join(updated_lines) + ("\n" if text.endswith("\n") else "")
    assert_hcl_valid(updated_text, resource_type=resource_type, resource_name=resource_name)
    diff = "".join(
        difflib.unified_diff(
            [f"{line}\n" for line in lines],
            [f"{line}\n" for line in updated_lines],
            fromfile=f"a/{source_file}",
            tofile=f"b/{source_file}",
            lineterm="\n",
        )
    )
    return RemediationPatch(
        option_id=option_id,
        source_file=source_file,
        source_range=[start + 1, end + 1],
        before="\n".join(block),
        after="\n".join(new_block),
        unified_diff=diff,
        generated_by=f"deterministic_pattern:{pattern_id}:{PATTERN_VERSION}",
    )
