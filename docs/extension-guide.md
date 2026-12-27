# Engineering Intelligence VS Code Extension — User Guide

The VS Code extension displays backend policy recommendations **on the exact Terraform lines** where the configured organisation / business unit / project policy requires a change. It turns anchor data from `/v1/anchors` into an inline red (current) / green (suggested) review with per-anchor `Accept` / `Reject`, `Accept all in file`, diagnostics, Quick Fixes and a detailed recommendation webview.

> **Security boundary:** `Accept` applies edits to the **unsaved editor buffer only** — nothing is written to disk, committed, pushed, approved or deployed. The extension has no approval or `terraform apply` capability. Anchors are tenant-scoped and only returned for the exact analysed workspace fingerprint; stale fingerprints show no suggestions.

Companion docs: [docs/run-local.md](run-local.md), [docs/cli-guide.md](cli-guide.md), [docs/ui-guide.md](ui-guide.md), [ide/vscode/README.md](../ide/vscode/README.md), [ADR-55](adr/ADR-55.md).

---

## 1. Use cases

| Use case | What the extension does |
| --- | --- |
| Review policy failures in context | Renders red strikethrough on violating Terraform lines plus green `+` suggested replacement inline, without leaving VS Code. |
| Accept or reject individual recommendations | Per-anchor `Accept` / `Reject` CodeLens and Quick Fix; `Accept all N suggestions in this file` / `Reject all` at the top of the file. |
| Edit safely before committing | Buffer-only edits, line-shift-safe relocation by `before_text` block, explicit warnings for stale or overlapping anchors, and confirmation for destructive suggestions. |
| Understand why a change is proposed | Inline diagnostics with requirement/scope/version/Terraform address/plan action and evidence refs; recommendation webview with colorized diff, advisory context and embedded console. |
| Jump between IDE and console | `vscode://file/<abs-path>:<line_start>` deep links from the Angular console; status bar summary of pending / accepted / rejected anchors. |
| Run CLI-equivalent workflows without leaving VS Code | Bootstrap org/BU/project context, show CLI context, run Doctor, browse/select approved policy versions, create/run and inspect assessments — all via direct backend HTTP. |
| Work offline and share decisions with the CLI | Falls back to cached `.ei/anchors.json` (written by `ei anchors pull --format vscode`) when the API is unreachable; optionally shares `.ei/review-decisions.json` Accept/Reject state with `ei review`. |

---

## 2. Setup

### Prerequisites
- VS Code `^1.90.0`
- Node.js 20+ (to compile/package the extension)
- A running Engineering Intelligence backend with an analysed Terraform snapshot ([docs/run-local.md](run-local.md))

### Option A — Development (F5 Extension Development Host)
```bash
cd ide/vscode
npm install
npm run compile       # or npm test to compile + run node --test out/diff.test.js
```
Press **F5** in VS Code to launch an Extension Development Host, then open the Terraform root folder (e.g. `fixtures/stage3_ecs_alb_rds`) and `rds.tf`.

### Option B — Package and install `.vsix`
```bash
cd ide/vscode
npm install
npm test              # compiles TS and runs 5 inline-diff unit tests
npx vsce package      # produces engineering-intelligence-1.3.0.vsix
```
Install the `.vsix` via **Extensions → `...` → Install from VSIX...**.

### Option C — Bootstrap settings with the enterprise CLI (recommended)
```bash
pip install -e cli
cd fixtures/stage3_ecs_alb_rds
ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000
ei anchors pull --format vscode
```
`ei anchors pull --format vscode` writes `.ei/anchors.json` and merges non-secret `engineeringIntelligence.*` keys (endpoint, organization/project, actor/role, workspace fingerprint, `inlineDiff.enabled: true`) into `<repo>/.vscode/settings.json`. See [docs/cli-guide.md](cli-guide.md) for all flags.

