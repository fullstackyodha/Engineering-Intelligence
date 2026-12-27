# ADR-41: Unknown values, unsupported constructs and partial analysis are explicit outputs; missing evidence is not treated as a pass

Status: Accepted

## Context
Variables, dynamic blocks, unresolved modules and unsupported resource types cannot always be resolved.
Design §20.2.1, §20.2.2 and §20.4.5 require visible coverage gaps and no unsafe success.
Silently skipping unsupported checks creates false assurance.

## Decision
Preserve expression and unknown value states instead of inventing resolved values.
Emit ValidationReport and Coverage records for parse errors, unsupported syntax/resources, unresolved dependencies and partial stages.
Return NOT_VERIFIABLE, INSUFFICIENT_EVIDENCE, UNSUPPORTED or UNKNOWN whenever required evidence is absent.

## Consequences
Coverage percentages expose their denominator and never silently exclude unverified requirements.
A finding disappearing due to inspection failure is never marked RESOLVED.
Partial analyses remain user-visible with succeeded, failed, timed-out and skipped stages.
