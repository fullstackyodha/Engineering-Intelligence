# Engineering Intelligence CLI (`ei`) — User Guide

The `ei` CLI configures an organisation / business unit / project / approved policy **context** for a Git repository, then calls the public v1 API from your terminal or IDE. It is the recommended first step before using the Angular console or VS Code extension in enterprise mode.

> **Security boundary:** `ei` discovers an organisation from a verified email domain and auto-selects an approved policy **context** (`AUTO_ORG_DOMAIN`). It never mutates or approves policy versions, never grants roles from a domain match, never runs `terraform apply`, and never writes session tokens into workspace files.

Companion docs: [docs/run-local.md](run-local.md) (start the local stack), [docs/ui-guide.md](ui-guide.md), [docs/extension-guide.md](extension-guide.md), [docs/deployment.md](deployment.md), [ADR-58](adr/ADR-58.md), [ADR-59](adr/ADR-59.md).

---

## 1. Use cases

| Use case | What `ei` does |
| --- | --- |
| Bootstrap a repository | Reads your Git email/remote, computes the content-addressed workspace fingerprint, discovers the org via verified domain, authenticates, and saves `<repo>/.ei/context.json`. |
| Select policy context | Auto-selects the org's approved policy version into the CLI session; lets roles with the right scope capability select or persist an approved version. |
| Run an assessment | Creates a `SOURCE_STATIC` analysis for the workspace with the fingerprint as idempotency key; `--wait` triggers the 8-stage workflow immediately. |
| Review and accept fixes in the terminal | `ei review` renders the same red strikethrough (current) / green `+` (suggested) line-level diff as the VS Code extension, with per-anchor `Accept` / `Reject` and `Accept all` / `Reject all`, exact-match line-shift-safe edits, destructive confirmation and persisted decisions. |
| Feed the IDE | Pulls fingerprint-bound recommendation anchors and merges non-secret `engineeringIntelligence.*` settings into `<repo>/.vscode/settings.json`. |
| Diagnose readiness | `ei doctor` reports Git email/remote, API URL, authentication state, context configuration and workspace fingerprint. |

---

## 2. Setup

### Prerequisites
- Python 3.10+
- `httpx` (installed automatically with the CLI)
- Optional: `keyring` for OS credential storage (otherwise tokens go to a `0600` JSON file)

### Install
```bash
# From the repository root
pip install -e cli
ei --help
ei doctor --json
```

### Global config, credentials and repo cache
| Location | Contents |
| --- | --- |
| `EI_HOME` (env) | Overrides the global config directory |
| `~/.ei/config.json` (`%APPDATA%\ei\config.json` on Windows) | `api_base_url`, `email`, `organization_key` |
| `~/.ei/credentials.json` or OS keyring (`engineering-intelligence-cli`) | Session tokens keyed by `<api_url>|<email>`; fallback file is `0600` on POSIX |
| `<repo>/.ei/context.json` | Cached org / BU / project / environment / repo / root / fingerprint / effective policy / role |
| `<repo>/.ei/anchors.json` and `<repo>/.vscode/settings.json` | Written only by `ei anchors pull --format vscode` (no tokens) |
| `<repo>/.ei/review-decisions.json` | Accept/Reject decisions keyed by workspace fingerprint (no tokens); can be shared with the VS Code extension via `engineeringIntelligence.decisionsFile` |

`EI_API_URL` seeds `api_base_url` on first run if no config file exists.

### Global flags (every command)
| Flag | Purpose |
| --- | --- |
| `--api <url>` | Override API base URL (also persists it to global config on `init`/`auth login` or when passed to `main`) |
| `--path <dir>` | Repository root (default: current working directory) |
| `--json` | Emit JSON instead of `key: value` lines |

### Exit codes
| Code | Meaning |
| --- | --- |
| `0` | OK |
| `2` | Usage error (missing/invalid arguments, Git email not found) |
| `3` | Auth error (`401`, missing token) |
| `4` | Forbidden (`403`, insufficient role/scope) |
| `5` | Context required (local check failed or server `409 CLI_CONTEXT_REQUIRED`) |
| `6` | Other API error |
| `7` | Conflict (`409`) |

---

## 3. Quick start (local demo)

