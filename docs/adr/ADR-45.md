# ADR-45: Every analysis declares a mode and may make only claims supported by that mode and its recorded evidence

Status: Accepted

## Context
A generic label such as 'infrastructure scan' conflates incompatible evidence levels.
Design §20.2.1 requires an analysis mode and claim envelope on every analysis result.
Broader claims like 'the database is secure' often exceed declared configuration evidence.

## Decision
Require analysis_mode (SOURCE_STATIC, RESOLVED_CONFIG, PLAN_ANALYSIS, LIVE_CLOUD or CORRELATED) plus scope, evidence_timestamp, coverage, limitations and versions.
Enforce mode-specific allowed and disallowed claims in downstream generation and claim verification.
Expose denominators for compliance percentages and never silently omit unverified requirements.

## Consequences
Tests can reject claims that exceed the mode or scope.
Reviewers can see exactly what an assessment proves and what remains unknown.
Correlated claims require explicit repository/root/environment/account/region mappings.
