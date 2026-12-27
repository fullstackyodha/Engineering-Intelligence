# Engineering Intelligence Angular Console (`/ui`) — User Guide

The Angular console is the browser-based governance surface for Engineering Intelligence v1.3. It provides an end-to-end view from explicit org / BU / project / environment / repository mapping through assessments, IDE-anchored recommendations, decision packages, human approval, findings triage, advisory Copilot, plan-only pipelines and an append-only audit log.

> **Security boundary:** The console never runs `terraform apply` on its own. `APPROVER`/`ADMIN` role plus an explicit approval decision are required; `APPLY` additionally requires server-side enablement, a plan-fingerprint match and an audit record. Unknown or partial coverage never becomes `PASS`, and AI statements are advisory and claim-verified.

Companion docs: [docs/run-local.md](run-local.md), [docs/cli-guide.md](cli-guide.md), [docs/extension-guide.md](extension-guide.md), [docs/deployment.md](deployment.md), [docs/run-production.md](run-production.md).

---

## 1. Use cases

| Use case | Where in the console |
| --- | --- |
| Define and inspect tenant scope mapping | **Overview** → explicit org / BU / project / environment / repository mapping; **Current context** JSON |
| Run an assessment and check coverage/limitations | **Overview** → Assessments table + `Create & run` |
| Review policy violations at exact Terraform lines | **Anchors & IDE** → fingerprint-filtered anchors, unified diff, `Open in VS Code` deep link |
| Evaluate options, patches, validation outcomes and AI claims | **Decision Package** → policy outcomes, options, claim-verified AI statements, post-change outcomes |
| Record a human approval and execute PR or explicitly authorized APPLY | **Approvals** → `Approve option`, `Execute authorized decision` |
| Triage findings over time | **Findings** → status transitions (`OPEN`, `ACCEPTED_RISK`, `FALSE_POSITIVE`) |
| Ask evidence-grounded architecture questions | **Copilot** (advisory only) |
| Generate a CI workflow that never auto-applies | **Pipelines** (plan-only, `apply_allowed: false`) |
| Upload PDF/DOCX policy documents and read the org document library | **Policy Documents** → private S3 originals, parsed text, advisory AI draft, human requirement publication and approval |
| Investigate who did what and why | **Audit** → append-only `/v1/audit-logs` view |

---

## 2. Setup and access

### Served by the backend (recommended / production)
The FastAPI container serves the built console at **`/ui`** when `UI_ENABLED=true` and `UI_DIST=/ui/dist/console/browser` (set in `infra/.env.example` and `infra/k8s/configmap.yaml`).

```bash
# 1. Build the Angular app
cd ui
npm ci
npm run typecheck
npm run build          # -> ui/dist/console/browser (mounted read-only into api at /ui)
cd ..

# 2. Start the stack (see docs/run-local.md)
cp infra/.env.example infra/.env
bash scripts/preflight.sh
cd infra && docker compose --profile demo up --build -d
```

Open **http://127.0.0.1:8000/ui** (or `https://<your-domain>/ui` on AWS Demo / Production). On first load, leave **API endpoint** blank so the app calls the same origin.

### Local Angular dev server (hot reload)
```bash
cd ui
npm ci
npm start              # ng serve --proxy-config proxy.conf.json --port 4200
```
`proxy.conf.json` forwards `/v1`, `/internal`, `/health`, `/ready` and `/metrics` to `http://127.0.0.1:8000`, so leave **API endpoint** blank at http://127.0.0.1:4200. You can also run `docker compose --profile dev up --build` to start the dev-server container on `:4200`.

### Session bar (top of every tab)
| Field | Default | Purpose |
| --- | --- | --- |
| `API endpoint` | blank (same origin) | Optional override, e.g. `http://127.0.0.1:8000` |
| `Organization` | `demo-org` | Sent as `X-Organization-Id` |
| `Actor` | `alice` | Sent as `X-Actor` |
| `Role` | `ANALYST` (`VIEWER` / `ANALYST` / `APPROVER` / `ADMIN` / `SECURITY_APPROVER` / `PROJECT_LEAD` / `BU_MANAGER` / `ORG_ADMIN`) | Sent as `X-Role`; gates approvals and policy document management server-side |
| `JWT (production)` | blank | Optional `Authorization: Bearer <token>` |
| `Apply session` button | — | Saves the session to browser `localStorage` (`ei-console-config`) and reloads the overview |

