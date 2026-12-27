# ADR-29: Model provider access goes through a gateway abstraction

Status: Accepted

## Context
Domain code calling provider SDKs directly couples contracts to one vendor.
Design §7.3 calls for one internal task-oriented interface with provider adapters.
The first version should prove one workflow with one provider, not a model marketplace.

## Decision
Route all model calls through an internal gateway owning provider selection, limits, timeouts, retries, structured parsing and usage metadata.
Put a single provider behind a clean adapter; add providers only for a demonstrated need.
Select model, token, timeout and cost budgets per task on that provider (§7.1); one provider does not mean one model.
Keep prompt/model routing configuration versioned and observable.

## Consequences
A provider change or outage is contained behind the gateway contract.
Rate limits, retries and cost/latency metadata are enforced centrally.
Avoid premature multi-agent or multi-provider complexity (§20.7).
