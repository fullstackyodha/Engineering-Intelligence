# Engineering Intelligence

Engineering Intelligence Architecture Design v1.3 as a working modular monolith (FastAPI + SQLAlchemy + PostgreSQL RLS + durable worker), full local Docker Compose demo, Angular web console and IDE-anchored recommendations.

Four domains — Infrastructure Intelligence, Policy Engine, AI Intelligence, Recommendation Engine — share immutable contracts, tenant-scoped identifiers and an 8-stage durable assessment workflow. Every backend recommendation is bound to a `RecommendationAnchor` so the Angular console and VS Code extension can show the exact Terraform file, line range, policy version, diff and evidence where the configured organisation / business unit / project policy requires a change.

## No-autonomous-apply rule

**Automated workflows never run `terraform apply`, automatic merge or autonomous customer deployment.** Validation is proposed-plan inspection plus post-change policy evaluation in isolated disposable workers (no host Docker socket, no long-lived host/cloud credentials, restricted egress). Any apply additionally requires: `APPROVER`/`ADMIN` role, explicit approval decision, plan-fingerprint match, `APPLY_ENABLED=true`, `TERRAFORM_RUNNER=local`, short-lived scoped credentials and append-only audit. Generated CI pipelines are plan-only (`apply_allowed: false`). See [ADR-55](docs/adr/ADR-55.md).

## Quick start (full local demo)

```bash
cp infra/.env.example infra/.env
bash scripts/preflight.sh
cd ui && npm ci && npm run build && cd ..
cd infra && docker compose --profile demo up --build
```

- API + OpenAPI docs + Angular console: http://127.0.0.1:8000 (`/docs`, `/ui`)
- Health/readiness/metrics: `/health`, `/ready`, `/metrics`
- Public v1 API: `/v1/context`, `/v1/analyses`, `/v1/anchors`, `/v1/analyses/{id}/decision-package`, `/v1/approvals`, `/v1/findings`, `/v1/copilot/ask`, `/v1/pipelines/generate`, `/v1/graph/{id}`, `/v1/audit-logs`
- Internal API: `/internal/v1/...`
- Demo tenant: `X-Organization-Id: demo-org`, `X-Actor: alice`, `X-Role: ANALYST` (or `APPROVER` / `ADMIN`); `AUTH_MODE=jwt` supports HS256 Bearer tokens and scoped API keys in production.
- Seed creates org → BU → project → environment → repo/root mapping, loads Stage 3 policies and runs one completed assessment; the seed log prints the `workspace_fingerprint` for the IDE.

Full instructions: [docs/deployment.md](docs/deployment.md) (component-by-component deployment + GitHub Actions) | [docs/run-local.md](docs/run-local.md) | [docs/run-production.md](docs/run-production.md) | [docs/data-model-and-flow.md](docs/data-model-and-flow.md) (all 50 tables, invariants, worked `rds.tf:46` flow) | [cli/README.md](cli/README.md).

## Component user guides (use cases, setup, commands, features)

| Component | Detailed user guide |
| --- | --- |
| Enterprise CLI (`ei`) | [docs/cli-guide.md](docs/cli-guide.md) — use cases, setup, every command/flag (including `ei review` red/green + Accept/Reject), exit codes, enterprise workflow, troubleshooting |
| Angular console (`/ui`) | [docs/ui-guide.md](docs/ui-guide.md) — use cases, session setup, all 9 tabs/fields/actions (including PDF/DOCX **Policy Documents**), end-to-end demo walkthrough, troubleshooting |
| VS Code extension | [docs/extension-guide.md](docs/extension-guide.md) — use cases, install/config, all settings & commands, inline red/green review, CLI-equivalent workflows, security boundary |

**Tech demo and product pitch:** [docs/tech-demo-and-pitch.md](docs/tech-demo-and-pitch.md) — presenter script and handout covering all 50 tables, every component and surface, a scripted live demo, tech stack/infra, worked examples and an end-user guide.

## Setup and runbooks (dev / CI / prod)

