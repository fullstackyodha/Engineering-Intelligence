# ADR-58: Enterprise CLI, Git-Email Org Discovery and Scoped RBAC Context

- Status: Accepted
- Date: 2026-12-24

## Context
Enterprise users interact from IDEs and repositories where they need a fast, reproducible way to identify their organization, business unit, project and approved policy context before calling domain-intelligence APIs. Access must be least-privilege across `ORG_ADMIN` (org), `BU_MANAGER` (business unit) and `PROJECT_LEAD` (project), with roles operating only at or below their scope. Domain-derived hints must not bypass verified identity, mutate policies or authorize cloud changes.

## Decision
- Scoped roles and capabilities (`role_satisfies`, `require_capability`, `require_scope`) are enforced server-side alongside legacy demo roles. `ORG_ADMIN` may operate across all scopes; `BU_MANAGER` within a business unit; `PROJECT_LEAD` within a project.
- Verified `organization_domains` mappings allow Git email domains (for example `harshal.solanki@godigitaltc.com`) to discover the owning organization via `POST /v1/cli/bootstrap/discover`. In production, domain discovery is only a hint: login requires verified OIDC/device identity, `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP` remains false, and a domain match grants no privileged role.
- Org discovery auto-selects the organization's approved org-level policy assignment/version into the CLI session context (`AUTO_ORG_DOMAIN`, audited in `policy_assignment_selections` and `audit_logs`). "Apply org policy" means selecting that approved context, never policy mutation, auto-approval, `terraform apply` or customer deployment.
- Enterprise CLI sessions (`ei_sess_*`) are stored as SHA-256 token hashes with expiry/revocation and resolved into `RequestContext`. Project/BU/environment/repository scope fields store tenant-level keys (not UUIDs) so scope enforcement is consistent across APIs.
- When `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true` and `AUTH_MODE=jwt`, interactive domain-intelligence endpoints call `require_configured_context(ctx)` and return `409 CLI_CONTEXT_REQUIRED` until `ei init` / `POST /v1/cli/context/select` configures the session. Service actors bypass the interactive gate; local trusted-header demo behavior remains backward compatible by default.
- The `ei` CLI (`cli/`) caches context per repository in `.ei/context.json`, stores tokens via OS keyring (with 0600 fallback), computes the same SHA-256 workspace fingerprint as the backend, and offers `auth`, `init`, `context`, `policy`, `scan`, `anchors`, `review` and `doctor` commands. `policy select` selects an approved version into the local/session context; `--assign` persists an authoritative assignment only when the caller's scoped role permits it.
- CLI ↔ IDE review parity: `cli/src/ei/diff.py` mirrors the pure diff/edit-planning core of `ide/vscode/src/diff.ts`. `ei review` renders the same red strikethrough / green `+` line diff and applies the same exact-match, line-shift-safe edits. Accept is working-tree only (no git add/commit/push, no approval, no `terraform apply`), with `--dry-run`, `--patch` and `--buffer` opt-outs; IDE Accept remains unsaved-buffer only. Both read/write fingerprint-keyed decisions in `.ei/review-decisions.json` when `engineeringIntelligence.decisionsFile` is configured. CLI-equivalent workflows in the extension call `/v1/cli/*` and `/v1/analyses` directly without requiring the CLI binary.

## Consequences
- Unknown/ambiguous domains and missing org policy assignments fail closed with explicit next actions; scans never silently pass without an approved policy context.
- Approved policy versions, snapshots, evidence and AI contexts stay immutable; AI remains advisory and claim-verified; no autonomous deployment path is introduced.
- Production rollout requires registering and verifying organization domains and provisioning scoped identities/memberships; demo mode can seed a verified domain without weakening production checks.
