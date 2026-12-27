# ADR-39: Repository input is captured as an immutable snapshot and analysis is identified by a content/configuration fingerprint

Status: Accepted

## Context
Mutable working trees or re-fetched branches make analysis results irreproducible.
Design §20.2.2 and §20.2.4 require commit/archive snapshots, file manifests and content digests.
Stale plan/state or mismatched commits must not be correlated.

## Decision
Create an immutable tenant-scoped snapshot with file manifest and content digests during intake.
Reject path traversal, escaping symlinks, archive bombs, oversized files and unsupported types.
Identify analyses by content/configuration fingerprint including relevant scope and tool configuration.

## Consequences
Every result is bound to an exact snapshot and fingerprint.
Mismatched or stale inputs are rejected or explicitly marked out of scope for correlation.
Intake never executes repository scripts.
