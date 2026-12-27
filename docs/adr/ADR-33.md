# ADR-33: Exceptions are scoped, approved, time-bound and auditable

Status: Accepted

## Context
A blanket suppression hides findings and can weaken mandatory organization controls.
Design §20.3.2 and §20.3.3 require validating exception authority, scope, compensating controls and expiration.
Exception records must not delete findings or evidence.

## Decision
Represent exceptions as separate records with approver, authority, scope, compensating controls, reason and expiry.
Apply an exception only when valid for the analysis timestamp and within its declared scope.
Record EXCEPTION_APPROVED outcomes and link them to finding status history.

## Consequences
Expired exceptions never suppress a requirement; prior history remains visible.
Separation of duties is enforced through approval and audit logs.
Findings and their evidence survive exception application.