### Enterprise / production mode
With `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true` and `AUTH_MODE=jwt`:
1. Run `ei init` first to select the org/BU/project scope and approved policy context ([docs/cli-guide.md](cli-guide.md)).
2. Set `engineeringIntelligence.token` in VS Code **User settings** (never in workspace settings, never committed) to the verified JWT or hashed `ei_sess_*` CLI session token.
3. `ei anchors pull --format vscode` never writes tokens to workspace files; the extension sends `Authorization: Bearer <token>` plus `X-Organization-Id`, `X-Actor`, `X-Role` to `/v1/anchors`.

### Settings reference
All keys below are prefixed with `engineeringIntelligence.` in VS Code `settings.json` (for example `engineeringIntelligence.endpoint`).

| Setting (after `engineeringIntelligence.`) | Default | Description |
| --- | --- | --- |
| `endpoint` | `http://127.0.0.1:8000` | API base URL, no trailing slash. |
| `organizationId` | `demo-org` | `X-Organization-Id` tenant header. |
| `projectId` | `stage3-project` | Explicit scope binding. |
| `actor` | `alice` | `X-Actor` header. |
| `role` | `ANALYST` | `X-Role` header (`VIEWER`, `ANALYST`, `APPROVER`, `ADMIN`, `ORG_ADMIN`, `BU_MANAGER`, `PROJECT_LEAD`); IDE never approves or applies. |
| `token` | `""` | Optional verified JWT / CLI session Bearer token. Set in **User settings** for `AUTH_MODE=jwt`; never commit. |
| `workspaceFingerprint` | `""` | Optional override. When blank the extension computes the same content-addressed SHA-256 fingerprint as the backend from `.tf`, `.tfvars`, `.tf.json` files in the workspace root. |
| `preferredOnly` | `true` | Only request preferred recommendation options (`preferred_only=true`). |
| `inlineDiff.enabled` | `true` | Show red strikethrough current lines + green `+` suggested lines with `Accept` / `Reject` / `Accept all in file`. |
| `inlineDiff.confirmDestructive` | `true` | Require modal confirmation before accepting anchors marked `destructive`. |
| `showGhostText` | `true` | Deprecated fallback: ghost text + `InlayHint` suggestions when `inlineDiff.enabled` is `false`. |
| `decisionsFile` | `""` | Optional path (workspace-relative or absolute) to share Accept/Reject decisions with the `ei` CLI `.ei/review-decisions.json`. Blank uses VS Code `workspaceState`. |

---

## 3. Features in detail

### 3.1 Fingerprint resolution and anchor loading
- If `workspaceFingerprint` is blank, `computeWorkspaceFingerprint()` walks the first workspace folder, collects `.tf`, `.tfvars`, `.tf.json` files sorted by relative POSIX path, and hashes `<rel-path>\0<sha256(content)>` for each file with SHA-256 — identical to `backend/app/shared/evidence/workspace.py`.
- `Engineering Intelligence: Refresh Anchors` (also run on activation / status bar click) calls `GET /v1/anchors?workspace_fingerprint=<sha256>&preferred_only=<bool>` with the configured headers.
- When the API is unreachable, the extension falls back to `<workspace>/.ei/anchors.json` (written by `ei anchors pull --format vscode`) **only if** the cached anchors match the current workspace fingerprint; the status bar shows `EI: cached anchors` with the API error in its tooltip.
- Only anchors matching the exact analysed fingerprint are returned. Accept/reject decisions are keyed by fingerprint and `anchorKey` (identical to `ei review`); changing the fingerprint resets the decision map. Decisions live in VS Code `workspaceState` by default, or in the shared file configured by `engineeringIntelligence.decisionsFile` (`.ei/review-decisions.json`).