| Target | How to bring it up |
| --- | --- |
| Backend (dev/demo) | `cp infra/.env.example infra/.env && bash scripts/preflight.sh && (cd ui && npm ci && npm run build) && (cd infra && docker compose --profile demo up --build)` — Postgres + single fresh Alembic migration (`0001_initial_schema`) + seed + API + worker; `--profile dev` adds hot-reload Angular on `:4200`. |
| Angular console (dev) | `cd ui && npm ci && npm start` (or Compose `--profile dev`); production build `npm run typecheck && npm run build` is served at `/ui` with `UI_ENABLED=true`. |
| VS Code extension | `cd ide/vscode && npm install && npm run compile`, F5 for Extension Development Host or `npx vsce package`; `ei anchors pull --format vscode` writes matching workspace settings; Command Palette includes Context Bootstrap, Doctor, Policy Catalog/Select and Assessment commands. |
| Enterprise CLI | `pip install -e cli` then `ei init --email <user>@<verified-domain> --api <url>`; `ei review` provides terminal red/green Accept/Reject; see [cli/README.md](cli/README.md). |
| CI | `.github/workflows/ci.yml` runs lint/mypy/pytest/schema checks, Docker build, Angular + extension builds, CLI checks and a full Compose demo smoke test. |
| Deployment (all components) | Follow [docs/deployment.md](docs/deployment.md): detailed steps for Postgres, backend, UI, VS Code extension, CLI and GitHub Actions triggers on latest code push. |
| Production | Follow [docs/run-production.md](docs/run-production.md): managed Postgres TLS, `RUNTIME_PROFILE=production`, `AUTH_MODE=jwt`, `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true`, verified org domains/scoped memberships, `alembic upgrade head`, separate `api`/`worker` deployments; `.github/workflows/deploy.yml` pushes GHCR images, builds the UI bundle, packages the VSIX/CLI wheel and rolls out with healthcheck + rollback. |
| Data model & flow | [docs/data-model-and-flow.md](docs/data-model-and-flow.md): the 50 tables grouped chronologically by the lifecycle that fills them (tenancy/identity → scope mapping → policies & documents → assessment stages → graph/evidence → evaluation/findings → AI → recommendations/decision package/anchors → human approval/execution → audit), RLS (30 tables), immutable (9) and append-only (8) triggers, foreign keys, and a worked `demo-org` / `ORG-NET-01` / `rds.tf:46` example. |

## IDE integration (VS Code)

`ide/vscode/` consumes `GET /v1/anchors?workspace_fingerprint=<sha256>` and renders on the exact Terraform lines:
- inline **red (current) / green (suggested)** decorations with `Accept` / `Reject` per anchor and `Accept all N suggestions in this file` (plus `Reject all`), exact-match/line-shift safe and skipping stale or overlapping anchors,
- inline diagnostics with requirement/policy/evidence refs,
- CodeLens with policy scope, version and plan action,
- ghost-text proposed replacement + InlayHint when `inlineDiff.enabled` is `false`,
- Quick Fix / Accept commands editing the **unsaved editor buffer only** (never writes to disk, commits, pushes or applies; destructive suggestions need confirmation),
- recommendation webview with colorized diff, claim-verified advisory AI and embedded console,
- `vscode://file/<path>:<line>` deep links from the console.

The extension auto-computes the same content-addressed SHA-256 workspace fingerprint as the backend (or accepts an explicit override). A mismatched fingerprint never shows stale recommendations. It also offers CLI-equivalent workflows over direct backend HTTP (Context Bootstrap, CLI Context, Doctor, Policy Catalog/Select, Create & Run Assessment, Assessment Status), falls back to cached `.ei/anchors.json` when offline, and can share `.ei/review-decisions.json` Accept/Reject state with `ei review` via `engineeringIntelligence.decisionsFile`. Setup: [ide/vscode/README.md](ide/vscode/README.md), [docs/extension-guide.md](docs/extension-guide.md).

## Enterprise CLI and scoped RBAC

Install `cli/` (`pip install -e cli`) and bootstrap a repository context from your Git email domain:

```bash
ei init --email harshal.solanki@godigitaltc.com   # discovers org + auto-selects approved org policy
ei context show                                    # cached org/BU/project/policy context
ei policy catalog                                  # approved versions and current assignments
ei policy select --scope org --policy ORG-BASELINE --version v1.0
ei scan create --wait                              # requires configured context
ei review                                          # red/green inline terminal review + Accept/Reject
ei review accept 1 --dry-run                       # exact-match edit preview (working tree by default)
ei anchors pull --format vscode                    # repo-local IDE anchors + VS Code settings
ei doctor                                          # Git email, auth, context, fingerprint checks
```

Enable `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true` and `AUTH_MODE=jwt` to require a configured CLI session before interactive domain-intelligence calls (`409 CLI_CONTEXT_REQUIRED`). Roles are `ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD` (scoped to org/BU/project); a verified email domain is a discovery hint only, never a role grant. Selecting an approved policy context never mutates policy versions or deploys infrastructure. See [ADR-58](docs/adr/ADR-58.md).

## Policy documents (PDF/DOCX → private S3 → parsed Postgres)

