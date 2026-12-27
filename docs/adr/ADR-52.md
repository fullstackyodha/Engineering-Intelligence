# ADR-52: A remediation is validated only after proposed-plan inspection and post-change policy evaluation; no terraform apply

Status: Accepted

## Context
A patch that looks reasonable or passes syntax checks can still be destructive or non-compliant.
Design §8.6, §20.2.4 and §20.3.5 require plan action inspection and re-evaluation of affected policy.
The initial product never applies infrastructure changes autonomously.

## Decision
Identify the owning root/module, produce a syntax-aware reviewable diff and validate it in the isolated worker.
Generate an approved plan only with explicit workspace/backend/variables and scoped read-only credentials; inspect create, update, replace and destroy actions.
Update the proposed normalized view, re-evaluate the effective policy snapshot and leave apply/merge/deployment to an authorized human workflow.

## Consequences
Destructive or policy-failing candidates are blocked or marked approval-required.
No CI/CD or platform workflow runs terraform apply or autonomous customer deployment.
Validation evidence and the no-apply proof are recorded in the decision package.
