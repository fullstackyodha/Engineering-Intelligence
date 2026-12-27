# ADR-48: Analysis and stage execution state is durable; queues are not the sole source of workflow truth

Status: Accepted

## Context
Long-running analyses survive worker restarts, provider timeouts and cancellations.
Design §20.2.7 requires durable state with explicit analysis and stage lifecycle records.
Queues deliver work but do not provide an auditable history of what happened.

## Decision
Persist analysis lifecycle (CREATED, QUEUED, RUNNING, PARTIAL, COMPLETED_WITH_WARNINGS, COMPLETED, FAILED, CANCELLED) and per-stage state in the database.
Record input fingerprint, attempt count, start/end time, output artifact reference and error classification for every stage.
Use bounded retries with backoff/jitter, idempotent stages, recorded cancellation and per-organization quotas.

## Consequences
A restarted worker can safely resume or re-run an idempotent stage.
Partial results and retry exhaustion are visible rather than hidden.
Duplicate submissions with the same idempotency key do not create duplicate analyses.
