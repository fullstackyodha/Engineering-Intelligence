# ADR-34: Mandatory policy checks precede recommendation ranking

Status: Accepted

## Context
Ranking options before applying hard constraints can surface non-compliant fixes as preferred.
Design §8.3 requires rejecting mandatory violations, infeasible changes and unacceptable data-loss or availability risks.
Insufficient evidence is a limitation, not a high score.

## Decision
Filter candidates against mandatory policy requirements or explicitly approved exceptions before ranking.
Check technical feasibility, business functionality and unacceptable destructive risk as hard constraints.
Represent insufficient evidence as an explicit limitation rather than hiding it behind a score.

## Consequences
No mandatory-policy-violating option is presented as approved.
Ranking compares only feasible, compliant alternatives and preserves trade-offs.
When no compliant option exists, explain the conflict or route to the exception process.