### 3.2 Inline red/green review (`inlineDiff.enabled`, default `true`)
- **Red (whole-line, strikethrough)**: the exact current Terraform lines from `before_text` that violate the policy, with `backgroundColor: rgba(244, 63, 94, 0.22)` and overview ruler marker.
- **Green (`+` prefixed inline text)**: the proposed replacement derived from the line-level diff of `before_text` / `after_text`, rendered directly under/after the last red line with `color: #7ee2a8` and green background.
- **Hover**: `<requirement_id> (<policy_scope> <policy_version_id>) · <tf_address> · <plan_action>` plus `RED: current implementation · GREEN: suggested change`.
- **Line-shift safe**: `locateBlock()` locates each anchor by its exact `before_text` block in the current buffer, so accepting one suggestion relocates the remaining anchors. Stale or overlapping anchors are skipped with an explicit warning (`reason` reported in the notification) instead of applying a bad edit.

### 3.3 Accept / Reject actions
- **CodeLens** on each anchored line: `Accept` · `Reject` · `ORG-NET-01 · ORG v1.0 · update — View recommendation`.
- **Top-of-file CodeLens** (when >1 pending suggestion): `EI: Accept all N suggestions in this file (buffer only)` and `EI: Reject all N`.
- **Quick Fix** (`CodeActionKind.QuickFix`, lightbulb): `EI: Accept <requirement_id> proposed change (<option_id>) — editor buffer only`, `EI: Reject <requirement_id>`, and `EI: Accept all N suggestions in this file — editor buffer only`. Preferred options are marked `isPreferred`.
- **Destructive confirmation**: if any selected anchor has `destructive: true` and `inlineDiff.confirmDestructive` is `true`, a modal warning asks `Accept to buffer` / `Cancel`.
- **Buffer-only guarantee**: `applyPlannedEdits()` uses `editor.edit(...)` and shows `Applied to editor buffer only (unsaved). Nothing was written to disk, committed, pushed or deployed.` Save, review the Git diff, commit and request approval separately.

### 3.4 Diagnostics, status bar and fallback rendering
- **Inline diagnostics** (`source: Engineering Intelligence`, severity `Warning`, `code: requirement_id`) on `line_start`–`line_end` with requirement, scope, version, `tf_address`, `plan_action`, up to 5 `evidence_refs` as related information, and a warning when anchor text no longer matches the buffer.
- **Status bar**: `$(shield) EI: <pending> pending · <accepted> accepted · <rejected> rejected`; clicking it refreshes anchors.
- **Fallback** (`inlineDiff.enabled: false`, `showGhostText: true`): inline ghost text `// EI <requirement_id>: <proposed>` plus `InlayHint` suggestions.

### 3.5 Recommendation webview
`Engineering Intelligence: Open Recommendation Details` (or the CodeLens `View recommendation`) opens a side panel containing:
- Policy scope/version, org/BU/project, Terraform resource and `file:line`, recommended option ID, `plan_action`, `validation_status`, summary.
- **Colorized unified diff** (green added lines / red strikethrough removed lines).
- **Advisory context** (assumptions, AI assumptions, evidence gaps, reviewer questions) explicitly labelled *never authoritative*.
- **Embedded console** iframe: `<endpoint>/ui/?workspace_fingerprint=<fp>` with a restrictive Content-Security-Policy (`default-src 'none'; frame-src <endpoint>; style-src 'unsafe-inline'`).

### 3.6 CLI-equivalent workflows (direct backend HTTP)
These commands call `/v1/cli/*` and `/v1/analyses` directly using the configured endpoint and headers — no `ei` CLI installation is required. Results are written to the **Engineering Intelligence** Output channel.

