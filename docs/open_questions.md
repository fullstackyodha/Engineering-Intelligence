# Open Questions

Derived from Engineering Intelligence Architecture Design v1.3 §20.8 (Design review sign-off).

Design §20.8 does not enumerate specific open questions. This register is intentionally empty so that unresolved questions are tracked with an owner, decision date, impact and status rather than silently turned into implementation assumptions.

| ID | Question | Owner | Decision date | Impact | Status |
| --- | --- | --- | --- | --- | --- |
| — | *None recorded at scaffold creation.* | — | — | — | — |

## Review sign-off gates

| Review gate | Required reviewers | Evidence to sign off |
| --- | --- | --- |
| Stage 1 accepted | Data Engineer + both Full-Stack Developers | Mode/claim matrix, infrastructure contract, graph semantics, Terraform worker boundary, scope model and threat model |
| Stage 2 accepted | All domain owners | Policy golden tests, finding lifecycle tests, AI claim verification suite, remediation and plan-validation tests, risk model |
| Stage 3 accepted | All three engineers plus a Lead/Staff reviewer | Repeatable fixture run, happy-path and edge-case results, decision package and no-apply proof |
