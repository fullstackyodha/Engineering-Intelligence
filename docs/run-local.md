# Running Engineering Intelligence locally (full demo)

This runbook starts the complete local stack: PostgreSQL (RLS + immutability triggers), Alembic migrations, FastAPI (`/internal/v1`, `/v1`, `/ui`), durable stage worker, seeded Stage 3 assessment, and the Angular console + VS Code extension integration.

For AWS/dev/production deployment of each component and GitHub Actions triggers, see [docs/deployment.md](deployment.md).

For component-specific use cases, setup steps, commands and feature details, see the user guides: [CLI](cli-guide.md) · [Angular console](ui-guide.md) · [VS Code extension](extension-guide.md).

## Prerequisites
- Docker Engine + Docker Compose v2 (`bash scripts/preflight.sh` verifies daemon, Compose and guardrails)
- Node.js 20+ (only to build/hot-reload the Angular console and VS Code extension)
- Python 3.12+ (local lint/test commands and the `ei` CLI)

> The no-apply rule is unchanged: `APPLY_ENABLED=false` and `TERRAFORM_RUNNER=none` by default. Human approval plus `APPLY_ENABLED=true` is required for any apply, and generated pipelines are plan-only.

## 1. Build the Angular console
```bash
cd ui
npm ci
npm run build        # outputs ui/dist/console/browser, mounted read-only into api at /ui
```

## 2. Start the demo stack
```bash
cp infra/.env.example infra/.env
bash scripts/preflight.sh
cd infra
docker compose --profile demo up --build
```
On first boot: `postgres` → `migrate` (`alembic upgrade head` — the **single** fresh-database migration `0001_initial_schema.py`, which creates all tables, tenant RLS, immutability/append-only triggers and indexes) → `seed` (org/BU/project/env/repo mapping, verified `godigitaltc.com` domain, Stage 3 policies and one completed assessment) → `api` + `worker`. If you have an older database volume, recreate it (`docker compose --profile demo down -v`) because chained migrations were removed.

`DOCUMENT_STORAGE_BACKEND=local` is the Compose default: uploaded PDF/DOCX policy documents are saved under the `ei_artifacts` volume at `policy-docs/orgs/<org>/policies/<policy_key>/...` with `s3_url` recorded as `local://...`, and served through authenticated `/v1/policy-documents/{id}/content` links. Set `DOCUMENT_STORAGE_BACKEND=s3` and `POLICY_DOCS_BUCKET` to store originals in private S3 instead (see [docs/deployment.md](deployment.md) §2.2).

The seed logs the exact `workspace_fingerprint` of the Terraform snapshot used for the demo; copy it into the VS Code extension settings (or let `ei anchors pull --format vscode` write it) to see inline recommendations on the exact lines.

To exercise enterprise CLI/RBAC mode locally (while keeping trusted-header demo checks working), add to `infra/.env`:

```env
ENTERPRISE_RBAC_ENABLED=true
INTERACTIVE_CONTEXT_REQUIRED=true
```

For full JWT mode, also set `AUTH_MODE=jwt`, `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` (see [docs/run-production.md](run-production.md)); demo CLI login remains available while `RUNTIME_PROFILE=local`.

## 3. Verify
```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
curl -fsS -H 'X-Organization-Id: demo-org' -H 'X-Role: ANALYST' \
  http://127.0.0.1:8000/v1/analyses
```
- Angular console: http://127.0.0.1:8000/ui
- OpenAPI docs: http://127.0.0.1:8000/docs
- Anchors for the IDE:
  `GET /v1/anchors?workspace_fingerprint=<fingerprint>&preferred_only=true`
  with headers `X-Organization-Id: demo-org`, `X-Role: ANALYST`.

## 4. Enterprise CLI and IDE integration (VS Code)
1. Install the CLI: `pip install -e cli` (see [cli/README.md](../cli/README.md)).
2. Bootstrap from the seeded Git email domain and pull anchors:
   ```bash
   ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000 \
     --path fixtures/stage3_ecs_alb_rds
   ei policy catalog --path fixtures/stage3_ecs_alb_rds
   ei policy documents list --path fixtures/stage3_ecs_alb_rds   # read-only org PDF/DOCX catalog
   ei review --path fixtures/stage3_ecs_alb_rds --no-color
   ei review status --path fixtures/stage3_ecs_alb_rds
   ei anchors pull --format vscode --path fixtures/stage3_ecs_alb_rds
   ```
   This writes `.ei/context.json`, `.ei/anchors.json` and merges `engineeringIntelligence.*` settings into `fixtures/stage3_ecs_alb_rds/.vscode/settings.json`. `ei review` renders the same red strikethrough / green `+` lines as the IDE; `ei review accept 1 --dry-run` previews the exact-match edit, `ei review accept 1` edits the working tree only (no commit/push/approval/apply), and `ei review clear` resets `.ei/review-decisions.json`. In JWT mode, also set `engineeringIntelligence.token` in VS Code **user** settings (never commit tokens).