| Command | HTTP calls | Behavior |
| --- | --- | --- |
| `Bootstrap Context (Org Discovery)` | `POST /v1/cli/bootstrap/discover` → `POST /v1/cli/auth/demo` → `GET /v1/cli/context/options` → `POST /v1/cli/context/select` | Prompts for a Git email, discovers the org via verified domain, obtains a session token **in memory only**, lets you pick BU/project/env/repo/root (or accepts the defaults), auto-selects the approved policy context and updates non-secret workspace settings (`organizationId`, `projectId`, `workspaceFingerprint`). In `AUTH_MODE=jwt` production mode where demo login is disabled, set `engineeringIntelligence.token` in User settings first. |
| `Show CLI Context` | `GET /v1/cli/context` | Prints session org/actor/role, selected scope and `selected_policy_refs`. |
| `Doctor (Readiness Check)` | `GET /v1/cli/context`, `GET /v1/anchors` | Reports endpoint, org/project, actor/role, authentication, context configuration, workspace fingerprint, anchor count and any API errors (CLI `ei doctor` equivalent). |
| `Policy Catalog` | `GET /v1/cli/policies/catalog` | Lists approved versions and current assignments for the cached org/project. |
| `Select Approved Policy` | `GET /v1/cli/policies/catalog` → `POST /v1/cli/context/select` | Quick Pick of `APPROVED` policy versions and scope (`org`/`bu`/`project`); selects the version into the session context (equivalent to `ei policy select` without `--assign`). Never mutates or approves policy versions. |
| `Create & Run Assessment` | `POST /v1/analyses` → `POST /v1/analyses/{id}/run` | Creates a `SOURCE_STATIC` analysis for the workspace root using the fingerprint as idempotency key, triggers the workflow and refreshes anchors. |
| `Assessment Status` | `GET /v1/analyses` → `GET /v1/analyses/{id}` | Quick Pick of analyses; prints status, coverage and limitations. |

> **Boundary:** these commands never write session tokens to disk, never approve or assign authoritative policy, never execute `terraform apply`, and do not expose approval / findings / Copilot / pipeline / audit actions — those remain in the Angular console ([docs/ui-guide.md](ui-guide.md)).

---

## 4. Command Palette reference

| Command Palette title | Command ID | What it does |
| --- | --- | --- |
| `Engineering Intelligence: Refresh Anchors` | `engineeringIntelligence.refreshAnchors` | Recomputes/resolves fingerprint and fetches `/v1/anchors`; updates decorations, diagnostics and status bar. |
| `Engineering Intelligence: Open Recommendation Details` | `engineeringIntelligence.openDecision` | Opens the recommendation webview for the anchor on the active cursor line (or a general console panel if none). |
| `Engineering Intelligence: Accept Suggestion (Editor Buffer Only)` | `engineeringIntelligence.acceptAnchor` | Accepts the active-line anchor (or an anchor key passed by CodeLens/Quick Fix) into the unsaved buffer. |
| `Engineering Intelligence: Reject Suggestion` | `engineeringIntelligence.rejectAnchor` | Marks the active-line anchor (or passed key) rejected for this session. |
| `Engineering Intelligence: Accept All Suggestions in File (Editor Buffer Only)` | `engineeringIntelligence.acceptAllInFile` | Plans and applies all pending anchors in the active file, skipping stale/overlapping ones with warnings. |
| `Engineering Intelligence: Reject All Suggestions in File` | `engineeringIntelligence.rejectAllInFile` | Marks all pending anchors in the active file rejected. |
| `Engineering Intelligence: Clear Accept/Reject Decisions` | `engineeringIntelligence.clearDecisions` | Clears saved decisions for the current workspace fingerprint and refreshes decorations. |
| `Engineering Intelligence: Apply Preferred Change to Editor` | `engineeringIntelligence.applyPreferredQuickFix` | Quick Fix shortcut that accepts the anchor at the cursor line. |
| `Engineering Intelligence: Bootstrap Context (Org Discovery)` | `engineeringIntelligence.bootstrapContext` | Discover org from Git email, obtain an in-memory session token and select scope + approved policy context. |
| `Engineering Intelligence: Show CLI Context` | `engineeringIntelligence.contextStatus` | Print `/v1/cli/context` in the Output channel. |
| `Engineering Intelligence: Doctor (Readiness Check)` | `engineeringIntelligence.doctor` | Report endpoint, auth, context, fingerprint and anchor readiness. |
| `Engineering Intelligence: Policy Catalog` | `engineeringIntelligence.policyCatalog` | List approved versions and active assignments. |
| `Engineering Intelligence: Select Approved Policy` | `engineeringIntelligence.policySelect` | Pick an approved version and scope for the session context. |
| `Engineering Intelligence: Create & Run Assessment` | `engineeringIntelligence.scanCreate` | Create and run a `SOURCE_STATIC` analysis for the workspace root. |
| `Engineering Intelligence: Assessment Status` | `engineeringIntelligence.scanStatus` | Pick an analysis and print status, coverage and limitations. |

