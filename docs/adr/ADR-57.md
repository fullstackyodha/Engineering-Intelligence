# ADR-57: Multi-Provider LLM Gateway, Optional Graph/AWS/LangGraph Adapters and Runtime Service Separation

- Status: Accepted (explicit user scope override of deferred §20.7 adapters)
- Date: 2026-12-24

## Context
The user requires multi-provider LLM support, Neo4j GraphStore adapter, multi-account AWS Organizations collection, LangGraph orchestration and separable services without weakening deterministic authority.

## Decision
- `ModelRouter` maps all seven `AITask`s to three tiers; providers implement `openai_compatible`, `anthropic`, `azure_openai`, `bedrock` (SigV4) and `deterministic_mock`.
- `GraphStore` always reads the relational projection as authoritative; Neo4j is an optional best-effort sync.
- `aws_collector.py` assumes short-lived read-only STS role credentials with external ID and requires explicit account/region mapping (`assert_explicit_account_mapping`) before observed-fact correlation.
- `langgraph_adapter.py` expresses stage dependencies in topological order while `stage_executions` remains the durable source of truth.
- `SERVICE_ROLE` / `RUNTIME_PROFILE` select `api`, `worker` or `all`; both roles run the same image and share Postgres, so splitting into separate deployments is a configuration change, not a rewrite.

## Consequences
- Provider, graph, collector and orchestrator extensions never change PASS/FAIL authority or enable autonomous apply.
