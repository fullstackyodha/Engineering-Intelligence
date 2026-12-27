# ADR-55: Human-Authorized Apply and Plan-Only Pipelines

- Status: Accepted
- Date: 2026-12-24

## Context
ADR-52 forbids `terraform apply` in automated validation. The user additionally asked for the deferred deployment pipeline builder and execution capability, requiring a safe boundary between remediation proposals and customer infrastructure mutation.

## Decision
- Automated assessment, validation, IDE Quick Fix and generated CI pipelines are strictly **plan-only**.
- Any apply requires all of: `APPROVER`/`ADMIN` role, an explicit approval decision for a specific `option_id`, a `plan_fingerprint` match when a plan exists, `APPLY_ENABLED=true`, `TERRAFORM_RUNNER=local`, short-lived scoped credentials, and append-only audit records (`approval_decisions`, `authorized_executions`, `audit_logs`).
- Default execution mode is `PR`, producing a patch artifact. `APPLY` returns 409 unless explicitly enabled.
- `PipelineArtifact.apply_allowed` is always `false`; generated GitHub workflows run `terraform fmt -check`, `terraform init -backend=false`, `terraform validate` and `terraform plan`, never `terraform apply`.

## Consequences
- Enterprise deployment remains human-authorized and auditable; no autonomous customer deployment is possible.

## Guardrails
- All approval and execution tables are immutable append-only with PostgreSQL triggers.
- Terraform worker has `network_mode: none`, read-only rootfs, dropped capabilities, memory/CPU/PID limits and no host Docker socket or host/cloud credentials.
