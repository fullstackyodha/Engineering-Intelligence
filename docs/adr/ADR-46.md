# ADR-46: Evidence and coverage are first-class records; unknown, unsupported, stale and permission-denied states are never treated as PASS

Status: Accepted

## Context
Logs alone cannot support traceability, freshness checks or tenant-scoped authorization.
Design §20.2.2 and §20.4.5 require first-class Evidence and Coverage contracts.
No returned resources under permission denial must not be read as a clean result.

## Decision
Persist Evidence with source type, locator, subject resource, captured/observed times, digest, classification, redaction state and provenance.
Persist Coverage with scope, capability, status (ASSESSED/NOT_ASSESSED/UNSUPPORTED/PERMISSION_DENIED/STALE/NOT_APPLICABLE/UNKNOWN), reason, attempt time and limitation.
Require valid, tenant-scoped, fresh, supporting evidence for PASS and for verified AI claims.

## Consequences
Every finding and graph edge is traceable to evidence or a named derivation algorithm.
Freshness and contradiction checks are enforceable in claim verification.
Coverage gaps remain visible in assessments and compliance reporting.
