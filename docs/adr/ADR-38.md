# ADR-38: AI and recommendation workflows treat repository and document content as untrusted

Status: Accepted

## Context
Terraform comments, READMEs, uploaded archives and policy documents may contain prompt injection.
Design §7.6 and §20.2.6 classify repository content as untrusted data, not instructions.
Model tools must not gain arbitrary shell, network or cloud actions.

## Decision
Separate trusted system/task instructions from retrieved content in all prompts and context records.
Never execute repository scripts in the API process; extract immutable snapshots safely.
Expose only narrow authorized operations through a controlled tool gateway, if tools are introduced at all.

## Consequences
Injection fixtures cannot override task rules or trigger unintended tool/cloud actions.
CI/security tests exercise hostile repository and document content.
Unsupported claims are rejected rather than propagated into recommendations.