3. `cd ide/vscode && npm install && npm test`, then press F5 in VS Code (Extension Development Host), or `npx vsce package` and install the `.vsix`.
4. Open `fixtures/stage3_ecs_alb_rds/rds.tf`. On `rds.tf:46` (`ORG-NET-01` / `aws_security_group_rule.db_ingress_bad`) the current `cidr_blocks = ["0.0.0.0/0"]` line appears in **red (strikethrough)** plus a **green** `+ source_security_group_id = aws_security_group.ecs_tasks.id` inline suggestion, with `Accept` / `Reject` CodeLens above the line and `Accept all N suggestions in this file` at the top of the file. Accepting edits the unsaved editor buffer only (no disk write, commit, push or apply); `Engineering Intelligence: Clear Accept/Reject Decisions` resets the review state. Set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` to share decisions with `ei review`.
   Command Palette also provides CLI-equivalent workflows over direct backend HTTP: `Bootstrap Context (Org Discovery)`, `Show CLI Context`, `Doctor (Readiness Check)`, `Policy Catalog`, `Select Approved Policy`, `Create & Run Assessment` and `Assessment Status`.

## 5. Demo user journey (enterprise E2E)
1. **Context & scope** — Console shows `demo-org → demo-platform → stage3-project → production` with explicit repository/root mapping (ADR-047).
2. **Assessment** — Create an analysis for `/fixtures/stage3_ecs_alb_rds`; the worker dispatches 8 durable stages with leases, retries and cancellation.
3. **Evidence & coverage** — Inspect `INSUFFICIENT_EVIDENCE` outcomes and coverage gaps; unknown/partial coverage never becomes PASS.
4. **IDE recommendations** — Open `rds.tf:46` in VS Code; see the red current line / green suggested line for `ORG-NET-01`, the `Accept` / `Reject` / `Accept all in file` actions, colorized diff, AI assumptions/evidence gaps, and buffer-only edits (never auto-commits/applies).
5. **Policy documents** — In `/ui` → **Policy Documents**, upload a `.pdf` or `.docx` as `ORG_ADMIN`; inspect the parsed text and advisory AI extraction, publish human-reviewed requirements and approve the draft version explicitly. Switch to `VIEWER` to confirm org-wide read while mutations remain role-gated.
6. **Approval** — Switch role to `APPROVER`; review the decision package, approve the preferred option (fingerprint-bound), and generate a PR patch artifact or a plan-only pipeline.
7. **Audit** — Verify every transition, upload, approval and execution in `/v1/audit-logs`.

## 6. Dev / optional profiles
```bash
docker compose --profile dev up --build          # adds Angular dev server on :4200 (ng serve proxy -> api)
docker compose --profile graph up -d neo4j       # optional Neo4j GraphStore projection
docker compose --profile isolated run --rm terraform_worker version  # isolated Terraform CLI
```

## 7. Local backend / UI / extension / CLI checks (no Docker required)
```bash
# Backend
cd backend
pip install -e ".[dev]"    # or pip install -r requirements.txt + ruff + mypy
alembic upgrade head
pytest -q
ruff check . && ruff format --check . && mypy app
python -m app.shared.contracts.export_schemas --check
cd ..

# Angular console + VS Code extension (CI runs the same commands)
(cd ui && npm ci && npm run typecheck && npm run build)
(cd ide/vscode && npm install && npm test)

# Enterprise CLI (including diff/review parity tests)
pip install -e cli
PYTHONPATH=cli/src py -3 -m pytest -q cli/tests
ei --help && ei doctor --json
python -m compileall -q cli/src/ei
```

The same checks run in `.github/workflows/ci.yml`, plus a full Compose demo smoke test including `ei init` and `ei anchors pull`.
