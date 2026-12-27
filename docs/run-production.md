# Running Engineering Intelligence in production

This runbook covers the hardened posture of the modular monolith. The deterministic authority, immutability triggers, tenant RLS and no-autonomous-apply boundary are the same as in local demo.

For step-by-step deployment of Postgres, backend, UI, VS Code extension, CLI and GitHub Actions triggers, see [docs/deployment.md](deployment.md).

## Prerequisites
- Managed PostgreSQL 16+ with TLS, automated backups and PITR; DB user dedicated to the application (not a superuser).
- Container runtime with read-only root filesystem, non-root UID, seccomp/no-new-privileges, bounded CPU/memory and egress policy.
- Secret manager for `POSTGRES_PASSWORD`, `JWT_SECRET`, `LLM_API_KEY`, `NEO4J_PASSWORD` and optional collector credentials. No secrets in images, git or logs.
- Ingress TLS terminating at a reverse proxy with request-size limits matching `MAX_REQUEST_BYTES`.

## Configuration (mandatory)
| Variable | Production value | Why |
| --- | --- | --- |
| `RUNTIME_PROFILE` | `production` | Enables production defaults and audit expectations |
| `AUTH_MODE` | `jwt` | Disables trusted-header identity; requires signed HS256 JWT or API key |
| `JWT_SECRET` | 32+ byte random secret | Token signature verification |
| `JWT_ISSUER`, `JWT_AUDIENCE` | Your IdP values | Issuer/audience claim enforcement |
| `API_KEYS` | Scoped service keys JSON | Machine clients; prefer short-lived JWT for humans |
| `CORS_ORIGINS` | Exact console origin(s) | No wildcard origin |
| `DATABASE_URL` | `postgresql+psycopg://...` with SSL | Tenant RLS + immutable records |
| `APPLY_ENABLED` | `false` | No apply unless separately approved and enabled |
| `TERRAFORM_RUNNER` | `none` (or `local` only with explicit authorization) | Isolated worker boundary |
| `UI_ENABLED` | `true` | Serve built Angular bundle at `/ui` |
| `RATE_LIMIT_PER_MINUTE` | Per-org budget | Abuse protection |
| `ENTERPRISE_RBAC_ENABLED` | `true` | Scoped `ORG_ADMIN`/`BU_MANAGER`/`PROJECT_LEAD` capabilities (ADR-58) |
| `INTERACTIVE_CONTEXT_REQUIRED` | `true` | Interactive APIs require configured CLI session (`409 CLI_CONTEXT_REQUIRED`) |
| `CLI_SESSION_TTL_MINUTES` | Short session TTL (e.g. `120`–`720`) | Hashed `ei_sess_*` session expiry |
| `CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE` | Low budget | Throttles unauthenticated domain discovery |
| `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP` | `false` | Domain match is a discovery hint only; never a role grant |
| `DOCUMENT_STORAGE_BACKEND` | `s3` | Private S3 storage for PDF/DOCX policy originals (ADR-59; `local` only for Compose/demo) |
| `POLICY_DOCS_BUCKET` | `ei-policy-docs-production-<account>` | Versioned, AES-256, public-access-blocked bucket from `infra/aws/policy-docs-bucket.yaml` |
| `S3_REGION` | `us-east-1` | Bucket region |
| `MAX_POLICY_DOC_BYTES` | `10485760` | Max upload size (10 MB) |
| `PRESIGNED_URL_TTL_SECONDS` | `900` | Short-lived presigned GET TTL for org-wide preview/download |

## Deployment steps
1. Build and scan the backend image from `backend/Dockerfile` and the Angular bundle from `ui/Dockerfile` (or `ui` npm build -> static hosting).
2. Initialize the **fresh** database with the single migration `0001_initial_schema.py` as a one-shot job before rolling the API/worker:
   ```bash
   alembic upgrade head
   ```
   Verify RLS policies (`tenant_isolation`) and immutability/append-only triggers on `decision_packages`, `recommendation_anchors`, `approval_decisions`, `authorized_executions`, `policy_documents`, plus enterprise tables (`organization_domains`, `user_identities`, `cli_sessions`, `policy_assignment_selections`) and indexes on `organization_domains`, `cli_sessions`, `memberships`. Chained migrations (`0002`/`0003`) were removed; start from an empty database.
3. Deploy `api` (`SERVICE_ROLE=api`) and `worker` (`SERVICE_ROLE=worker`) as separate deployments from the same image. The worker polls the durable `analyses` / `stage_executions` tables with leases and recovery of expired leases; no message broker is required.
4. Configure readiness/liveness probes: `/health` (liveness), `/ready` (readiness), `/metrics` (scrape).
5. Verify `GET /v1/orchestration/plan` reports `autonomous_apply: false` and generated pipelines contain `terraform plan` only.
6. Provision enterprise identity and context (ADR-58):
   - `ORG_ADMIN` registers and verifies `organization_domains` for the corporate email domain and assigns an approved org-level policy version.
   - Provision verified OIDC identities (`user_identities`) and scoped `memberships` for `ORG_ADMIN`, `BU_MANAGER`, `PROJECT_LEAD` (and `SECURITY_APPROVER` for approvals).
   - Install the CLI in developer/operator environments: `pip install -e cli`, then `ei init --email <user>@<verified-domain> --api https://ei.example.com`. Production `/v1/cli/auth/demo` is disabled; developers authenticate with verified IdP JWTs (`AUTH_MODE=jwt`, `JWT_ISSUER`, `JWT_AUDIENCE`) or OIDC device flow integration before bootstrapping a CLI session. Email-domain discovery is only a hint and never grants a role. Selecting a policy context never mutates policy versions or runs `terraform apply`.

