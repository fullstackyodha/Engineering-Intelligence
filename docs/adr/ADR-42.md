# ADR-42: Terraform-declared, plan-derived and live AWS-observed facts are stored and presented as distinct evidence classes

Status: Accepted

## Context
Declared configuration, planned actions and live observations answer different questions.
Design §20.2.1 defines modes SOURCE_STATIC, RESOLVED_CONFIG, PLAN_ANALYSIS, LIVE_CLOUD and CORRELATED with claim limits.
Each analysis must carry a claim envelope with scope, timestamps, coverage, limitations and versions.

## Decision
Classify every fact by its source mode and evidence class; never merge them into an undifferentiated fact table.
Restrict claims to what the declared mode and scope establish.
Use precise wording such as 'Terraform declares X' or 'AWS observation at time T reports Y'.

## Consequences
Static findings cannot be presented as proof of deployed state or reachability.
Plan output is not proof of application or complete live inventory.
Claim verification can reject wording that exceeds the recorded mode and coverage.
