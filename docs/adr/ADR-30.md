# ADR-30: Policy management and policy evaluation are separate logical capabilities

Status: Accepted

## Context
Document ingestion, normalization, versioning, assignment and exception approval are governance activities.
Evaluation applies an approved requirement set to a concrete infrastructure snapshot.
Design §6 states that OPA-style evaluation is not the complete policy-management system.

## Decision
Separate policy management (ingestion, approval, registry, assignments, exceptions) from deterministic evaluation.
Authorized reviewers approve normalized requirements and rule mappings before activation.
Evaluators consume an immutable effective snapshot and report results with evaluator versions.

## Consequences
Policy authorship and enforcement have clear ownership and separation of duties.
Evaluators remain testable against known-answer fixtures.
AI can draft requirements but never approves or evaluates them authoritatively.