Start the local stack first ([docs/run-local.md](run-local.md)); the demo seeds the verified `godigitaltc.com → demo-org` mapping and a completed Stage 3 assessment.

```bash
cd fixtures/stage3_ecs_alb_rds

ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000
ei context show
ei policy catalog
ei scan create --wait
ei review                       # red/green inline review of current Terraform lines
ei review accept 1 --dry-run    # preview the same exact-match edit the IDE would apply
ei anchors pull --format vscode
ei doctor --json
```

`ei init` performs:
1. `POST /v1/cli/bootstrap/discover` — Git email domain → `ORG_DISCOVERED` + org record.
2. `POST /v1/cli/auth/demo` — obtains a hashed `ei_sess_*` session token (demo mode).
3. `GET /v1/cli/context/options` — lists available BU/project/environment/repo/root for the session.
4. `POST /v1/cli/context/select` — selects scope + workspace fingerprint and auto-selects the approved org policy (`AUTO_ORG_DOMAIN`, audited).
5. Writes `<repo>/.ei/context.json` and stores the token in keyring / `0600` credentials file.

Expected `ei doctor --json` output has `"context_configured": true` and `"workspace_fingerprint": "1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8"` for the seeded fixture.

---

## 4. Enterprise / production workflow

Backend flags ([docs/run-production.md](run-production.md)):

```env
RUNTIME_PROFILE=production
AUTH_MODE=jwt
ENTERPRISE_RBAC_ENABLED=true
INTERACTIVE_CONTEXT_REQUIRED=true
CLI_SESSION_TTL_MINUTES=720
CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE=20
ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=false
```

