# ADR-35: Recommendations retain evidence, assumptions, impact and trade-offs

Status: Accepted

## Context
A text-only fix suggestion cannot be reviewed or validated.
Design §8.4-8.5 require an evidence-backed record with impact across security, cost, reliability and operations.
A single numeric score must not be presented as objective truth.

## Decision
Store candidate identity, targets, preconditions, proposed diff, expected result, impact, evidence, assumptions and provenance.
Show multiple feasible options with security, compliance, cost, reliability, performance, operations, change risk, effort and confidence.
Keep the decision package with validation status and generator/model/prompt versions.

## Consequences
Reviewers can trace why an option was chosen and which assumptions remain unverified.
Blast radius and dependency effects from the graph are explicit.
Recommendations are not marked resolved until validated and confirmed by a later assessment.
