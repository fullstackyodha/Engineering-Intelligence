# ADR-43: Scanner results are normalized while retaining original tool/rule identifiers and the versions used

Status: Accepted

## Context
Different scanners report the same issue with different severities, identifiers and formats.
Design §20.2.2, §20.4.5 and Appendix C require normalization without discarding source references or contradictions.
Rule versions affect repeatability and reconciliation.

## Decision
Normalize scanner output into the shared Finding/Evidence contract with affected resources and evidence references.
Retain original tool name, rule ID, rule version and tool version on every normalized result.
Document a rule for correlating equivalent findings and preserving disagreement.

## Consequences
Deduplication does not lose originating scanner evidence.
Contradictory scanner results remain visible rather than silently dropped.
Version changes can be traced in finding reconciliation and golden tests.
