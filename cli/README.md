# Engineering Intelligence CLI (`ei`)

Configure organization / business unit / project / approved policy context from a Git repository and interact with the public v1 API from an IDE or terminal.

> Full user guide — use cases, setup, every command/flag (including `ei review`), exit codes, enterprise workflow and troubleshooting: [docs/cli-guide.md](../docs/cli-guide.md).

Terminal red/green review parity with the VS Code extension:

```bash
ei review                    # ANSI red strikethrough / green + suggested lines
ei review status             # 1-based selectors + pending/accepted/rejected counts
ei review accept 1 --dry-run # exact-match, line-shift-safe edit preview
ei review accept 1           # working-tree only (or --patch / --buffer / --dry-run)
ei review reject 1
ei review clear              # reset .ei/review-decisions.json
```

## Install (dev or prod)

Python 3.10+ and `httpx` only:

```bash
pip install -e cli          # from repository root
ei --help
ei doctor --json
```

Optional: `keyring` for OS credential storage (otherwise tokens are written to `~/.ei/credentials.json` / `%APPDATA%\ei\credentials.json` with `0600` permissions). Override the config directory with `EI_HOME`.

## Configuration

| Source | Key / flag | Purpose |
| --- | --- | --- |
| `EI_HOME` | env | Override global config/credentials directory |
| `~/.ei/config.json` | `api_base_url`, `email`, `organization_key` | Default API endpoint and identity |
| `--api`, `--path`, `--json` | any command | Override endpoint, repo root, output format |
| `<repo>/.ei/context.json` | cached context | Repo-local org/BU/project/workspace fingerprint/policy refs |

Set `EI_API_URL` to seed `api_base_url` on first run.

## Dev / demo workflow

Works with the local Compose demo (`AUTH_MODE=trusted_headers`, `ENTERPRISE_RBAC_ENABLED=false`), where a verified `godigitaltc.com -> demo-org` domain mapping is seeded:

```bash
cd fixtures/stage3_ecs_alb_rds
ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000
ei context show
ei policy catalog
ei scan create --wait
ei anchors pull --format vscode      # writes .ei/anchors.json + .vscode/settings.json (enables inline red/green diff)
ei doctor
```

`ei init` runs `/v1/cli/bootstrap/discover`, obtains a demo CLI session, and calls `/v1/cli/context/select`, which auto-selects the org's approved policy version (`AUTO_ORG_DOMAIN`). It never mutates policy versions or runs `terraform apply`.

## Enterprise / production workflow

Backend flags for enterprise mode (`infra/.env` or container env):

```env
RUNTIME_PROFILE=production
AUTH_MODE=jwt
ENTERPRISE_RBAC_ENABLED=true
INTERACTIVE_CONTEXT_REQUIRED=true
CLI_SESSION_TTL_MINUTES=720
CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE=20
ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=false
```

1. An `ORG_ADMIN` registers and verifies the email domain (`organization_domains`) and provisions scoped memberships (`ORG_ADMIN`, `BU_MANAGER`, `PROJECT_LEAD`).
2. `ei init --email <user>@<verified-domain> --api https://ei.example.com` discovers the org and selects its approved org policy into the session context. In production, domain discovery is only a hint: verified OIDC/device identity is required and a domain match never grants a privileged role.
3. Interactive domain-intelligence APIs return `409 CLI_CONTEXT_REQUIRED` (CLI exit code `5`) until a context is selected. `ei doctor` helps diagnose missing context/token.
4. `ei policy select --scope <org|bu|project> --policy <key> --version <v>` selects an approved version into the session; `--assign` persists an authoritative assignment only for roles with the matching scope capability.

## Command reference

| Command | Description |
| --- | --- |
| `ei auth login / status / logout` | Manage hashed CLI session token (demo mode; production uses OIDC device flow) |
| `ei init` | Git email domain discovery, login, org policy auto-selection, repo context cache |
| `ei context show / sync / clear` | Inspect, refresh, or clear cached/session context |
| `ei policy catalog` | List approved versions and active assignments |
| `ei policy documents list` | Read-only list of org PDF/DOCX policy documents stored in private S3 (uploads/approvals are console-only) |
| `ei policy select` | Select an approved version into context; `--assign` for scoped admin assignment |
| `ei scan create / status` | Create (optionally `--wait`) and inspect analyses |
| `ei anchors pull` | Fetch repo-fingerprint anchors (`--format vscode` writes `.ei/anchors.json` and merges `engineeringIntelligence.*` settings into `.vscode/settings.json`, enabling inline red/green review with Accept/Reject; never writes tokens) |
| `ei doctor` | Show Git email/remote, API URL, auth/context readiness and workspace fingerprint |

Exit codes: `0` ok, `2` usage, `3` auth, `4` forbidden, `5` context required, `6` API error, `7` conflict. See [ADR-58](../docs/adr/ADR-58.md).
