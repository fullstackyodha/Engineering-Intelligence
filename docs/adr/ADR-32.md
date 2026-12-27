# ADR-32: Effective Policy Resolver is deterministic

Status: Accepted

## Context
Inheritance, pinned versions, conflicts and exceptions determine which requirements apply.
An LLM deciding precedence would make policy outcomes non-repeatable.
Design §20.3.2 specifies a deterministic ordered resolution procedure.

## Decision
Resolve organization baseline, inherited assignments, project/environment assignments, controls and exceptions in a fixed order.
Select explicit versions by pinned, controlled-upgrade or effective-date strategy; detect conflicts without choosing arbitrarily.
Normalize/deduplicate equivalent requirements while preserving all source references.

## Consequences
Same inputs and versions yield the same effective policy snapshot.
Conflicting mandatory values are surfaced for policy-owner resolution.
Expired exceptions are ignored during resolution and retained as history.