---

## 5. Demo walkthrough (`fixtures/stage3_ecs_alb_rds`)

1. Start the local demo stack ([docs/run-local.md](run-local.md)); the seed produces the completed assessment with fingerprint `1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8`.
2. Bootstrap settings: `ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000 --path fixtures/stage3_ecs_alb_rds` followed by `ei anchors pull --format vscode --path fixtures/stage3_ecs_alb_rds`.
3. Open `fixtures/stage3_ecs_alb_rds` as the workspace folder and open `rds.tf`.
4. On **`rds.tf:46`** (`ORG-NET-01`, `aws_security_group_rule.db_ingress_bad`), the current `cidr_blocks = ["0.0.0.0/0"]` line appears in **red strikethrough** with a **green** `+ source_security_group_id = aws_security_group.ecs_tasks.id` suggestion and `Accept` / `Reject` / `View recommendation` CodeLens above it.
5. Click **Accept** (or **Accept all N suggestions in this file** at the top of the file). The unsaved buffer updates; VS Code's Git diff shows the change and you can undo freely. No file is written to disk by the extension.
6. Use **Open Recommendation Details** for the colorized diff, advisory assumptions/gaps and embedded console; use **Clear Accept/Reject Decisions** to reset the review state.
7. To share review decisions with the CLI, set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` (workspace settings) so `ei review accept` / `ei review reject` and IDE Accept/Reject operate on the same state. Alternatively, run `Engineering Intelligence: Bootstrap Context (Org Discovery)`, `Doctor (Readiness Check)`, `Policy Catalog`, `Select Approved Policy`, `Create & Run Assessment` and `Assessment Status` from the Command Palette without leaving VS Code.

---

## 6. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| No red/green decorations | Check `engineeringIntelligence.endpoint`, `organizationId`, `workspaceFingerprint` and `token`; run `Engineering Intelligence: Refresh Anchors`. Fingerprint must match a completed analysis. |
| Status bar `EI: offline` | Backend unreachable or `/v1/anchors` returned non-2xx; tooltip shows the error. Verify `/health` and auth headers. |
| `401` / `403` | Set `engineeringIntelligence.token` in **User settings** for `AUTH_MODE=jwt`; ensure the org/BU/project context is configured (`ei init`) and the role has the required capability. |
| `anchor text no longer matches buffer; refresh anchors` | Terraform lines changed since the analysis; re-run `ei scan create --wait` and `ei anchors pull --format vscode`, then refresh anchors. |
| `EI: could not accept ...: ...` | Stale or overlapping anchor; apply other suggestions first or refresh anchors. The warning names the anchor and skip reason. |
| `Open in VS Code` deep link from console fails | `vscode://file` handler not registered on this workstation or path unavailable; open the workspace folder in VS Code directly. |
| Decisions reappear after refresh | Decisions are keyed by workspace fingerprint; a new analysed snapshot intentionally resets review state. |
| Status bar `EI: cached anchors` | API unreachable; the extension loaded matching `.ei/anchors.json` from `ei anchors pull --format vscode`. Hover the status bar for the API error; refresh once the backend is back. |
| CLI and IDE decisions diverge | Set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` so both tools read/write the same fingerprint-keyed decisions file. |
| `Demo CLI login unavailable` during Bootstrap Context | Demo login is disabled when `RUNTIME_PROFILE=production`; set `engineeringIntelligence.token` in **User settings** to a verified JWT first. |
