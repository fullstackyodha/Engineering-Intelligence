# ADR-56: Complete Local Docker Compose Demo and Production Runbook

- Status: Accepted
- Date: 2026-12-24

## Context
A local demonstration must boot the full stack with seeded Stage 3 policy/scope data and a completed analysis so the Angular console and IDE extension have real anchor data immediately.

## Decision
`infra/docker-compose.yml` defines `postgres` (RLS + immutability triggers), idempotent `migrate` (`alembic upgrade head`), `api`, durable `worker`, `seed` (demo profile), Angular `ui` (dev profile), optional `neo4j` (graph profile) and isolated `terraform_worker` (isolated profile). `scripts/preflight.sh` checks Docker daemon, Compose v2, JWT settings and no-apply guardrails. `docs/run-local.md` and `docs/run-production.md` document both paths.

## Consequences
- `docker compose --profile demo up --build` yields a working E2E demo on `http://127.0.0.1:8000`.
- Production sets `AUTH_MODE=jwt`, disables trusted headers, uses explicit secrets via environment/secret manager, and keeps `APPLY_ENABLED=false` unless separately authorized.
