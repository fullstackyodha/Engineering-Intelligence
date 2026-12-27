# ADR-50: Finding identity uses a versioned fingerprint and separate occurrences, status history and exception records

Status: Accepted

## Context
Random scan IDs or prose titles are unstable across scans, refactors and rule-version changes.
Design §20.3.3 defines versioned fingerprint, long-lived Finding ID, occurrence, status and history.
Missing evidence on a later scan must not resolve an existing issue.

## Decision
Derive the fingerprint from rule family, stable resource identity, normalized condition and relevant scope, excluding model-dependent prose.
Store long-lived findings separately from per-analysis occurrences, status history (actor, time, reason, linked recommendation/exception/assessment) and exception records.
Specify reconciliation for rename/move, module refactor, replacement, rule-version change, missing evidence and stale observations.

## Consequences
Findings remain trackable across analyses and tool upgrades.
Exceptions and status changes are auditable without erasing evidence.
Disappearance caused by coverage gaps yields an unknown/coverage outcome, not RESOLVED.
