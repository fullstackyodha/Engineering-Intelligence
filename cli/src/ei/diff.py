"""Pure, editor-independent helpers for inline red/green anchor review.

Python port of ide/vscode/src/diff.ts. Keep both implementations behaviourally
identical: the CLI and the VS Code extension must compute the same red/green
lines, anchor keys and file edit plans for the same anchor + file contents.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True)
class LineRange:
    """1-based inclusive line range."""

    startLine1: int
    endLine1: int


@dataclass(frozen=True)
class PlannedEdit:
    anchor: dict[str, Any]
    key: str
    startLine1: int
    endLine1: int
    replacementLines: list[str]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SkippedEdit:
    anchor: dict[str, Any]
    key: str
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EditPlan:
    """Sorted descending by startLine1 so edits can be applied in one pass."""

    edits: list[PlannedEdit] = field(default_factory=list)
    skipped: list[SkippedEdit] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"edits": [e.as_dict() for e in self.edits], "skipped": [s.as_dict() for s in self.skipped]}


@dataclass(frozen=True)
class InlineDiff:
    """0-based offsets into beforeLines shown in red, plus proposed green lines."""

    redOffsets: list[int]
    greenLines: list[str]
    greenAfterOffset: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_path(file_path: str) -> str:
    return file_path.replace("\\", "/").lstrip("/")


def anchor_key(anchor: Mapping[str, Any]) -> str:
    return ":".join(
        [
            normalize_path(str(anchor.get("file_path", ""))),
            str(anchor.get("line_start", 0)),
            str(anchor.get("line_end", 0)),
            str(anchor.get("option_id", "")),
            str(anchor.get("requirement_id", "")),
        ]
    )


def split_lines(text: str) -> list[str]:
    if not text:
        return []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return lines


def document_lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def proposed_lines(unified_diff: str) -> list[str]:
    return [
        line[1:]
        for line in unified_diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]


def removed_lines(unified_diff: str) -> list[str]:
    return [
        line[1:]
        for line in unified_diff.splitlines()
        if line.startswith("-") and not line.startswith("---")
    ]


def before_lines(anchor: Mapping[str, Any]) -> list[str]:
    text = anchor.get("before_text")
    return split_lines(text) if text else removed_lines(str(anchor.get("unified_diff", "")))


def after_lines(anchor: Mapping[str, Any]) -> list[str]:
    text = anchor.get("after_text")
    return split_lines(text) if text else proposed_lines(str(anchor.get("unified_diff", "")))


def normalize_line(line: str) -> str:
    """Normalize line endings and trailing spaces only; leading indentation is significant."""
    return line.removesuffix("\r").rstrip(" \t")


def locate_block(anchor: Mapping[str, Any], lines: list[str]) -> LineRange | None:
    """Find the exact original block described by before_text in the current file.

    Tolerates line shifts caused by earlier accepted anchors; returns None if stale.
    """
    before = before_lines(anchor)
    if not before:
        start = max(1, int(anchor.get("line_start", 1)))
        end = max(start, int(anchor.get("line_end", start)))
        return LineRange(start, end) if end <= len(lines) else None

    window = 200
    line_start = int(anchor.get("line_start", 1))
    lo = max(0, line_start - 1 - window)
    hi = min(len(lines) - len(before), line_start - 1 + window)
    best: tuple[LineRange, int] | None = None
    for i in range(lo, hi + 1):
        if i < 0 or i + len(before) > len(lines):
            continue
        if any(normalize_line(lines[i + j]) != normalize_line(before[j]) for j in range(len(before))):
            continue
        start_line1 = i + 1
        end_line1 = i + len(before)
        contains_anchor = line_start >= start_line1 and line_start <= end_line1
        score = (0 if contains_anchor else 100000) + abs(start_line1 - line_start)
        if best is None or score < best[1]:
            best = (LineRange(start_line1, end_line1), score)
    return best[0] if best else None


def line_diff(
    before: list[str], after: list[str]
) -> tuple[list[int], list[tuple[int, str]]]:
    """LCS line diff between original and proposed block (TS parity: removed, added)."""
    n, m = len(before), len(after)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            if normalize_line(before[i]) == normalize_line(after[j]):
                dp[i][j] = dp[i + 1][j + 1] + 1
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
    kept_before: set[int] = set()
    kept_after: set[int] = set()
    i = j = 0
    while i < n and j < m:
        if normalize_line(before[i]) == normalize_line(after[j]):
            kept_before.add(i)
            kept_after.add(j)
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    removed = [k for k in range(n) if k not in kept_before]
    added = [(k, after[k]) for k in range(m) if k not in kept_after]
    return removed, added


def compute_inline_diff(anchor: Mapping[str, Any]) -> InlineDiff:
    """Minimal red/green inline diff for one anchor's block."""
    before = before_lines(anchor)
    after = after_lines(anchor)
    if not before or not after:
        return InlineDiff(redOffsets=[], greenLines=after, greenAfterOffset=0)
    removed, added = line_diff(before, after)
    return InlineDiff(
        redOffsets=removed,
        greenLines=[text for _, text in added],
        greenAfterOffset=max(removed) if removed else 0,
    )


def plan_file_edits(anchors: list[Mapping[str, Any]], lines: list[str]) -> EditPlan:
    """Plan non-overlapping, exact-match edits; skip stale/overlapping with reasons."""
    candidates = []
    for anchor in anchors:
        candidates.append(
            {
                "anchor": anchor,
                "key": anchor_key(anchor),
                "range": locate_block(anchor, lines),
            }
        )
    candidates.sort(
        key=lambda c: (
            c["range"].startLine1
            if c["range"] is not None
            else int(c["anchor"].get("line_start", 0))
        )
    )

    occupied: list[LineRange] = []
    edits: list[PlannedEdit] = []
    skipped: list[SkippedEdit] = []
    for candidate in candidates:
        anchor = candidate["anchor"]
        loc: LineRange | None = candidate["range"]
        if loc is None:
            skipped.append(
                SkippedEdit(anchor, candidate["key"], "anchor text no longer matches buffer")
            )
            continue
        if any(loc.startLine1 <= o.endLine1 and loc.endLine1 >= o.startLine1 for o in occupied):
            skipped.append(SkippedEdit(anchor, candidate["key"], "overlaps another suggestion"))
            continue
        replacement = after_lines(anchor)
        if not replacement:
            skipped.append(SkippedEdit(anchor, candidate["key"], "empty replacement"))
            continue
        occupied.append(loc)
        edits.append(
            PlannedEdit(anchor, candidate["key"], loc.startLine1, loc.endLine1, replacement)
        )
    edits.sort(key=lambda e: e.startLine1, reverse=True)
    return EditPlan(edits=edits, skipped=skipped)
