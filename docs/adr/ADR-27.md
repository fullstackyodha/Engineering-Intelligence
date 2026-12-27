# ADR-27: AI output is advisory and schema-validated; it is not authoritative infrastructure evidence

Status: Accepted

## Context
Model responses can be malformed, unsupported or incorrect even when well-formed.
Policy evaluation and infrastructure facts must not depend on probabilistic text.
Design §7.5 and §20.3.4 separate schema validation from evidence verification.

## Decision
Validate every model response against a Pydantic/typed output schema and retry in a bounded way on invalid output.
Treat AI results as advisory inputs that record task, snapshots, evidence references, assumptions, model/prompt/schema versions.
Never let AI output act as authoritative infrastructure evidence or the authority for pass/fail.

## Consequences
Invalid structured output fails clearly instead of entering downstream decisions.
Advisory claims must still pass independent claim verification before use.
Deterministic parsing, scanning and policy results remain available if the model provider fails.
