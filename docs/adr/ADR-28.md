# ADR-28: Context Builder provides minimal, provenance-preserving task context

Status: Accepted

## Context
Sending whole repositories, state files or all findings leaks sensitive data and invites prompt injection.
Model output must stay bound to the specific assessment state that produced it.
Design §7.4 requires the smallest useful context with origin of every important fact.

## Decision
Select only relevant resources, relationships, findings, policy results, business context and known unknowns for the requested task.
Carry snapshot IDs, evidence references and provenance with each selected fact.
Redact sensitive values and never include credentials or raw Terraform state/plan values.

## Consequences
Context is content-addressed/immutable with tenant-scoped cache keys including the version fingerprint.
Smaller context reduces disclosure and injection surface.
Missing context is recorded explicitly as an unknown rather than filled by model guesswork.
