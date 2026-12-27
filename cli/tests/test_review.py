"""Tests for terminal red/green rendering, decisions and Accept/Reject edits."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ei import review  # noqa: E402
from ei.diff import anchor_key  # noqa: E402
from test_diff import FILE, make_anchor  # noqa: E402


def test_decisions_are_scoped_to_fingerprint(tmp_path: Path):
    key = anchor_key(make_anchor())
    assert review.load_decisions(tmp_path, "fp-1") == {}
    review.save_decisions(tmp_path, "fp-1", {key: "accepted"})
    assert review.load_decisions(tmp_path, "fp-1") == {key: "accepted"}
    assert review.load_decisions(tmp_path, "fp-2") == {}
    review.clear_decisions(tmp_path)
    assert review.load_decisions(tmp_path, "fp-1") == {}


def test_render_anchor_shows_red_strikethrough_and_green_suggestion():
    a = make_anchor(line_start=9, line_end=9)
    lines = review.document_lines(FILE)
    rendered = "\n".join(review.render_anchor(a, lines, color=True))
    assert "\x1b[9;31m" in rendered
    assert "\x1b[1;32m" in rendered
    assert 'cidr_blocks       = ["0.0.0.0/0"]' in rendered
    assert "source_security_group_id = aws_security_group.ecs_tasks.id" in rendered

    plain = "\n".join(review.render_anchor(a, lines, color=False))
    assert "[RED]" in plain and "[GREEN]" in plain
    assert "\x1b[" not in plain

    ghost = "\n".join(review.render_anchor(a, lines, color=False, style="ghost"))
    assert "// EI ORG-NET-01:" in ghost


def test_apply_worktree_edit_matches_extension_plan_and_preserves_structure(tmp_path: Path):
    target = tmp_path / "rds.tf"
    target.write_text(FILE + "\n", encoding="utf-8")
    a = make_anchor(line_start=9, line_end=9)

    result = review.apply_anchor_edits(tmp_path, [a], mode="worktree")
    assert len(result["applied"]) == 1
    assert result["skipped"] == []
    updated = target.read_text(encoding="utf-8")
    assert 'cidr_blocks       = ["0.0.0.0/0"]' not in updated
    assert "  source_security_group_id = aws_security_group.ecs_tasks.id" in updated
    assert updated.endswith("\n")

    # Stale anchor is skipped with an explicit reason, no second write.
    again = review.apply_anchor_edits(tmp_path, [a], mode="worktree")
    assert again["applied"] == []
    assert again["skipped"][0]["reason"] == "anchor text no longer matches buffer"


def test_apply_dry_run_patch_and_buffer_modes(tmp_path: Path):
    target = tmp_path / "rds.tf"
    target.write_text(FILE + "\n", encoding="utf-8")
    a = make_anchor(line_start=9, line_end=9)
    before = target.read_text(encoding="utf-8")

    dry = review.apply_anchor_edits(tmp_path, [a], mode="worktree", dry_run=True)
    assert len(dry["applied"]) == 1 and dry["files_written"] == []
    assert target.read_text(encoding="utf-8") == before

    patch_file = tmp_path / ".ei" / "review.patch"
    patched = review.apply_anchor_edits(tmp_path, [a], mode="patch", patch_path=patch_file)
    assert patch_file.is_file()
    assert "-  cidr_blocks       = [\"0.0.0.0/0\"]" in patch_file.read_text(encoding="utf-8")
    assert "+  source_security_group_id = aws_security_group.ecs_tasks.id" in patch_file.read_text(encoding="utf-8")
    assert target.read_text(encoding="utf-8") == before
    assert patched["patch"] == str(patch_file)

    buffer_dir = tmp_path / "buffer"
    buffered = review.apply_anchor_edits(tmp_path, [a], mode="buffer", buffer_dir=buffer_dir)
    assert (buffer_dir / "rds.tf").is_file()
    assert target.read_text(encoding="utf-8") == before
    assert buffered["files_written"] == [str(buffer_dir / "rds.tf")]


def test_dry_run_accept_does_not_record_decision_or_edit(tmp_path: Path, monkeypatch, capsys):
    from ei import cli as cli_mod

    target = tmp_path / "rds.tf"
    target.write_text(FILE + "\n", encoding="utf-8")
    a = make_anchor(line_start=9, line_end=9)
    key = anchor_key(a)
    monkeypatch.setattr(cli_mod, "_review_load", lambda args: (None, {}, "fp-1", [a], {}))

    args = cli_mod.build_parser().parse_args(["review", "accept", key, "--dry-run", "--yes", "--path", str(tmp_path)])
    cli_mod.cmd_review_accept(args)
    assert review.load_decisions(tmp_path, "fp-1") == {}
    assert target.read_text(encoding="utf-8") == FILE + "\n"
    assert "dry run" in capsys.readouterr().out

    args = cli_mod.build_parser().parse_args(["review", "accept", key, "--yes", "--path", str(tmp_path)])
    cli_mod.cmd_review_accept(args)
    assert review.load_decisions(tmp_path, "fp-1") == {key: "accepted"}
    assert "source_security_group_id" in target.read_text(encoding="utf-8")


def test_status_counts_and_destructive_confirmation(monkeypatch):
    a = make_anchor()
    key = anchor_key(a)
    assert review.status_counts([a], {}) == {"pending": 1, "accepted": 0, "rejected": 0}
    assert review.status_counts([a], {key: "accepted"}) == {"pending": 0, "accepted": 1, "rejected": 0}
    assert review.confirm_destructive([make_anchor(destructive=True)], assume_yes=True) is True
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert review.confirm_destructive([make_anchor(destructive=True)]) is False
