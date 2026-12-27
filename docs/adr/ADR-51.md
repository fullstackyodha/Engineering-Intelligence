# ADR-51: Material AI claims are independently checked against scoped, fresh and supporting evidence

Status: Accepted

## Context
Schema validation proves shape, not truth.
Design §20.3.4 requires existence/scope, freshness, support, contradiction, conclusion-scope and unknown handling checks.
Unsupported claims must not influence deterministic policy evaluation or recommendations.

## Decision
Check that every material claim references evidence from the same tenant and analysis and refers to the relevant subject.
Require evidence freshness and content/derivation support; surface contradictions and reject conclusions exceeding the analysis mode.
Assign SUPPORTED, PARTIALLY_SUPPORTED, UNSUPPORTED, CONTRADICTED or NEEDS_REVIEW; remove or clearly mark unsupported claims.

## Consequences
Grounded explanations are distinguishable from unverified model text.
Deterministic policy results cannot be overridden by AI guesses.
Claim verification outcomes are part of the reproducible decision record.