## Security and operations
- **Tenancy:** every request binds `app.current_org_id` before querying; JWT `org`/`org_id` claim or API-key mapping selects the tenant. Cross-tenant analysis/anchor reads return 404 or empty results.
- **RBAC:** legacy roles remain `VIEWER` < `ANALYST` < `APPROVER` < `ADMIN` (approvals and policy approvals require `APPROVER`; cloud connections require `ADMIN`). With `ENTERPRISE_RBAC_ENABLED=true`, scoped roles apply: `ORG_ADMIN` (org, all capabilities), `BU_MANAGER` (business unit and below), `PROJECT_LEAD` (project and below), plus `SECURITY_APPROVER` for requirement publication and policy version approval. Capabilities are enforced server-side with tenant + scope checks; `require_configured_context` blocks interactive domain-intelligence calls until a CLI session context is selected.
- **Policy documents (ADR-59):** original PDF/DOCX bytes live in a private versioned S3 bucket via EC2 instance profile or EKS IRSA, with tenant-prefixed keys and least-privilege IAM; Postgres stores the S3 URL, SHA-256 digest and parsed text/sections. Read/view is org-wide via short-lived presigned URLs; upload, requirement publication and approval are scoped/capability-gated, and approval is never automatic.
- **AI:** provider calls go through the gateway with per-task tier routing, timeouts, cost caps and deterministic mock fallback; all material claims are verified against scoped, fresh evidence before being surfaced as `SUPPORTED`.
- **Apply boundary:** even with `APPLY_ENABLED=true`, apply requires a recorded `APPROVER` decision, plan-fingerprint match, short-lived scoped credentials and append-only audit. Never mount host Docker sockets or long-lived cloud keys into the Terraform worker.
- **Evidence:** unknown/partial/stale/permission-denied states are explicit and never become PASS. Coverage and limitations are returned with every analysis and decision package.
- **Audit:** `/v1/audit-logs` exposes append-only records for analysis creation, finding transitions, exception creation, policy approvals, approval decisions and authorized executions. Ship these to your SIEM.

## CI/CD, UI and extension builds

- **CI** (`.github/workflows/ci.yml`) runs on PRs and `main`: backend `ruff`/`mypy`/`pytest`/contract schema check, Docker build, Angular `npm ci && npm run typecheck && npm run build`, VS Code `npm install && npm test`, CLI install/checks (`pip install -e ./cli`, `ei --help`, `ei doctor --json`, `PYTHONPATH=cli/src pytest -q cli/tests`), and a Docker Compose demo smoke test covering `/ui`, `/v1/analyses`, `/v1/anchors` and `ei init` + `ei anchors pull`. Run the same checks locally with the commands in [docs/run-local.md](run-local.md) §7.
- **UI**: build with `cd ui && npm ci && npm run build`; the API serves `ui/dist/console/browser` at `/ui` when `UI_ENABLED=true` (or host the static bundle separately and set `CORS_ORIGINS` to its exact origin). For hot-reload dev, run `docker compose --profile dev up --build` (`ng serve` on `:4200` proxies to the API).
- **VS Code extension**: `cd ide/vscode && npm install && npm test` (F5 Extension Development Host, or `npx vsce package` to install a `.vsix`). Point it at the production API with `engineeringIntelligence.endpoint`, `organizationId`, `projectId`, `workspaceFingerprint`, and `engineeringIntelligence.token` (verified JWT / CLI session token) set in VS Code user settings; `ei anchors pull --format vscode` writes the non-secret workspace settings including `engineeringIntelligence.inlineDiff.enabled: true`. Developers review inline red (current) / green (suggested) lines and use per-anchor `Accept`/`Reject` or `Accept all in file`; acceptance edits the unsaved editor buffer only and never approves or deploys. Command Palette also provides CLI-equivalent workflows (Context Bootstrap, CLI Context, Doctor, Policy Catalog/Select, Create & Run Assessment, Assessment Status) over direct backend HTTP, offline fallback to `.ei/anchors.json`, and optional shared `.ei/review-decisions.json` via `engineeringIntelligence.decisionsFile` for parity with `ei review`. See [ide/vscode/README.md](../ide/vscode/README.md) and [docs/extension-guide.md](extension-guide.md).
- **Deploy** (`.github/workflows/deploy.yml`) builds/pushes `backend/Dockerfile` to GHCR on `v*` tags or successful `main` CI, packages the UI bundle, VS Code `.vsix` and CLI wheel/sdist, publishes versioned releases on `v*` tags, and rolls out migrations + `api` + `worker` + UI via `scripts/deploy-rollout.sh` with healthcheck and automatic rollback. Demo auto-deploys on `main` CI success when `DEMO_DEPLOY_HOST` is configured; production is gated by required reviewers on the protected `production` environment. Configure repository secrets `DEPLOY_SSH_KEY` (optional `DEMO_DEPLOY_SSH_KEY`) and vars `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PATH` (plus `DEMO_DEPLOY_*` for demo). Run `alembic upgrade head` as a one-shot migration job before the rollout. This workflow never runs `terraform apply` or customer deployment. See [docs/deployment.md](deployment.md) §8.

## Optional adapters
- `GRAPH_BACKEND=neo4j` with `NEO4J_URI`/`NEO4J_USER`/`NEO4J_PASSWORD` for best-effort relationship projection; relational tables remain authoritative.
- `LANGGRAPH_ENABLED=true` for topological stage dependency planning; `stage_executions` remains authoritative.
- Multi-account AWS collection uses read-only STS AssumeRole with external ID and requires explicit account/region/environment mapping before any correlation.

## Rollback
Run `alembic downgrade -1` for the last migration (destructive for newly added tables/columns — take a snapshot first). Rolling back the API/worker images does not change already-produced immutable policy versions, snapshots or decision packages.