1. An `ORG_ADMIN` registers and verifies the email domain in `organization_domains` and provisions scoped memberships (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`; roles operate only at or below their scope).
2. Authenticate (verified OIDC/device identity in production; demo login is disabled when `RUNTIME_PROFILE=production`):
   ```bash
   ei auth login --email <user>@<verified-domain> --api https://ei.example.com
   ```
3. Bootstrap context with `ei init --email <user>@<verified-domain> --api https://ei.example.com`. Domain discovery is **only a hint** and never grants a privileged role.
4. All 18 interactive domain-intelligence endpoints call `require_configured_context(ctx)`: without a selected context the API returns `409 CLI_CONTEXT_REQUIRED` and `ei` exits with code `5`. Run `ei init`, `ei context show`, and `ei doctor` to recover.
5. To choose an approved version explicitly, use `ei policy catalog` then `ei policy select --scope ... --policy ... --version ...`. Add `--assign` **only** if your role has the matching scope capability (persists an authoritative assignment with `USER_SELECTED`/`ADMIN_ASSIGNED` audit record).

---

## 5. Command reference

All commands accept `--api`, `--path`, `--json`.

### `ei auth` — session management
| Command | Flags | API | Description |
| --- | --- | --- | --- |
| `ei auth login` | `--email`, `--org`, `--bu`, `--project`, `--role` (default `ORG_ADMIN`) | `POST /v1/cli/auth/demo` | Obtain a hashed CLI session token, save it to keyring / `0600` file, store email + org key in global config. Demo mode only. |
| `ei auth status` | — | local | Show `authenticated`, `api_base_url`, `email`. |
| `ei auth logout` | — | local | Remove the stored token for the configured API URL and email. |

```bash
ei auth login --email harshal.solanki@godigitaltc.com --org demo-org --role ORG_ADMIN
ei auth status --json
ei auth logout
```

### `ei init` — bootstrap a repository
| Flag | Purpose |
| --- | --- |
| `--email` | Email to discover org from (defaults to `git config user.email` in `--path`) |
| `--org`, `--bu`, `--project`, `--env`, `--repo`, `--root` | Override discovered/auto-selected scope keys |
| `--role` | Role for the demo session (default `ORG_ADMIN`) |

Calls `/v1/cli/bootstrap/discover`, `/v1/cli/auth/demo`, `/v1/cli/context/options`, `/v1/cli/context/select`; writes `.ei/context.json`. Output includes `status`, `organization`, `policy_context`, `missing`.

```bash
ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000 \
  --path fixtures/stage3_ecs_alb_rds --bu demo-platform --project stage3-project
```

### `ei context` — cached and session context
| Command | API | Description |
| --- | --- | --- |
| `ei context show` | local | Print `.ei/context.json` (fails with exit `5` if missing). |
| `ei context sync` | `GET /v1/cli/context` | Refresh `policy_context` in `.ei/context.json` from the backend session. |
| `ei context clear` | local | Delete `.ei/context.json`. |

### `ei policy` — approved versions and assignments
| Command | Flags | API | Description |
| --- | --- | --- | --- |
| `ei policy catalog` | — | `GET /v1/cli/policies/catalog` | List approved policy versions and active assignments for the cached org/project. |
| `ei policy select` | `--scope org\|bu\|project` (required), `--policy` (required), `--version` (required), `--assign`, `--reason` | `POST /v1/cli/context/select` (default) or `PUT /v1/cli/policy-assignments` (`--assign`) | Select an approved version into the session context (updates `.ei/context.json`), or persist an authoritative assignment when `--assign` is passed and allowed by role/scope. |
| `ei policy documents list` | `--scope-type ORG\|BUSINESS_UNIT\|PROJECT\|ENVIRONMENT`, `--scope-id`, `--policy-key`, `--json` | `GET /v1/policy-documents` | **Read-only** catalog of PDF/DOCX policy documents uploaded to private S3 (with S3 URL, content hash, version status and scope) for the configured org. Uploads, requirement publication and approval remain console-only at `/ui` → **Policy Documents** ([docs/ui-guide.md](ui-guide.md) §3.8). |

```bash
ei policy catalog --json
ei policy documents list --scope-type ORG --json
ei policy select --scope org --policy ORG-BASELINE --version v1.0
ei policy select --scope project --policy ORG-NET-01 --version v1.0 \
  --assign --reason "Approved quarterly baseline update"
```

### `ei scan` — assessments
| Command | Flags | API | Description |
| --- | --- | --- | --- |
| `ei scan create` | `--wait` | `POST /v1/analyses` (and `POST /v1/analyses/{id}/run` with `--wait`) | Create a `SOURCE_STATIC` analysis from the workspace fingerprint as idempotency key; `--wait` runs the 8-stage workflow immediately. |
| `ei scan status <analysis_id>` | — | `GET /v1/analyses/{analysis_id}` | Show status, coverage and limitations. |

```bash
ei scan create --wait --json
ei scan status <analysis_id> --json
```

### `ei anchors pull` — IDE anchors
| Flag | Purpose |
| --- | --- |
| `--format json` (default) | Print the `/v1/anchors` response to stdout |
| `--format vscode` | Write `<repo>/.ei/anchors.json` (or `--output <file>`) and merge endpoint/org/project/actor/role/fingerprint/`inlineDiff.enabled` into `<repo>/.vscode/settings.json` |
| `--output <path>` | Override anchors output path |
| `--preferred-only` | Send `preferred_only=true` |
| `--fingerprint` | Override the workspace fingerprint (default: cached `.ei/context.json`, then live hash) |

Calls `GET /v1/anchors?workspace_fingerprint=<sha256>`. Only anchors matching the exact analysed fingerprint are returned; tokens are never written to `.vscode/settings.json`.

```bash
ei anchors pull --format json
ei anchors pull --format vscode --path fixtures/stage3_ecs_alb_rds
```

### `ei review` — inline red/green review and Accept/Reject (terminal parity with VS Code)
Ports the exact line-diff, exact-match location and edit-planning logic from `ide/vscode/src/diff.ts` to `cli/src/ei/diff.py`, so CLI and IDE agree on red lines, green lines and resulting Terraform content.

| Command | What it does |
| --- | --- |
| `ei review` / `ei review show [selector]` | Print ANSI **red strikethrough** for current violating lines and **green `+`** for suggested lines, plus advisory context and `Accept`/`Reject` action hints. `--no-color` emits `[RED]`/`[GREEN]`; `--style inline\|unified\|ghost`; `--all` includes decided anchors; `--json` for scripting. |
| `ei review accept <selector>` | Accept one anchor: exact-match `before_text` location, line-shift-safe, skips stale/overlapping with explicit reasons, confirms `destructive: true` unless `--yes`. Records decision in `.ei/review-decisions.json`. |
| `ei review reject <selector>` | Record rejection for the current fingerprint. |
| `ei review accept-all` / `reject-all` | Accept or reject all pending anchors (optionally `--file <path>`). |
| `ei review status` | List 1-based selectors, anchor keys, requirement IDs and `pending / accepted / rejected` counters (CLI equivalent of the IDE status bar). |
| `ei review clear` | Delete `.ei/review-decisions.json` to reset the review session. |

`selector` accepts a 1-based index from `ei review status`, a full `anchorKey` (`<path>:<line_start>:<line_end>:<option_id>:<requirement_id>`), a `requirement_id`, an `option_id`, or `file:line`.

Common flags: `--file`, `--preferred-only`, `--fingerprint`, `--api`, `--path`, `--json`. Accept flags: `--dry-run`, `--patch <file>`, `--buffer <dir>`, `--yes`.

> **Write boundary:** by default `ei review accept` edits the **working tree only** — no `git add`/commit/push, no policy approval, no `terraform apply`. Use `--dry-run` to plan without writing, `--patch <file>` to emit a unified patch, or `--buffer <dir>` to write edited copies outside the working tree (strict parity with the extension's buffer-only guarantee). Review uses the cached context fingerprint so accepting one anchor does not invalidate the remaining anchors.

```bash
ei review --path fixtures/stage3_ecs_alb_rds --no-color
ei review status --json
ei review accept 1 --dry-run
ei review accept 1 --patch .ei/review.patch
ei review accept-all --file rds.tf
ei review reject 1
ei review clear
```

### `ei doctor` — readiness check
Reports `git_email`, `git_remote`, `api_base_url`, `authenticated`, `context_configured`, `workspace_fingerprint`. Use `--json` for scripting.

---

## 6. Typical end-to-end flow (CLI → IDE → Console)

1. `ei init --email <user>@<verified-domain> --api <url> --path <tf-root>` — bootstrap context and auto-select approved org policy.
2. `ei policy catalog` / `ei policy select` — verify or override the approved policy version.
3. `ei scan create --wait` — run a static assessment; note the printed `workspace_fingerprint` and `analysis_id`.
4. `ei review` — review red/green inline diffs in the terminal and Accept/Reject anchors (or `ei anchors pull --format vscode` to prepare IDE anchors and workspace settings).
5. Open `<tf-root>` in VS Code to review the same red/green inline suggestions ([docs/extension-guide.md](extension-guide.md)); set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` to share decisions between CLI and IDE.
6. Open `/ui` in the browser with the same fingerprint to inspect the decision package, approve a preferred option and read the audit log ([docs/ui-guide.md](ui-guide.md)).

---

## 7. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| `ei: Git email not found` (exit `2`) | Run `git config user.email <you@verified-domain>` in the repo or pass `--email`. |
| `Org discovery failed` (exit `5`) | Email domain is not in verified `organization_domains`; an `ORG_ADMIN` must register and verify it. |
| `409 CLI_CONTEXT_REQUIRED` / exit `5` | Interactive enterprise endpoints require a configured context: run `ei init`, then `ei context show` and `ei doctor`. |
| `Not authenticated` (exit `3`) | Run `ei auth login` or `ei init`; check `EI_HOME` / `%APPDATA%\ei\credentials.json` or keyring for the `<api_url>|<email>` entry. |
| Forbidden (exit `4`) | Role or scope lacks the capability (e.g. `--assign` at a higher scope); use `ei auth status` and check scoped memberships. |
| No anchors after `ei anchors pull` | Workspace fingerprint changed after Terraform edits; re-run `ei scan create --wait` on the current snapshot, then `ei anchors pull --format vscode`. |
| `EI warning: skipped ...: anchor text no longer matches buffer` | Terraform lines changed since the analysis; re-run `ei scan create --wait` and `ei review clear`, or accept remaining anchors first. |
| `EI warning: skipped ...: overlaps another suggestion` | Two anchors target the same lines; accept one at a time or refresh anchors. |
| `ei review` shows no pending suggestions | All anchors are decided for this fingerprint; run `ei review show --all` or `ei review clear` to reset. |
| IDE shows no suggestions | Check `engineeringIntelligence.workspaceFingerprint`, endpoint and token in VS Code settings; see [docs/extension-guide.md](extension-guide.md). |
