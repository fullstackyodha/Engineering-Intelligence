# ADR-26: AI Intelligence is a shared domain capability, not a chatbot

Status: Accepted

## Context
Security analysis, policy document interpretation, architecture assessment and deployment analysis all need interpretation of evidence.
A general-purpose chatbot hides task contracts, evidence requirements and safety controls.
Design §7 defines AI Intelligence as a shared task-oriented capability across domains.

## Decision
Expose AI as a shared domain with named, typed reasoning tasks consumed by other domains.
Keep the LLM gateway, context builder, prompt registry, structured output, guardrails and evaluation inside this domain.
Do not build a general chat surface or let domain code issue ad-hoc model calls.

## Consequences
Each AI capability has a defined task and versioned input/output contract.
Model provider changes do not require rewriting domain logic.
Any chatbot or public UI remains deferred until Stage 3 passes (§20.7).
