"""Terminal red/green inline review and per-anchor Accept/Reject decisions."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any, Mapping

from ei.diff import (
    anchor_key,
    compute_inline_diff,
    document_lines,
    normalize_path,
    plan_file_edits,
)

RED = "\x1b[9;31m"  # red + strikethrough
GREEN = "\x1b[1;32m"
RESET = "\x1b[0m"
DECISIONS_VERSION = 1


def decisions_path(repo: Path) -> Path:
    return repo / ".ei" / "review-decisions.json"


def load_decisions(repo: Path, fingerprint: str) -> dict[str, str]:
    """Load decisions for the given fingerprint; a new fingerprint resets state."""
    path = decisions_path(repo)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    if not isinstance(data, dict) or data.get("fingerprint") != fingerprint:
        return {}
    entries = data.get("entries", {})
    if not isinstance(entries, dict):
        return {}
    return {str(k): str(v) for k, v in entries.items() if v in ("accepted", "rejected")}


def save_decisions(repo: Path, fingerprint: str, entries: Mapping[str, str]) -> None:
    path = decisions_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": DECISIONS_VERSION,
        "fingerprint": fingerprint,
        "entries": dict(sorted(entries.items())),
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def clear_decisions(repo: Path) -> None:
    path = decisions_path(repo)
    if path.exists():
        path.unlink()


def ordered_anchors(
    anchors: list[dict[str, Any]],
    *,
    preferred_only: bool = False,
    file_path: str | None = None,
) -> list[dict[str, Any]]:
    result = anchors
    if preferred_only:
        result = [a for a in result if a.get("is_preferred")]
    if file_path:
        target = normalize_path(file_path)
        result = [a for a in result if normalize_path(str(a.get("file_path", ""))) == target]
    return result


def status_counts(
    anchors: list[dict[str, Any]], decisions: Mapping[str, str]
) -> dict[str, int]:
    pending = accepted = rejected = 0
    for anchor in anchors:
        state = decisions.get(anchor_key(anchor))
        if state == "accepted":
            accepted += 1
        elif state == "rejected":
            rejected += 1
        else:
            pending += 1
    return {"pending": pending, "accepted": accepted, "rejected": rejected}


def anchor_header(anchor: Mapping[str, Any]) -> str:
    parts = [
        str(anchor.get("requirement_id", "")),
        f"{anchor.get('policy_scope', '')} {anchor.get('policy_version_id') or ''}".strip(),
        str(anchor.get("plan_action", "")),
    ]
    header = " · ".join(p for p in parts if p)
    if anchor.get("destructive"):
        header += " · DESTRUCTIVE"
    return header


def render_anchor(
    anchor: Mapping[str, Any],
    lines: list[str],
    *,
    color: bool = True,
    style: str = "inline",
) -> list[str]:
    """Render one anchor's red (current) / green (suggested) lines for the terminal."""
    out = [anchor_header(anchor), f"  File: {anchor.get('file_path', '')}:{anchor.get('line_start', '')}"]
    diff = compute_inline_diff(anchor)
    before = _anchor_before_lines(anchor)
    base = max(0, int(anchor.get("line_start", 1)) - 1)

    if style == "unified":
        for line in str(anchor.get("unified_diff", "")).splitlines():
            if line.startswith("+") and not line.startswith("+++"):
                out.append(_paint(f"  {line}", GREEN, "[GREEN] ", color))
            elif line.startswith("-") and not line.startswith("---"):
                out.append(_paint(f"  {line}", RED, "[RED]   ", color))
            else:
                out.append(f"  {line}")
    elif style == "ghost":
        for text in diff.greenLines:
            out.append(_paint(f"  // EI {anchor.get('requirement_id', '')}: {text}", GREEN, "  ", color))
    else:
        red_offsets = set(diff.redOffsets)
        green_after = diff.greenAfterOffset
        for offset, text in enumerate(before):
            line_no = base + offset + 1
            if offset in red_offsets:
                out.append(_paint(f"  {line_no:>4} | - {text}", RED, "  [RED]    ", color))
            else:
                out.append(f"  {line_no:>4} |   {text}")
            if offset == green_after:
                for green in diff.greenLines:
                    out.append(_paint(f"  {line_no:>4} | + {green}", GREEN, "  [GREEN]  ", color))
        if not before:
            for green in diff.greenLines:
                out.append(_paint(f"  {base + 1:>4} | + {green}", GREEN, "  [GREEN]  ", color))

    advisory: list[str] = []
    for key, label in (
        ("assumptions", "Assumption"),
        ("ai_assumptions", "AI assumption (advisory)"),
        ("evidence_gaps", "Evidence gap"),
        ("reviewer_questions", "Reviewer question"),
    ):
        advisory.extend(f"{label}: {v}" for v in (anchor.get(key) or []))
    for ref in (anchor.get("evidence_refs") or [])[:5]:
        advisory.append(f"Evidence: {ref}")
    for item in advisory:
        out.append(f"    {item}")
    out.append(f"  Actions: ei review accept {anchor_key(anchor)} | ei review reject {anchor_key(anchor)}")
    return out


