# ADR-31: Approved policy versions and analysis snapshots are immutable

Status: Accepted

## Context
Assessments must be reproducible after policy documents or assignments change.
A policy upgrade mid-analysis must not silently change its outcome.
Design §9.2 and §20.3.2 require version-pinned immutable snapshots.

## Decision
Store approved policy versions as immutable records with exact requirement IDs and evaluator versions.
Persist one immutable effective policy snapshot per analysis during resolution.
New runs resolve the new effective version; existing analyses retain their original snapshots.

## Consequences
Every decision package can be reproduced from pinned versions.
Historical assessments cannot be retroactively altered by later policy edits.
Storage must enforce immutability and retain resolution decisions for audit.
