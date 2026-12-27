"""Local Git identity, remote and workspace fingerprint helpers."""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

TF_SUFFIXES = (".tf", ".tfvars", ".tf.json")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _git(*args: str, cwd: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", *args], cwd=cwd, stderr=subprocess.DEVNULL, text=True, timeout=5
        )
        return out.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def git_email(repo: Path) -> str | None:
    value = _git("config", "--get", "user.email", cwd=repo)
    if not value:
        value = _git("log", "-1", "--format=%ae", cwd=repo)
    value = value.strip().lower()
    return value if EMAIL_RE.match(value) else None


def git_remote(repo: Path) -> str | None:
    return _git("remote", "get-url", "origin", cwd=repo) or None


def workspace_fingerprint(root: Path) -> str:
    """Matches backend app.shared.evidence.workspace.compute_workspace_fingerprint."""
    digest = hashlib.sha256()
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name.endswith(TF_SUFFIXES))
    for path in files:
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