> **Important deployment note:** In JWT / enterprise mode, set `JWT (production)` and rely on server-side RBAC capabilities rather than the role dropdown (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`, plus `SECURITY_APPROVER` for approval/requirement publication); do not use a shared browser profile for privileged approvals. Session settings are kept in browser `localStorage` (`ei-console-config`). `CORS_ORIGINS` must list the exact HTTPS origin when calling a cross-origin API, and must allow the S3 bucket origin for presigned document downloads.

---

## 3. Features in detail (tab by tab)

The console is organized as lazy routes under `/ui/overview`, `/ui/anchors`, `/ui/decision-package`, `/ui/approvals`, `/ui/findings`, `/ui/copilot`, `/ui/pipelines`, `/ui/policy-documents` and `/ui/audit` (`ui/src/app/app.routes.ts`), with feature containers under `ui/src/app/features/` and shared infrastructure under `ui/src/app/core/`.

All API calls use the headers attached by `sessionHeadersInterceptor` from `SessionService`: `X-Organization-Id`, `X-Actor`, `X-Role`, plus `Authorization: Bearer <token>` when provided. External presigned S3 URLs never receive console auth headers. `apiErrorInterceptor` shows errors in the red banner at the top of `<main>`; successful actions show the green notice banner.

### 3.1 Overview
**Cards:** *Explicit organisation / business unit / project / environment / repository mapping* and *Assessments*.

- **Save mapping** (`createScope()`) posts to:
  - `POST /v1/scope/business-units` (`key`, `name`)
  - `POST /v1/scope/projects` (`key`, `name`, `business_unit_key`)
  - `POST /v1/scope/environments` (`key`, `project_key`, `account_ids: ['111122223333']`, `regions: ['us-east-1']`)
  - `POST /v1/scope/repositories` (`key`, `project_key`, `root_path`)
  - Defaults: `demo-platform` / `stage3-project` / `production` / `demo-infra` / `stage3_ecs_alb_rds`.
- **Current context** shows the JSON from `GET /v1/context` (tenant scope resolution + effective policy context).
- **Assessments** fields: `Project` (`stage3-project`), `Snapshot root (local demo)` (`/fixtures/stage3_ecs_alb_rds`), `Mode` (`SOURCE_STATIC`, `TERRAFORM_PLAN`, `AWS_OBSERVED`), and `Create & run` (`POST /v1/analyses` with `run_async: false`).
- Table columns: `Analysis`, `Project`, `Status`, `Mode`, `Workspace fingerprint`, `Open`. Clicking **Inspect** selects that analysis across the Anchors, Decision Package, Approvals, Copilot and Pipelines tabs and jumps to **Anchors & IDE**.
- On load (`WorkspaceStateService.refresh()`), the first analysis's fingerprint is automatically adopted into the session's `Workspace fingerprint` if it is blank, and pre-filled in the **Anchors & IDE** filter.

### 3.2 Anchors & IDE
**Card:** *IDE-anchored recommendations* — binds a policy requirement to the exact Terraform file, line range, workspace fingerprint, Terraform address and verified advisory context.

- Filters: `Workspace fingerprint` (adopted from the session/analysis), `Analysis ID (optional)`, `File path (optional)`, `Preferred only` (`Yes`/`No`, default `Yes`). `Fetch anchors` (also triggered when the tab opens) calls `GET /v1/anchors?workspace_fingerprint=...&analysis_id=...&file_path=...&preferred_only=...`.
- Each anchor card displays:
  - Badges: `requirement_id`, `policy_scope`, `policy_version_id`, `PREFERRED` (when applicable), `tf_address`, `plan_action`, `validation_status`.
  - **Open in VS Code: `<file>:<line>`** deep link built as `vscode://file/<encoded-abs-path>:<line_start>` (requires the VS Code extension's `vscode://` handler registered on the workstation).
  - Metadata line: org, BU, project, env, option ID, finding ID, workspace fingerprint.
  - Summary + **Proposed change (lines N–M)** with `unified_diff` (`before_text` → `after_text`).
  - **Advisory context** list: `Assumption`, `AI assumption (advisory)`, `Evidence gap`, `Reviewer question` — explicitly never authoritative evidence.
- If no anchors match, set the workspace fingerprint from a completed assessment and fetch again.

### 3.3 Decision Package
**Card:** *Decision package · `<analysis_id>`* — `Analysis ID` + `Load` calls `GET /v1/analyses/{id}/decision-package` (auto-loaded when `Inspect` is clicked).

Displays:
- **Validation banner**: `validation.status` (`TERRAFORM_VALIDATED` green / `STATIC_ASSESSED` amber), `stage`, `destructive`, and `recommendation.preferred_option_id`.
- **Policy outcomes** table: `Requirement`, `Scope`, `Outcome` (`PASS` green, `FAIL` red, anything else amber — unknown/partial never PASS).
- **Options**: each `option_id` with `PREFERRED` badge, `validation_status`, summary, matching `unified_diff` patch from `patches[]`, and advisory lists (`ai_assumptions`, `evidence_gaps`, `reviewer_questions`). The preferred option ID is pre-filled into the Approvals tab.
- **Claim-verified AI statements**: `verification_status` badge (`SUPPORTED` green / other amber) + `claim_text`.
- **Post-change policy outcomes & plan actions**: raw JSON of `validation.post_change_policy_outcomes` and `validation.plan_actions`.

### 3.4 Approvals
**Card:** *Human approval & authorized execution* — requires `APPROVER`/`ADMIN` role.

1. **Approve option**: fields `Analysis ID`, `Option ID` (pre-filled from decision package), `Plan fingerprint (optional)`, `Reason` (default `Reviewed by engineering approver`). Calls `POST /v1/analyses/{analysis_id}/approvals` with `option_id`, `plan_fingerprint`, `reason`; the returned approval ID is copied into the execution form and `loadAudit()` refreshes the audit table.
2. **Execute authorized decision**: fields `Approval ID`, `Mode` (`PR` default, or `APPLY`). Calls `POST /v1/approvals/{approval_id}/execute` with `{ "mode": ... }` and prints the JSON response.

PR patch artifacts and plan-only pipelines are generated by default. `APPLY` requires explicit server-side enablement (`APPLY_ENABLED=true`), a plan-fingerprint match and audit; the console cannot bypass these checks.

### 3.5 Findings
**Card:** *Findings lifecycle* — `Refresh` calls `GET /v1/findings`.

Table columns: `Finding` (fingerprint), `Rule family`, `Title`, `Status`, `Transition`. Type a target status (`OPEN`, `ACCEPTED_RISK`, `FALSE_POSITIVE`) and click **Apply** to call `POST /v1/findings/{id}/transition` with `{ "to_status": ..., "reason": "Console triage" }`, then refresh the table.

### 3.6 Copilot
**Card:** *Architecture Copilot (advisory only)* — `Analysis ID` + `Question` (default: *"Why is ORG-NET-01 failing and what evidence is missing?"*) + `Ask` calls `POST /v1/copilot/ask` and renders the JSON response.

Answers are grounded in scoped, fresh evidence and claim-verified; coverage warnings are surfaced when the analysis is static-only. AI never supplies authoritative evidence or autonomous approval.

### 3.7 Pipelines
**Card:** *Deployment pipeline builder (plan-only)* — `Analysis ID`, `Repository` (default `acme/infra`), `Generate workflow` calls `POST /v1/pipelines/generate` and renders `apply_allowed` plus `workflow_yaml`. Generated workflows are plan-only (`apply_allowed: false`); no autonomous apply.

### 3.8 Policy Documents
**Card:** *Upload policy document (PDF or DOCX only)* — multipart `POST /v1/policy-documents` with `file`, `policy_key`, `version`, `scope_type` (`ORG` / `BUSINESS_UNIT` / `PROJECT` / `ENVIRONMENT`), `scope_key`, and optional `change_summary`.

- Only `.pdf` and `.docx` up to `MAX_POLICY_DOC_BYTES` (default 10 MB) are accepted; the server checks magic bytes and rejects encrypted/scanned PDFs with no extractable text.
- Original bytes are stored in a **private, versioned S3 bucket** (`orgs/<org>/policies/<policy_key>/<version_id>_<filename>`, AES-256, public access blocked; local filesystem under `ARTIFACT_ROOT/policy-docs` when `DOCUMENT_STORAGE_BACKEND=local`). Postgres stores `s3_url`, `s3_bucket`, `s3_key`, `content_hash`, `parsed_text` and `parsed_sections`.
- Every upload creates an unapproved **DRAFT** `PolicyVersion` plus an append-only `PolicyDocument` row. Duplicate content for the same policy is rejected (`409 DUPLICATE_POLICY_DOCUMENT`).
- Upload capability is scoped: `ORG` → `ORG_ADMIN`, `BUSINESS_UNIT` → `BU_MANAGER`, `PROJECT`/`ENVIRONMENT` → `PROJECT_LEAD` (or above).

**Card:** *Organization policy document library* — `GET /v1/policy-documents` with optional `scope_type`, `scope_id`, `policy_key`, `status` filters. **Read access is org-wide**: any authenticated member (`VIEWER` and above) in the tenant sees document metadata, S3 references, parsed text and original bytes.

| Action | API | Access |
| --- | --- | --- |
| `Parsed content` | `GET /v1/policy-documents/{id}` → parsed text, exact-location sections, advisory AI draft | Org-wide read |
| `Preview` / `Download` | `GET /v1/policy-documents/{id}/download?inline=true\|false` → short-lived presigned S3 GET (`PRESIGNED_URL_TTL_SECONDS`, default 900 s), or authenticated `/content` in local mode | Org-wide read |
| `Publish draft requirements` | `PUT /v1/policies/{version_id}/requirements` with a validated JSON array of `PolicyRequirement` objects bound to `source_provenance.document_id` | `SECURITY_APPROVER` / `ORG_ADMIN` at the document's scope |
| `Approve version` | `POST /v1/policies/{version_id}/approve` with a human `reason` | `SECURITY_APPROVER` / `ORG_ADMIN`; never automatic |

Approval is a one-way `DRAFT → APPROVED` transition on an immutable version, permitted only after validated requirements are published. The AI extraction shown in the parsed-content drawer is **advisory only**; authoritative evaluation always uses the human-reviewed, approved normalized requirements. Approved versions become effective only when assigned at an org/BU/project/environment scope.

### 3.9 Audit
**Card:** *Append-only audit log* — `Refresh` calls `GET /v1/audit-logs`. Table columns: `When`, `Action`, `Actor`, `Resource` (`resource_type:resource_id`), `Reason`. Every scope change, policy document upload, requirement publication, approval, execution and finding transition is recorded here.

---

## 4. End-to-end walkthrough (seeded local demo)

Prerequisite: start the stack as in [docs/run-local.md](run-local.md). The seed creates `demo-org → demo-platform → stage3-project → production`, verified domain `godigitaltc.com`, Stage 3 policies, and one `COMPLETED` analysis with the seeded fingerprint `1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8`.

1. Open `http://127.0.0.1:8000/ui`. Leave **API endpoint** blank; keep `demo-org` / `alice` / `ANALYST`; click **Apply session**.
2. **Overview** → confirm **Current context** and the seeded analysis row. Click **Inspect**; the fingerprint auto-populates in the session bar.
3. **Anchors & IDE** → locate `ORG-NET-01` on `rds.tf:46`; review the unified diff and advisory context; use **Open in VS Code: rds.tf:46** or [docs/extension-guide.md](extension-guide.md).
4. **Decision Package** → review policy outcomes, preferred option, patches, claim-verified AI statements and post-change outcomes.
5. **Approvals** → set **Role** to `APPROVER` in the session bar and click **Apply session**; click **Approve option**; then **Execute authorized decision** with `Mode: PR`.
6. **Findings** → refresh and try a triage transition.
7. **Copilot** → ask about missing evidence; **Pipelines** → generate the plan-only workflow (`apply_allowed: false`).
8. **Policy Documents** → upload a `.pdf` or `.docx` file as `ORG_ADMIN`, inspect the parsed text and advisory AI draft, preview/download the original via short-lived presigned link, paste the human-reviewed `PolicyRequirement` JSON, publish draft requirements, then approve the version explicitly. Switch **Role** to `VIEWER` to verify org-wide read works while upload/publish/approve are denied.
9. **Audit** → refresh and verify the recorded actions (`policy_document_uploaded`, `policy_requirements_published`, `policy_version_approved`), actor, resources and reasons.

---

## 5. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Red banner `Cannot reach API at ...` | Backend not running, wrong endpoint, or CORS blocked. Same-origin `/ui` needs no endpoint; cross-origin calls require the exact HTTPS origin in `CORS_ORIGINS`. |
| Empty tables / `403` | Check `Organization`, `Actor`, `Role`, `JWT`, and the tenant's scoped memberships. With PostgreSQL FORCE RLS, direct DB queries need `SET app.current_org_id = 'demo-org';` — see [docs/run-local.md](run-local.md). |
| `No anchors matched` | Fingerprint is blank or stale after Terraform edits. Copy the current `workspace_fingerprint` from the **Overview** table, or re-run `ei scan create --wait` and `ei anchors pull --format vscode` ([docs/cli-guide.md](cli-guide.md)). |
| `Open in VS Code` link does nothing | VS Code `vscode://file` handler not registered on this machine, or the file path is not accessible locally. |
| `Approve option` / `APPLY` rejected | Switch to a role with `APPROVER`/`ADMIN` capability in enterprise mode; `APPLY` also requires `APPLY_ENABLED=true`, a matching `plan_fingerprint` and audit trail. |
| Session settings lost on reload | Expected: browser `localStorage` (`ei-console-config`). Click **Apply session** to store changes; clear site data to reset. |
| `400 Only .pdf and .docx policy documents are supported` / `PDF contains no extractable text` | Upload a text-based PDF or DOCX (not `.md`, `.txt`, `.doc`, encrypted or scanned image-only PDF). Max size 10 MB by default. |
| `403` on upload, publish or approve | Read is org-wide, but mutations are role- and scope-gated. Use `ORG_ADMIN` for ORG uploads, `SECURITY_APPROVER`/`ORG_ADMIN` for requirement publication and approval, or set `JWT (production)` in enterprise mode. |
| Presigned preview/download fails | Verify `POLICY_DOCS_BUCKET`, `S3_REGION`, instance profile / IRSA permissions, `AllowedCorsOrigin` on the S3 bucket, and `PRESIGNED_URL_TTL_SECONDS`; presigned URLs expire. |
