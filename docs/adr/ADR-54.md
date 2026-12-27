# ADR-54: Public v1 API, Angular Console and IDE-Anchored Recommendations

- Status: Accepted (explicit user scope override of backend-only sequencing in §1.2/§20.7)
- Date: 2026-12-24

## Context
The design v1.3 sequenced the client/IDE behind backend stabilization, but the user requires an end-to-end interactive experience: recommendations from the backend response must be visible in the IDE on the exact Terraform lines where the configured organisation / business unit / project policy requires a change.

## Decision
1. `RecommendationAnchor` is the first-class contract (`backend/app/shared/contracts/recommendation.py`) binding every option to `organization_id`, `business_unit_id`, `project_id`, `environment_id`, `repository_id`, `commit_sha`, `workspace_fingerprint`, `file_path`, `line_start`, `line_end`, `tf_address`, `requirement_id`, `policy_scope`, `policy_version_id`, `finding_id`, `option_id`, `unified_diff`, `plan_action`, `evidence_refs`, `ai_assumptions`, `evidence_gaps` and `reviewer_questions`. Anchors are immutable once written and exposed via `GET /v1/anchors` and `GET /v1/analyses/{id}/anchors`.
2. The Angular console is served by FastAPI at `/ui` (built bundle mounted read-only) and via `ng serve` with `/v1`, `/internal/v1` proxy in dev. It consumes the public v1 API with explicit tenant headers/JWT.
3. The VS Code extension consumes `/v1/anchors` filtered by the content-addressed `workspace_fingerprint`, tenant and project context. It renders inline diagnostics, CodeLens, a recommendation webview, and `vscode://file/<path>:<line>` deep links. Inline review (`engineeringIntelligence.inlineDiff.enabled`) shows the exact changed current lines in red (strikethrough) and the proposed replacement lines in green, derived from a line-level diff of the anchor's `before_text` / `after_text`. Per-anchor `Accept` / `Reject` and file-level `Accept all N suggestions in this file` / `Reject all` controls are exposed as CodeLens and Quick Fix; accepting replaces the exact `before_text` block with `after_text` in the **unsaved editor buffer only**, with `before_text` relocation across line shifts, exact-match staleness checks, overlap detection, and confirmation for `destructive` anchors. Accept/reject decisions are scoped to the workspace fingerprint. Ghost text + InlayHint remain as an opt-out fallback when inline diff is disabled. A thin adapter keeps the integration IDE-agnostic.

## Consequences
- Policy binding, line numbers and workspace fingerprint must match before any IDE suggestion is shown; mismatched workspaces never show stale recommendations.
- Patches are applied only when `before_text` matches the current buffer and do not overlap other pending suggestions; stale or conflicting anchors are skipped with an explicit warning.
- The user can act on exact lines, but the extension never writes files to disk, commits, pushes, approves or applies changes (ADR-52, ADR-55); accepting only edits the editor buffer for subsequent human review and save.

## Guardrails
- All anchors are tenant-scoped and RLS-protected.
- AI advisory context on anchors is claim-verified and never authoritative evidence.
- Unknown/partial coverage never becomes PASS.
