# ADR-36: Infrastructure validation is an explicit remediation stage

Status: Accepted

## Context
A syntactically valid patch may be unsafe or still fail policy.
Design §8.6 and §20.3.5 define a staged validation lifecycle before approval.
A recommendation is not resolved merely because a patch was generated.

## Decision
Track separate states: suggested, generated, syntax validated, Terraform validated, plan generated, plan impact assessed, policy re-evaluated, approved/rejected.
Run formatting and validation in the isolated worker, then inspect planned create/update/replace/destroy actions.
Rebuild or update the proposed normalized view and re-evaluate affected policy requirements.

## Consequences
Destructive or unreviewed plan actions block automatic progression.
Patch generation and terraform validate passing do not equal validation success.
Apply, merge and deployment remain in an authorized human-controlled process.
