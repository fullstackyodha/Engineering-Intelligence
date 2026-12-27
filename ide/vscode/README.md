# Engineering Intelligence VS Code Extension

Shows backend policy recommendations **on the exact Terraform lines** where the configured organisation / business unit / project policy requires a change.

> Full user guide — use cases, install/configuration, all settings & commands, inline red/green review, CLI-equivalent workflows and security boundary: [docs/extension-guide.md](../../docs/extension-guide.md).

Parity with the `ei` CLI: shares the same anchor diff/edit-planning logic, falls back to cached `.ei/anchors.json` when offline, optionally shares `.ei/review-decisions.json` via `engineeringIntelligence.decisionsFile`, and includes Command Palette workflows for Context Bootstrap, CLI Context, Doctor, Policy Catalog/Select, Create & Run Assessment and Assessment Status (all via direct backend HTTP).

## Features
- **Inline red/green review** (`engineeringIntelligence.inlineDiff.enabled`, default `true`):
  - **Red (strikethrough, whole line)** on the exact current Terraform lines that violate the policy.
  - **Green (+ prefixed inline text)** directly below the red lines showing the proposed replacement, derived from the line-level diff of `before_text` / `after_text`.
  - **Per-anchor `Accept` / `Reject`** CodeLens and Quick Fix actions on the anchored line, plus **`Accept all N suggestions in this file`** and `Reject all` CodeLens at the top of the file.
  - **Exact-match + line-shift safe**: each patch is located by its `before_text` block, so accepting one suggestion relocates the remaining ones; stale or overlapping anchors are skipped with an explicit warning instead of applying a bad edit.
  - Destructive suggestions require confirmation before acceptance (`engineeringIntelligence.inlineDiff.confirmDestructive`, default `true`).
- **Inline diagnostics** on `line_start`–`line_end` with `requirement_id`, `policy_scope`, `policy_version`, `tf_address`, `plan_action` and linked evidence refs.
- **CodeLens** above each anchored line: `Accept` · `Reject` · `ORG-NET-01 · ORG v1.0 · update — View recommendation`.
- **Status bar** summary: `EI: <pending> pending · <accepted> accepted · <rejected> rejected`; `Engineering Intelligence: Clear Accept/Reject Decisions` resets the session review state.
- **Ghost text + InlayHint** fallback when `inlineDiff.enabled` is `false` (`engineeringIntelligence.showGhostText`).
- **Quick Fix** (`CodeActionKind.QuickFix`) for Accept / Reject / Accept All — edits the editor buffer only, never writes to disk, commits, pushes or applies.
- **Recommendation webview** with colorized red/green unified diff, claim-verified advisory AI context (assumptions/evidence gaps/trade-offs), and an embedded Engineering Intelligence console.
- **Deep links**: every anchor is reachable as `vscode://file/<absolute-path>:<line_start>` from the Angular console, issues or chat.

### Review workflow
1. `ei init` + `ei anchors pull --format vscode` (or `Engineering Intelligence: Refresh Anchors`) loads the anchors for the workspace fingerprint.
2. Review red current lines vs green suggested lines on each anchored Terraform block.
3. Click **`Accept`** or **`Reject`** on a single anchor, or **`Accept all N suggestions in this file`** at the top of the file. Accepting edits the **unsaved editor buffer only**, so VS Code's normal Git diff shows the change and you can undo freely.
4. Save, review, commit and request human approval separately. Nothing is written to disk by the extension, and no `terraform apply` or policy approval is ever triggered.

## Setup (dev / demo)
1. Start the demo stack (`docs/run-local.md`) or point at a production deployment.
2. `npm install && npm run compile`, then press **F5** in VS Code to launch an Extension Development Host, or `npx vsce package` and install the `.vsix`.
3. Open the Terraform root folder (e.g. `fixtures/stage3_ecs_alb_rds`) and open `rds.tf`.
4. Optionally bootstrap context and settings with the enterprise CLI (`pip install -e cli`):
   ```bash
   ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000 \
     --path fixtures/stage3_ecs_alb_rds
   ei anchors pull --format vscode --path fixtures/stage3_ecs_alb_rds
   ```
   This writes `.ei/anchors.json` and merges `engineeringIntelligence.*` keys (including `engineeringIntelligence.inlineDiff.enabled: true`) into the repo's `.vscode/settings.json`.
5. Configure settings manually if not using the CLI (defaults target the local demo):
   - `engineeringIntelligence.endpoint` — e.g. `http://127.0.0.1:8000`
   - `engineeringIntelligence.organizationId` — e.g. `demo-org`
   - `engineeringIntelligence.projectId` — e.g. `stage3-project`
   - `engineeringIntelligence.actor`, `engineeringIntelligence.role` — `ANALYST` / `APPROVER` / `ORG_ADMIN` / `BU_MANAGER` / `PROJECT_LEAD`
   - `engineeringIntelligence.token` — optional JWT Bearer / CLI session token for `AUTH_MODE=jwt`
   - `engineeringIntelligence.workspaceFingerprint` — leave blank to auto-compute the content-addressed SHA-256 fingerprint from the workspace (identical to the backend); otherwise paste the fingerprint from the seed log.
   - `engineeringIntelligence.inlineDiff.enabled` (`true`) / `engineeringIntelligence.inlineDiff.confirmDestructive` (`true`)
   - `engineeringIntelligence.showGhostText` — deprecated fallback ghost text used only when `inlineDiff.enabled` is `false`.

Run `npm test` (compiles TypeScript and runs `node --test out/diff.test.js`) to verify the inline diff helpers.

## Enterprise / production mode
With `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true` and `AUTH_MODE=jwt`, run `ei init` first to select the org/BU/project and approved policy context, then set `engineeringIntelligence.token` in VS Code **user** settings (never commit it to the workspace) to the verified JWT or CLI session token. `ei anchors pull --format vscode` only writes non-secret workspace settings.

## Security boundary
Anchors are tenant-scoped and only returned when the workspace fingerprint matches the analysed snapshot; stale fingerprints show no suggestions. The extension has no approval or apply capability — execution remains human-authorized through the console/API (`ADR-55`).
