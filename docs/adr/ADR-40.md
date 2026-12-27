# ADR-40: Infrastructure graph edges have typed meanings and preserve their source, derivation method and confidence

Status: Accepted

## Context
A Terraform reference or SG rule is not proof of live traffic flow or effective permission.
Design §20.2.3 defines relationship families, edge status values and prohibited unqualified reachability edges.
Evidence and interpretation must remain separate.

## Decision
Type every edge by relationship family with direction, derivation method, status (DECLARED/RESOLVED/OBSERVED/INFERRED/EVALUATED), evidence references, confidence and limitations.
For reachability or effective-permission conclusions, store evaluated subject, source, destination, control set, timestamp and algorithm version.
Never emit an unqualified CAN_REACH or CAN_PERFORM edge.

## Consequences
Findings can distinguish configuration facts from derived conclusions.
Reviewers can inspect why an edge exists and what it does not prove.
Missing control evidence keeps reachability at INSUFFICIENT_EVIDENCE.