Upload `.pdf` / `.docx` policy documents in `/ui` → **Policy Documents** (10 MB cap, magic-byte validation, encrypted/scanned PDFs rejected). Originals are stored in a private, versioned, AES-256 S3 bucket under `orgs/<org>/policies/<policy_key>/<version_id>_<filename>` (local filesystem adapter `DOCUMENT_STORAGE_BACKEND=local` for Compose); Postgres stores `s3_url`, `s3_bucket`, `s3_key`, SHA-256 `content_hash`, `parsed_text` and exact-location `parsed_sections`, and feeds them into the existing policy pipeline. Every upload creates an unapproved `DRAFT` version with advisory AI extraction; human-reviewed normalized requirements must be published before explicit `DRAFT → APPROVED` approval. **Read/view is org-wide** for any authenticated member; upload (by scope), requirement publication and approval are role-gated. Preview/download uses short-lived presigned S3 GET URLs (`PRESIGNED_URL_TTL_SECONDS`). The CLI offers read-only `ei policy documents list`. Only one migration is maintained: `backend/alembic/versions/0001_initial_schema.py` — recreate the DB volume when the schema changes. See [docs/ui-guide.md](docs/ui-guide.md) §3.8, [docs/deployment.md](docs/deployment.md) and [ADR-59](docs/adr/ADR-59.md).

**CLI ↔ IDE parity:** `ei review` renders the same red strikethrough / green `+` line diff and uses the same exact-match, line-shift-safe edit planner as the VS Code extension (`cli/src/ei/diff.py` mirrors `ide/vscode/src/diff.ts`). CLI Accept edits the working tree only (no commit/push/approval/apply; `--dry-run`, `--patch` and `--buffer` opt-outs); IDE Accept edits the unsaved buffer only. Both can share fingerprint-keyed Accept/Reject decisions via `.ei/review-decisions.json` (`engineeringIntelligence.decisionsFile`). Governance actions (scope mapping, decision package, approvals, findings, Copilot, pipelines, audit) remain in the Angular console.

## Local backend checks

```bash
cd backend
pip install -e ".[dev]"
alembic upgrade head
pytest -q
ruff check . && ruff format --check . && mypy app
python -m app.shared.contracts.export_schemas --check
```

CI (`.github/workflows/ci.yml`) runs lint, type check, pytest, contract schema export check, Angular build + VS Code extension compile, and a full `--profile demo` Docker Compose smoke test verifying `/ui`, `/v1/analyses`, `/v1/anchors` and the `rds.tf:46` `ORG-NET-01` anchor. Deploy (`.github/workflows/deploy.yml`) publishes GHCR sha/semver tags to the protected `production` environment with healthcheck and rollback. Kubernetes manifests for separated api/worker/migrate deployments live in `infra/k8s/`.

## Task-based model routing (§7.1)

`ModelRouter` maps all seven `AITask`s to three tiers and supports `deterministic_mock`, `openai_compatible`, `anthropic`, `azure_openai` and `bedrock` providers (`ADR-29`, `ADR-57`):

```json
{"POLICY_REQUIREMENT_EXTRACTION": {"model": "fast-model"}, "TRADEOFF_ANALYSIS": {"model": "reasoning-model", "max_tokens": 2500}}
```

Overrides are validated strictly and clamped by global `LLM_MAX_TOKENS`, `LLM_TIMEOUT_SECONDS` and `LLM_MAX_COST_USD` ceilings. Routing decisions are logged as `ai_task_routed`; `AITaskRun.model_version` records the exact model returned by the provider.

## Advisory AI and claim verification

The `ai_recommendation_enrichment` stage and Architecture Copilot run through the task-based `ModelRouter`. Material claims are independently verified against scoped, fresh evidence (`SUPPORTED` / `PARTIALLY_SUPPORTED` / `UNSUPPORTED`); non-SUPPORTED claims, prompt-injection directives and secret-bearing text are discarded. `validation.status`, `preferred_option_id`, `plan_actions`, policy outcomes, patches and candidate `validation_status` remain deterministic; provider failure only records a retryable warning. `SOURCE_STATIC` analyses always carry explicit coverage warnings.

## Stage gates and decisions

| Stage | Outcome | Exit gate |
| --- | --- | --- |
| 1 — Architecture foundation | Trusted, versioned infrastructure/evidence contract and safe, scoped Terraform analysis boundary | Team can state what each analysis mode proves, trace every graph edge and finding to evidence, and explain all coverage gaps |
| 2 — Decision engine correctness | Deterministic policy decisions, stable finding identity, evidence-grounded AI results, safe remediation validation | Known-answer tests prove policy resolution, claim verification, risk priority and proposed-change validation |
| 3 — End-to-end proof | Repeatable security assessment on known Terraform fixtures and a known policy baseline; no apply | Same fixture produces expected findings and policy outcomes, and a proposed fix validates without unintended destructive actions |

Accepted decisions: [docs/adr/INDEX.md](docs/adr/INDEX.md) (including [ADR-54](docs/adr/ADR-54.md)–[ADR-59](docs/adr/ADR-59.md) for the public API/console/IDE anchors, human-authorized apply, full Compose demo, optional adapters, enterprise CLI/RBAC and private-S3 PDF/DOCX policy document ingestion). Open items: [docs/open_questions.md](docs/open_questions.md).
