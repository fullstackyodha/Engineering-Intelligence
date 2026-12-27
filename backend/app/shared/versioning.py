"""Canonical hashing and versioned contract base (§10, §20.2.2)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

CONTRACT_SCHEMA_VERSION = "1.0.0"


def canonical_json(value: Any) -> str:
    """Serialize a value as canonical sorted compact JSON.

    Purpose: Produces deterministic JSON (sorted keys, no whitespace, stringified
             defaults) for hashing and fingerprints.
    Use case: Policy snapshot fingerprints hash the canonical JSON of effective
              requirements so key ordering never changes the hash.
    Tables: none (pure helper)
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def sha256_canonical(value: Any) -> str:
    """Return the SHA-256 hex digest of a value's canonical JSON.

    Purpose: Deterministic content hash used for snapshot ids, fingerprints, condition
             comparisons and audit digests.
    Use case: resolve_effective_policy derives policy_snapshot_id as snapshot:<sha256
              prefix> from analysis id, versions and requirements.
    Tables: none (pure helper)
    """
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Return the SHA-256 hex digest of raw bytes.

    Purpose: Hashes uploaded policy documents and file contents for integrity and
             deduplication checks.
    Use case: Uploading the same PDF twice matches policy_documents content_hash and
              returns 409 before storing a duplicate.
    Tables: none (pure helper)
    """
    return hashlib.sha256(data).hexdigest()


class VersionedModel(BaseModel):
    schema_version: str = Field(default=CONTRACT_SCHEMA_VERSION, pattern=r"^\d+\.\d+\.\d+$")

    def content_fingerprint(self) -> str:
        """Fingerprint a contract model's JSON content.

        Purpose: Computes sha256_canonical over model_dump(mode='json') for any versioned
                 contract such as PolicySnapshot or InfrastructureSnapshot.
        Use case: A snapshot's fingerprint is recorded in decision packages so reviewers
                  can detect payload drift.
        Tables: none (pure helper)
        """
        return sha256_canonical(self.model_dump(mode="json"))

    def assert_compatible(self, expected_major: str = "1") -> None:
        """Reject a contract model with an incompatible schema major version.

        Purpose: Checks schema_version's major component against the expected major and
                 raises ValueError otherwise.
        Use case: Loading a stored snapshot produced by a future schema major fails
                  explicitly instead of silently mis-evaluating.
        Tables: none (pure helper)
        """
        major = self.schema_version.split(".")[0]
        if major != expected_major:
            raise ValueError(
                f"Incompatible contract version {self.schema_version}; expected major {major}"
            )
