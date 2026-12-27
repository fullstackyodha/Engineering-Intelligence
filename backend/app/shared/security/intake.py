"""Safe untrusted repository/archive intake (§4.10, §20.2.4, §20.2.6)."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path

from app.config import settings
from app.shared.errors import InvalidInputError
from app.shared.security.redaction import redact_secrets
from app.shared.versioning import sha256_bytes

ALLOWED_SUFFIXES = {".tf", ".tfvars", ".json", ".md", ".txt"}


def validate_relative_path(path: str, max_depth: int = settings.max_path_depth) -> Path:
    """Validate a safe relative path with an allowed extension.

    Purpose: Rejects absolute paths, parent traversal, home-directory paths, excessive
             depth and disallowed suffixes, returning a normalized Path.
    Use case: Uploading a snapshot archive containing ../etc/passwd or a .exe file is
              rejected during extraction.
    Tables: none (pure helper)
    """
    p = Path(path.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or p.parts[0:1] == ("~",):
        raise InvalidInputError(f"Unsafe path rejected: {path}")
    if len(p.parts) > max_depth:
        raise InvalidInputError(f"Path depth exceeded: {path}")
    if p.suffix.lower() not in ALLOWED_SUFFIXES:
        raise InvalidInputError(f"Unsupported file type: {p.suffix or path}")
    return p


def safe_extract_archive(
    archive: Path,
    dest: Path,
    *,
    max_bytes: int = settings.max_archive_bytes,
    max_file_bytes: int = settings.max_file_bytes,
    max_files: int = settings.max_files,
) -> list[dict[str, object]]:
    """Safely extract a bounded ZIP snapshot into a destination directory.

    Purpose: Enforces archive, per-file and file-count limits, validates each member path
             and size, blocks zip bombs and symlinks, extracts files and returns a content
             manifest.
    Use case: A CI-posted Terraform snapshot ZIP is extracted into a pinned workspace
              directory with a manifest for the analysis.
    Tables: none (pure helper)
    """
    if not archive.is_file() or archive.stat().st_size > max_bytes:
        raise InvalidInputError("Archive missing or exceeds size limit")
    dest.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, object]] = []
    total_uncompressed = 0
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise InvalidInputError("Archive file count exceeds limit")
        for info in infos:
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise InvalidInputError("Symlink entry rejected")
            rel = validate_relative_path(info.filename)
            if info.file_size > max_file_bytes:
                raise InvalidInputError(f"Oversized file rejected: {info.filename}")
            total_uncompressed += info.file_size
            if total_uncompressed > max_bytes * 4:
                raise InvalidInputError("Archive expansion ratio exceeds limit")
            if (
                info.compress_size
                and info.file_size / info.compress_size > 200
                and info.file_size > 1024
            ):
                raise InvalidInputError("Potential archive bomb detected")
            data = zf.read(info)
            if info.is_dir():
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            cleaned, redactions = redact_secrets(data.decode("utf-8", errors="replace"))
            if redactions:
                target.write_text(cleaned, encoding="utf-8")
            manifest.append(
                {
                    "path": rel.as_posix(),
                    "sha256": sha256_bytes(data),
                    "size": info.file_size,
                    "line_count": data.count(b"\n") + 1,
                    "redactions": redactions,
                }
            )
    return manifest


def build_snapshot_manifest(root: Path) -> list[dict[str, object]]:
    """Build content manifest for an already-pinned local repository snapshot.

    Purpose: Validates every relative file path, enforces file count limits, hashes each
             file with SHA-256 and returns sorted path/sha256/size entries.
    Use case: The SOURCE_STATIC stage fingerprints the Stage 3 fixture workspace from the
              stored snapshot_root using this manifest.
    Tables: none (pure helper)
    """
    if not root.is_dir():
        raise InvalidInputError("Snapshot root is not a directory")
    manifest: list[dict[str, object]] = []
    files = sorted(p for p in root.rglob("*") if p.is_file())
    if len(files) > settings.max_files:
        raise InvalidInputError("Snapshot file count exceeds limit")
    for file in files:
        rel = validate_relative_path(file.relative_to(root).as_posix())
        data = file.read_bytes()
        if len(data) > settings.max_file_bytes:
            raise InvalidInputError(f"Oversized file rejected: {rel}")
        _, redactions = redact_secrets(data.decode("utf-8", errors="replace"))
        # Never mutate the pinned repository snapshot; redaction happens in memory
        # before persistence, logging or LLM context construction (§7.6, §11.1).
        manifest.append(
            {
                "path": rel.as_posix(),
                "sha256": sha256_bytes(data),
                "size": len(data),
                "line_count": data.count(b"\n") + 1,
                "redactions": redactions,
            }
        )
    return manifest
