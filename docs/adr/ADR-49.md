# ADR-49: Policy requirements use a typed, controlled expression model; unsupported rules cannot be activated as deterministic checks

Status: Accepted

## Context
Arbitrary executable policy strings are unsafe, non-portable and hard to verify.
Design §20.3.1 requires applicability, subject selector, typed condition, evaluator ID/version and source provenance.
Unsupported operators or attributes must fail at publication, not be skipped silently at evaluation.

## Decision
Define requirements with explicit applicability, subject_selector, condition (controlled operator and typed expected value), evaluation_method, severity, enforcement and evidence_requirements.
Validate operators, types, evaluator mapping and null/unknown semantics when publishing a policy version.
Reject unsupported rules during review/publication and route non-deterministic requirements to evidence-assisted or manual review.

## Consequences
Evaluators are deterministic and testable with known-answer cases.
AI may draft normalized requirements but an authorized reviewer approves activation.
Source provenance links each requirement back to document, section and extraction trace.