def _anchor_before_lines(anchor: Mapping[str, Any]) -> list[str]:
    from ei.diff import before_lines

    return before_lines(anchor)


def _paint(text: str, ansi: str, plain_prefix: str, color: bool) -> str:
    if color:
        return f"{ansi}{text}{RESET}"
    return plain_prefix + text.lstrip()


def confirm_destructive(anchors: list[Mapping[str, Any]], *, assume_yes: bool = False) -> bool:
    if assume_yes or not any(a.get("destructive") for a in anchors):
        return True
    try:
        answer = input(
            f"EI: {len(anchors)} suggestion(s) are marked destructive. Accept into working tree? [y/N] "
        )
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _resolve_file(repo: Path, rel: str) -> Path:
    candidate = (repo / rel).resolve()
    root = repo.resolve()
    if root not in candidate.parents and candidate != root:
        raise ValueError(f"Anchor path escapes workspace: {rel}")
    return candidate


def apply_anchor_edits(
    repo: Path,
    anchors: list[dict[str, Any]],
    *,
    mode: str = "worktree",
    dry_run: bool = False,
    patch_path: Path | None = None,
    buffer_dir: Path | None = None,
) -> dict[str, Any]:
    """Apply planned exact-match edits for anchors; never commits, pushes or applies Terraform."""
    by_file: dict[str, list[dict[str, Any]]] = {}
    for anchor in anchors:
        by_file.setdefault(normalize_path(str(anchor.get("file_path", ""))), []).append(anchor)

    applied: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    patches: list[str] = []
    writes: list[str] = []

    for rel, file_anchors in sorted(by_file.items()):
        target = _resolve_file(repo, rel)
        if not target.is_file():
            for anchor in file_anchors:
                skipped.append({"anchor": anchor_key(anchor), "reason": f"file not found: {rel}"})
            continue
        original = target.read_text(encoding="utf-8")
        lines = document_lines(original)
        plan = plan_file_edits(file_anchors, lines)
        updated = list(lines)
        for edit in plan.edits:
            updated[edit.startLine1 - 1 : edit.endLine1] = edit.replacementLines
            applied.append({"anchor": edit.key, "file": rel, "lines": f"{edit.startLine1}-{edit.endLine1}"})
        for skip in plan.skipped:
            skipped.append({"anchor": skip.key, "reason": skip.reason})
        if not plan.edits or updated == lines:
            continue

        newline = "\r\n" if "\r\n" in original else "\n"
        ending = newline if original.endswith(("\n", "\r")) else ""
        new_text = newline.join(updated) + ending

        if dry_run:
            continue
        if mode == "patch":
            diff = "".join(
                difflib.unified_diff(
                    lines,
                    updated,
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                    lineterm="",
                )
            )
            patches.append(diff)
        elif mode == "buffer":
            if buffer_dir is None:
                raise ValueError("--buffer <dir> is required for buffer mode")
            out = _resolve_file(buffer_dir, rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(new_text, encoding="utf-8")
            writes.append(str(out))
        else:
            target.write_text(new_text, encoding="utf-8")
            writes.append(str(target))

    result: dict[str, Any] = {
        "mode": mode,
        "dry_run": dry_run,
        "applied": applied,
        "skipped": skipped,
        "files_written": writes,
    }
    if mode == "patch" and not dry_run:
        patch_text = "\n".join(patches)
        if patch_path is None:
            raise ValueError("--patch <file> is required for patch mode")
        patch_path.parent.mkdir(parents=True, exist_ok=True)
        patch_path.write_text(patch_text, encoding="utf-8")
        result["patch"] = str(patch_path)
    return result
