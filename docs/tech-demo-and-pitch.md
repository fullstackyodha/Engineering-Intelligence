# Engineering Intelligence — tech demo and product pitch

A presenter's script and handout for a senior fullstack engineer talking to lead and staff engineers. It covers the pitch, the whole 50-table data model, every component and surface, a scripted live demo, the tech stack and infrastructure, worked examples, and a practical end-user guide.

Companion docs: [README.md](../README.md) · [data model and flow](data-model-and-flow.md) · [CLI guide](cli-guide.md) · [Angular console guide](ui-guide.md) · [VS Code extension guide](extension-guide.md) · [deployment](deployment.md) · [ADR index](adr/INDEX.md).

---

## 0. How to use this document

This is meant to be read out loud, not recited. The flow is:

1. **Pitch (5 minutes)** — §1 and §2. Why the product exists and what the architecture actually is.
2. **One concrete story (5 minutes)** — §3. Follow `ORG-NET-01` from a Git email to a red line in `rds.tf`.
3. **Schema walkthrough (10 minutes, or hand out §4)** — all 50 tables in the order they get filled, with the important columns, the data they carry and why they exist.
4. **Live demo (20–30 minutes)** — §6, with §7 as the cheat sheet when someone asks "what else does this button do?"
5. **Design Q&A (as long as it takes)** — §5, §8, §9, §11. This is where staff engineers will push on trust boundaries, RLS, immutability, AI safety, and what isn't wired yet.

**Ground rule for the talk:** be honest about what is implemented and what is schema-only. §11 lists the five model-only tables and the two write-only tables up front so you never get caught claiming something the runtime doesn't do.

**Demo target:** the seeded local stack (`docker compose --profile demo`) plus the installed `ei` CLI and the VS Code extension running against `fixtures/stage3_ecs_alb_rds`. Everything in §6 works on that setup without cloud credentials.

---

## 1. The pitch, in plain language

### The problem we're actually solving

Every team has security policy. Usually it starts life as a PDF or a DOCX, gets reviewed by a security owner, and then dies in a Confluence page. Meanwhile, infrastructure lives in Terraform, changes land through pull requests, and the scanner that runs in CI knows nothing about *your* policy — only its own generic rules.

So three things happen over and over:

- A reviewer has to read policy prose, then read Terraform, then mentally map one to the other.
- When a check finally fails, the message is "something is wrong somewhere", not "line 46 of `rds.tf` violates `ORG-NET-01` from `ORG-BASELINE v1.0`, and here is the exact edit".
- Everyone is nervous about automated fixers because "fix" too often means "run `terraform apply` on production while nobody is looking".

And if you bolt an LLM onto that, you get fluent explanations that may or may not be true.

### What Engineering Intelligence is

It's one backend that ties those pieces together in a boring, deterministic way:

- It resolves **your organisation's approved policy** for a specific org / business unit / project / environment / repository scope.
- It hashes the Terraform workspace into a **content-addressed fingerprint**, scans it, and builds a resource graph with evidence pointing to exact file and line locations.
- It evaluates requirements **deterministically** — no model decides whether a check passed.
- It produces a **line-anchored recommendation**: exact file, exact line range, exact before/after text, unified diff, plan action, destructive flag, and the policy version that demanded it.
- It renders that same anchor in three places: the **Angular console**, the **`ei` CLI**, and the **VS Code extension**.
- AI is used only to explain and enrich, and every material claim is **checked against scoped evidence** before anyone sees it. Unsupported claims are dropped.
- Nothing applies anything on its own. Approval and execution are explicit, role-gated, fingerprint-checked operations recorded in an append-only audit log.

### Why a lead or staff engineer should care

The interesting part isn't the UI. It's that the trust model is enforced in the database and the pipeline, not bolted on at the end:

- **Tenant isolation is in Postgres**, with `FORCE ROW LEVEL SECURITY` on 30 tables. Even the table owner is filtered by `app.current_org_id`.
- **Approved policy versions, snapshots, decision packages, anchors, approvals and executions are immutable** at the database trigger level. You cannot quietly rewrite history.
- **Evidence, AI claims, patches, validation results and audit logs are append-only.**
- **Unknown or partial coverage never becomes PASS.** Static analysis says what it could not verify, and those limitations travel with the decision package.
- **No opaque numeric risk score.** Ranking comes from versioned, structured criteria you can explain to an auditor.
- **No autonomous apply.** Worker and assessment pipeline cannot write approval or execution rows.

The short version: *it turns "we should check our policy" into a reviewable, auditable, line-level diff, without handing the keys to a bot.*

### What it deliberately isn't

Say this explicitly — it earns credibility fast:

- Not a cloud posture management product. The demo analyses Terraform statically (`SOURCE_STATIC`); provider-backed modes exist as contracts but aren't consuming live AWS state yet.
- Not an autonomous remediation bot. `APPLY_ENABLED=false` and `TERRAFORM_RUNNER=none` are the defaults everywhere.
- Not a policy authoring tool in the CLI or IDE. Scope mapping, PDF/DOCX upload, requirement publication, approvals, findings lifecycle, Copilot, pipeline generation and the audit viewer live in the console at `/ui`.
- Not a chatbot with production authority. AI is advisory and claim-verified; it cannot write `policy_evaluations`, `recommendations`, `remediation_patches`, `decision_packages`, `approval_decisions` or `authorized_executions`.

---

## 2. Architecture at a glance

Four domains share one PostgreSQL database and one set of immutable contracts:

| Domain | Owns |
| --- | --- |
| **Infrastructure Intelligence** | Workspace snapshots, Terraform parsing, resource graph, evidence, coverage, findings |
| **Policy Engine** | Policy catalog, approved versions, requirements, documents, assignments, exceptions, deterministic evaluation |
| **AI Intelligence** | Prompt registry, immutable context snapshots, task runs, claim verification, advisory Copilot |
| **Recommendation Engine** | Candidate options, ranking, patches, validation, decision packages, line anchors, human approval and execution |

Around them sit the durable worker, the public v1 API (plus a small internal API), and three clients.

```text
  ei CLI  ──┐
  VS Code ──┼──▶  FastAPI public /v1 API  ──▶  PostgreSQL 16 (RLS + triggers)
  /ui     ──┘          │        ▲                  ▲
                       │        │ leases/retries   │ bind_tenant()
                       ▼        │                  │
                 durable worker ─┘         private versioned S3
                       │                   (PDF/DOCX policy originals)
             8-stage assessment workflow
                       │
        isolated disposable Terraform worker (opt-in, network_mode: none)
```

### The fingerprint is the glue

Before anything else, the CLI, extension and backend compute the same SHA-256 over `.tf`, `.tfvars` and `.tf.json` files in the workspace root (sorted by relative POSIX path, hashing `<rel-path>\0<sha256(content)>` for each file). That `workspace_fingerprint` is the idempotency key for an analysis and the lookup key for anchors.

This is a small idea with a big payoff: **an anchor can never be shown against different Terraform than the bytes that were analysed.** Edit `rds.tf` and the fingerprint changes; the anchor no longer matches, so the IDE warns you and asks for a fresh scan instead of silently applying a stale edit.

### The eight stages

`backend/app/workflows/security_assessment.py` runs these in order, with each step recorded in `stage_executions`:

| # | Stage | What happens | Main tables written |
| --- | --- | --- | --- |
| 1 | `infrastructure_scan` | Snapshot workspace, parse Terraform, build graph and evidence, record coverage, reconcile findings | `repository_snapshots`, `terraform_files`, `modules`, `resources`, `resource_attributes`, `resource_relationships`, `evidence`, `coverage_records`, `validation_reports`, `findings`, `finding_occurrences`, `analyses.workspace_fingerprint` |
| 2 | `policy_resolution` | Resolve approved policies + exceptions at org/BU/project/env scope and freeze them | `policy_snapshots` |
| 3 | `policy_evaluation` | Evaluate each requirement against the snapshot, deterministically | `policy_evaluations` |
| 4 | `ai_explanation` | Advisory explanation with claim verification (provider failure is a warning, not a failure of the assessment) | `ai_context_snapshots`, `ai_task_runs`, `ai_claims` |
| 5 | `recommendation` | Generate, filter, trade-off-analyse and rank candidate changes in memory | none (in-memory) |
| 6 | `validation` | Persist the preferred recommendation, options, patches and validation stages | `recommendations`, `recommendation_options`, `remediation_patches`, `validation_results` |
| 7 | `ai_recommendation_enrichment` | Advisory assumptions, evidence gaps and reviewer questions | `ai_context_snapshots`, `ai_task_runs`, `ai_claims` |
| 8 | `decision_package` | Freeze the single read model and derive line anchors | `decision_packages`, `recommendation_anchors`, `analyses` (status, coverage, limitations, versions) |

Each stage is wrapped by `execute_stage`, which stores an `input_fingerprint`, attempt count, lease, error classification and next retry time. Re-running with the same input fingerprint returns the cached stage result; retryable AI provider errors can be picked up later by the worker.

---

## 3. The one story we tell all day: `ORG-NET-01` on `rds.tf:46`

Everything in this product can be explained through one line of Terraform:

```hcl
# fixtures/stage3_ecs_alb_rds/rds.tf:46
cidr_blocks       = ["0.0.0.0/0"]
```

That line sits inside `resource "aws_security_group_rule" "db_ingress_bad"`, opening PostgreSQL port 5432 to the world. The seeded org policy `ORG-BASELINE v1.0` has requirement `ORG-NET-01`: *Production RDS security groups deny public ingress* (CRITICAL, BLOCK, DETERMINISTIC), with predicate `cidr_blocks NOT_IN ["0.0.0.0/0", "::/0"]`.

Here is the whole chain, with the real demo values:

| Beat | What happens | Concrete value |
| --- | --- | --- |
| 1 | `demo-org` is seeded with a verified email domain | `godigitaltc.com` → `demo-org` (`ADMIN_SEED`) |
| 2 | Scope mapping connects the workspace to an environment | `demo-platform` → `stage3-project` → `production` (`111122223333`, `us-east-1`) → `demo-infra` → root `stage3_ecs_alb_rds` |
| 3 | `ei init --email harshal.solanki@godigitaltc.com` discovers the org and auto-selects the approved org policy (`AUTO_ORG_DOMAIN`) | `ORG-BASELINE v1.0` |
| 4 | Stage 1 hashes the workspace and parses the files | fingerprint `1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8`; evidence at `rds.tf:46` |
| 5 | Stage 3 evaluates `ORG-NET-01` | `FAIL` on `aws_security_group_rule.db_ingress_bad`, reason `cidr_blocks contains 0.0.0.0/0`, `EI-NET-001` finding |
| 6 | Stages 5–8 produce the preferred option and diff | `opt:<12-hex>` (`sg-restrict-to-app-sg`), `before: cidr_blocks = ["0.0.0.0/0"]`, `after: source_security_group_id = aws_security_group.ecs_tasks.id`, plan action `update`, `destructive = false`, validation `STATIC_ASSESSED` |
| 7 | `recommendation_anchors` freezes the line anchor | `rds.tf:46–46`, `ORG-NET-01`, `ORG-BASELINE v1.0`, ORG scope, bound to the fingerprint |
| 8 | Three clients render it | Console **Anchors & IDE**, `ei review`, VS Code red strikethrough + green `+` |
| 9 | A human approves in the console only | `approval_decisions` row with `decision_fingerprint`; `authorized_executions` with `mode = PR` writes a patch artifact, no cloud changes |

That single line is the demo. Every layer of the schema exists to make that line traceable from policy document to approved diff, and to prove nobody skipped a step.

---

## 4. The 50 tables — what's in the database and why

The whole schema comes from one migration, [`backend/alembic/versions/0001_initial_schema.py`](../backend/alembic/versions/0001_initial_schema.py), generated from `backend/app/db/models/`. Every table has a 36-character string `id`; most also have `created_at` / `updated_at`. We don't list those boilerplate columns below.

**Markers:**

- **RLS** — has `organization_id` and a `FORCE ROW LEVEL SECURITY` policy bound to `app.current_org_id` (30 tables total).
- **immutable** — PostgreSQL trigger blocks `UPDATE` and `DELETE` on rows where `immutable = true` (9 tables; the one legal update is `policy_versions.status` moving `DRAFT → APPROVED`).
- **append-only** — PostgreSQL trigger blocks every `UPDATE` and `DELETE` (8 tables).
- **model-only** — the table exists in the models and migration, but no runtime code writes or reads it yet (5 tables). We call these out honestly.
- **write-only** — a runtime endpoint writes it, but no runtime code reads it back yet (2 tables).

Each entry lists the important columns first, then what the table holds and why it exists. The tables are grouped in the order a lifecycle fills them. [docs/data-model-and-flow.md](data-model-and-flow.md) has the same map with exact `Written by` / `Read by` code paths.

### Layer 1 · Tenancy, identity and access (8 tables)

Created by seed, admin bootstrap or CLI login. This is who owns what and how a CLI session stays scoped.

- **`organizations`** — `key`, `name`. Holds the tenant root (`id = key`, e.g. `demo-org`). Why it exists: gives every tenant-scoped row one stable key for RLS to compare against. *Root — no RLS.*
- **`organization_domains`** — `organization_id`, `domain`, `is_verified`, `verification_method`, `verified_at`, `created_by`. Holds verified email-domain → org mappings (`godigitaltc.com` → `demo-org`). Why: lets `ei init` discover an organisation from a Git email without letting a domain match grant roles or change policy. **RLS**, indexed on `(domain, is_verified)`.
- **`user_identities`** — `organization_id`, `email`, `email_normalized`, `provider`, `subject`, `email_verified`, `last_login_at`. Would link an OIDC subject to one normalised email per org. Why: the identity layer for enterprise SSO. **RLS**, unique `(provider, subject)`. **Model-only today.**
- **`memberships`** — `organization_id`, `actor`, `role`, `scope_type`, `scope_id`, `email`, `identity_subject`, `status`, `invited_by`. Would hold scoped role assignments (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`, plus `SECURITY_APPROVER`, `ANALYST`, `VIEWER`). Why: the enterprise RBAC table the hierarchy is designed around; runtime roles currently come from JWT claims or `cli_sessions.roles_json`. **RLS**, unique `(organization_id, actor, scope_type, scope_id, role)`. **Model-only today.**
- **`cli_sessions`** — `token_hash`, `organization_id`, `actor`, `actor_email`, `role`, `roles_json`, `scope_type`, `scope_id`, `business_unit_id`, `project_id`, `environment_id`, `repository_id`, `terraform_root_id`, `workspace_fingerprint`, `selected_policy_refs`, `auth_method`, `expires_at`, `revoked_at`, `last_seen_at`. Holds hashed `ei_sess_*` CLI sessions and their bound scope, fingerprint and selected policies. Why: keeps interactive CLI/IDE calls tied to one explicit context without ever storing a raw token in the database or workspace files. **RLS**, unique `token_hash`.
- **`policy_assignment_selections`** — `organization_id`, `cli_session_id`, `scope_type`, `scope_id`, `policy_id`, `policy_version_id`, `source`, `selected_by`, `created_at`, `immutable`. Append-only history of policy selections with `source` = `AUTO_ORG_DOMAIN` | `USER_SELECTED` | `ADMIN_ASSIGNED`. Why: you can always answer "why was this policy version active for this session?" **RLS + immutable**.
- **`cloud_connections`** — `organization_id`, `name`, `role_arn`, `external_id`, `account_ids`, `permitted_regions`, `status`. Holds read-only cloud role registration metadata from `POST /v1/scope/cloud-connections`. Why: registration point for future provider-backed evidence collection; analyses remain `SOURCE_STATIC` until an integration consumes it. **RLS**. **Write-only today.**
- **`resource_identities`** — `organization_id`, `project_id`, `environment_id`, `provider`, `account_id`, `region`, `physical_id`, `terraform_address`. Would give a physical cloud resource one identity across analyses. Why: distinct from per-analysis `resources` rows so findings can follow the same real-world resource over time. **RLS**, unique `(organization_id, provider, account_id, region, physical_id)`. **Model-only today.**

### Layer 2 · Scope mapping (5 tables)

The org → BU → project → environment → repo → root chain that turns a workspace fingerprint into the policy scope. Console-only to create (`/v1/scope/*`); CLI and extension read it.

- **`business_units`** — `organization_id`, `key`, `name`. Holds `demo-platform` ("Platform Engineering"). Why: the middle tier of the role hierarchy and the first scope above projects. **RLS**, unique `(organization_id, key)`.
- **`projects`** — `organization_id`, `business_unit_id`, `key`, `name`. Holds `stage3-project` under `demo-platform`. Why: owns environments, repositories, analyses and project-level policy assignments. **RLS**, unique `(organization_id, key)`.
- **`environments`** — `organization_id`, `project_id`, `key`, `account_ids`, `regions`, `variable_set_ref`. Holds `production` with `["111122223333"]` and `["us-east-1"]`. Why: carries account/region context so applicability and future observed modes know what they're looking at. **RLS**, unique `(project_id, key)`.
- **`repositories`** — `organization_id`, `project_id`, `key`, `provider`, `default_branch`. Holds `demo-infra` (provider `local`). Why: links a code repository to a project. **RLS**, unique `(organization_id, project_id, key)`.
- **`terraform_roots`** — `organization_id`, `repository_id`, `environment_id`, `root_path`, `workspace`, `mapped`. Holds `stage3_ecs_alb_rds` / `default` → `production`, `mapped = true`. Why: the final join that resolves a hashed workspace to an environment, and therefore to a policy. **RLS**, unique `(repository_id, root_path, workspace)`.

### Layer 3 · Policy catalog, documents and assignments (7 tables)

Exists before an assessment runs. Approved versions are immutable; the document branch is console-only.

- **`policies`** — `organization_id`, `key`, `name`, `owner`, `platform_safeguard`. Holds `ORG-BASELINE` and `PROJECT-ADDON`. Why: the named policy catalog an owner maintains. **RLS**, unique `(organization_id, key)`.
- **`policy_versions`** — `organization_id`, `policy_id`, `version`, `status` (`DRAFT` | `APPROVED`), `approved_by`, `approved_at`, `effective_from`, `retired_at`, `change_summary`, `immutable`. Holds `v1.0` APPROVED for both seeded policies; uploads create DRAFT versions. Why: separates "someone wrote a new policy" from "an approver made it authoritative". **RLS + immutable** (single allowed update: `DRAFT → APPROVED`), unique `(policy_id, version)`.
- **`policy_documents`** — `organization_id`, `policy_id`, `policy_version_id`, `filename`, `content_type`, `content_hash`, `file_size_bytes`, `page_count`, `s3_bucket`, `s3_key`, `s3_url`, `parsed_text`, `parsed_sections`, `ai_draft`, `ai_draft_model_version`, `ai_draft_prompt_version`, `scope_type`, `scope_id`, `uploaded_by`, `status`. Holds the PDF/DOCX original reference, SHA-256, parsed text and exact-location sections, plus an advisory AI extraction draft. Why: keeps the real document in private versioned storage while giving Postgres enough parsed content to search, review and feed into requirements. **RLS + append-only**, unique `(organization_id, policy_id, content_hash)`.
- **`policy_requirements`** — `policy_version_id`, `requirement_id`, `payload`, `is_active`. Holds the normalized requirement contracts: `ORG-NET-01`, `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04` in `ORG-BASELINE v1.0`; `PROJECT-OPS-01` in `PROJECT-ADDON v1.0`. Why: turns policy prose into machine-evaluable rules with explicit provenance. **Append-only**, unique `(policy_version_id, requirement_id)`.
- **`policy_rule_bundles`** — `policy_version_id`, `evaluator_version_map`, `validation_report`. Would cache which deterministic evaluator versions implement a policy version's requirements. Why: reproducibility of the evaluator itself. **Model-only today.**
- **`policy_assignments`** — `organization_id`, `policy_id`, `scope_type` (`PLATFORM` | `ORG` | `BUSINESS_UNIT` | `PROJECT` | `ENVIRONMENT`), `scope_id`, `version_strategy` (`PINNED` | `EFFECTIVE_DATE`), `pinned_version_id`, `effective_from`, `effective_to`, `active`. Holds `ORG-BASELINE` pinned `v1.0` at ORG `demo-org`, and `PROJECT-ADDON` pinned `v1.0` at PROJECT `stage3-project`. Why: declarative "which policy applies where", updated by deactivating the old row and inserting a new one. **RLS**.
- **`policy_exceptions`** — `organization_id`, `exception_id`, `requirement_id`, `scope`, `reason`, `compensating_controls`, `approver`, `valid_from`, `expires_at`, `status`. Holds time-boxed approved exceptions with compensating controls. Why: real teams occasionally need a documented exception, and it should expire and be auditable — never silently turn a FAIL into a PASS. **RLS**, unique `(organization_id, exception_id)`.

### Layer 4 · Assessment orchestration and repository snapshot (7 tables)

Created by `POST /v1/analyses` and the `infrastructure_scan` stage.

- **`analyses`** — `organization_id`, `project_id`, `environment_id`, `repository_id`, `commit_sha`, `root_module`, `analysis_mode`, `status`, `idempotency_key`, `claim_envelope`, `coverage`, `limitations`, `versions`, `created_by`, `started_at`, `finished_at`, `queued_at`, `workspace_fingerprint`, `lease_owner`, `lease_expires_at`. The durable assessment job and result envelope. Why: one row ties scope, mode, fingerprint, limitations, versions and worker lease together. **RLS**, unique `(organization_id, idempotency_key)`.
- **`stage_executions`** — `organization_id`, `analysis_id`, `stage_name`, `stage_ordinal`, `status`, `input_fingerprint`, `attempt_count`, `max_attempts`, `error_classification`, `error_message`, `output_artifact_ref`, `started_at`, `ended_at`, `lease_owner`, `lease_expires_at`, `next_retry_at`, `cancelled`. One row per stage (8 per analysis). Why: makes the pipeline durable, idempotent and retryable rather than a long-running request that dies when a container restarts. **RLS**, unique `(analysis_id, stage_name)`.
- **`repository_snapshots`** — `organization_id`, `project_id`, `commit_sha`, `content_hash`, `manifest`, `snapshot_root`, `immutable`. Content-addressed record of the exact workspace analysed. Why: evidence must always point at the bytes that were scanned, never at a moving directory. **RLS + immutable**.
- **`terraform_files`** — `snapshot_id`, `path`, `sha256`, `size_bytes`, `line_count`, `redactions`. Per-file manifest (`rds.tf`, `alb.tf`, `ecs.tf`, `keys.tf`, `network.tf`). Why: lets you trace an anchor or evidence item back to the exact file digest. Unique `(snapshot_id, path)`.
- **`modules`** — `analysis_id`, `module_path`, `source`, `version`, `resolution_status`. Discovered Terraform modules and whether they resolved locally. Why: records what the scanner could and couldn't expand. Unique `(analysis_id, module_path)`.
- **`tool_executions`** — `analysis_id`, `tool_name`, `tool_version`, `status`, `exit_code`, `diagnostics`, `files_checked`, `duration_ms`. Would record isolated external tool invocations. Why: tool-level telemetry for validation runs. **Model-only today.**
- **`coverage_records`** — `analysis_id`, `scope`, `capability`, `status`, `reason`, `attempted_at`, `limitation`. Explicit record of what each capability could and couldn't verify and why. Why: this is what enforces "unknown/partial coverage never PASS" — static-mode gaps propagate into `analyses.limitations` and the decision package claim envelope.

### Layer 5 · Infrastructure graph and evidence (4 tables)

Written by stage 1, read back by evaluation, graph API, Copilot and validation.

- **`resources`** — `analysis_id`, `organization_id`, `resource_id`, `terraform_address`, `resource_type`, `provider_source`, `provider_alias`, `module_path`, `source_file`, `source_line_range`, `account_id`, `region`, `physical_id`, `classification`. The per-analysis resource nodes (`aws_security_group_rule.db_ingress_bad`, `aws_db_instance.postgres`, ALB/ECS resources). Why: gives every policy subject a stable address and source location. **RLS**, unique `(analysis_id, terraform_address)`.
- **`resource_attributes`** — `analysis_id`, `resource_row_id`, `attribute_path`, `value`, `value_status`, `expression`, `provenance`, `sensitivity`. One row per parsed attribute; `cidr_blocks = ["0.0.0.0/0"]` with provenance `rds.tf:46`. Why: the evaluator reads parsed values, not regexes over raw text, and every value has provenance.
- **`resource_relationships`** — `analysis_id`, `edge_id`, `source_id`, `target_id`, `relationship_type`, `direction`, `derivation_method`, `status`, `evidence_refs`, `confidence`, `limitations`. Directed graph edges such as `db_ingress_bad → aws_security_group.db` and ALB → ECS → RDS reachability. Why: supports graph queries and architecture questions without pretending inferred edges are declared facts.
- **`evidence`** — `analysis_id`, `organization_id`, `evidence_id`, `source_type`, `source_locator`, `subject_resource`, `captured_at`, `observed_at`, `digest`, `classification`, `redaction_state`, `provenance`, `content`. Append-only evidence items (`TERRAFORM_DECLARED`, `rds.tf:46`, SHA-256 digest). Why: every finding, evaluation and claim-verified AI statement cites a piece of evidence that cannot be modified after the fact. **RLS + append-only**, unique `(analysis_id, evidence_id)`.

### Layer 6 · Policy snapshots, evaluations and findings (5 tables)

- **`policy_snapshots`** — `organization_id`, `analysis_id`, `snapshot_id`, `payload`, `created_at`, `immutable`. The frozen effective policy for one analysis, combining `ORG-BASELINE v1.0` and `PROJECT-ADDON v1.0` plus active exceptions. Why: a later policy approval can never retroactively change what an earlier analysis was judged against. **RLS + immutable**, unique `analysis_id` and `snapshot_id`.
- **`policy_evaluations`** — `analysis_id`, `policy_snapshot_id`, `requirement_id`, `subject_id`, `outcome`, `reason`, `evidence_refs`, `evaluator`, `evaluated_at`. Deterministic outcome rows: `ORG-NET-01` → `FAIL` on `aws_security_group_rule.db_ingress_bad`. Why: the authoritative verdict; outcomes include `PASS`, `FAIL`, `WARNING`, `NOT_APPLICABLE`, `NOT_VERIFIABLE`, `INSUFFICIENT_EVIDENCE`, `EXCEPTION_APPROVED` and `PENDING_REVIEW` so missing evidence is never conflated with PASS. Deliberate exception: rows are delete-and-reinserted per analysis by `_persist_evaluations`.
- **`findings`** — `organization_id`, `fingerprint`, `rule_family`, `title`, `status`. Long-lived logical findings such as `EI-NET-001`, with status `NEW`, `OPEN`, `IN_PROGRESS`, `ACCEPTED_RISK`, `EXCEPTION`, `RESOLVED`, `REOPENED`, `SUPERSEDED`. Why: triage state survives across repeated analyses. **RLS**, unique `(organization_id, fingerprint)`.
- **`finding_occurrences`** — `analysis_id`, `finding_id`, `occurrence_id`, `fingerprint`, `rule_id`, `rule_version`, `category`, `severity`, `affected_resources`, `source_location`, `description`, `evidence_refs`, `lifecycle_status`. Append-only per-analysis instances of a finding with full context. Why: you can see both "this is the same issue as last week" and "here is where it appeared in this scan". **Append-only**, unique `(analysis_id, fingerprint)`.
- **`finding_status_history`** — `finding_id`, `analysis_id`, `actor`, `from_status`, `to_status`, `reason`, `recommendation_id`, `exception_id`, `changed_at`. Who changed a finding's status, when and why. Why: triage decisions are auditable and follow the validated state machine in `finding_lifecycle.py`.

### Layer 7 · Advisory AI (4 tables)

- **`prompt_versions`** — `task`, `version`, `instructions`, `output_schema_version`, `active`. Registry of trusted prompts for `FINDING_CONTEXTUALIZATION`, `RECOMMENDATION_ENRICHMENT`, `ARCHITECTURE_ASSESSMENT` and `POLICY_REQUIREMENT_EXTRACTION`. Why: a model run can name the exact prompt and schema that produced it. Global reference table (no `organization_id`), unique `(task, version)`.
- **`ai_context_snapshots`** — `organization_id`, `context_id`, `content_hash`, `payload`, `immutable`, `created_at`. Immutable, content-addressed snapshot of the exact context packed for a model. Why: reproducibility — identical context reuses the same row, and every `ai_task_runs.context_id` points here. **RLS + immutable**, unique `(organization_id, content_hash)`.
- **`ai_task_runs`** — `analysis_id`, `task`, `context_id`, `model_version`, `prompt_version`, `output_schema_version`, `tokens_in`, `tokens_out`, `latency_ms`, `cost_usd`, `status`, `error`, `result`. One row per model invocation. Why: cost, latency and model version are visible per task; a failed provider doesn't invalidate deterministic results.
- **`ai_claims`** — `task_run_id`, `analysis_id`, `claim_text`, `evidence_refs`, `verification_status`, `reasons`, `checked_at`. Append-only verification of each material AI claim (`SUPPORTED`, `PARTIALLY_SUPPORTED`, `UNSUPPORTED`). Why: unsupported claims are stored for audit but discarded from what the user sees. **Append-only**, unique `(task_run_id, claim_text)`.

### Layer 8 · Recommendations, validation, decision package and anchors (7 tables)

- **`recommendations`** — `organization_id`, `analysis_id`, `recommendation_id`, `policy_snapshot_id`, `target_resources`, `finding_ids`, `preferred_option_id`, `status`, `generator_version`, `ranking_version`. One recommendation per analysis with the preferred option (`APPROVAL_PENDING` in the static demo). Why: records *which* ranked option won and which generator/ranking versions produced it — with no numeric risk score. **RLS**, unique `(analysis_id, recommendation_id)`.
- **`recommendation_options`** — `recommendation_row_id`, `option_id`, `payload`. Ranked candidates such as `sg-restrict-to-app-sg` and `sg-restrict-to-private-cidr`, each with preconditions, assumptions, unknowns and impact. Why: reviewers see alternatives and trade-offs rather than a single opaque answer.
- **`remediation_patches`** — `recommendation_row_id`, `option_id`, `source_file`, `source_range`, `before`, `after`, `unified_diff`, `generated_by`. Exact edit for `rds.tf` lines `[46, 46]`. Why: the single source of the diff used by the IDE decorations, `ei review`, approval fingerprints and patch hand-off. **Append-only**.
- **`validation_results`** — `recommendation_row_id`, `stage`, `status`, `destructive`, `payload`. Append-only stage rows (`GENERATED`, `SYNTAX_VALIDATED`, `TERRAFORM_VALIDATED`, `PLAN_GENERATED`, `PLAN_IMPACT_ASSESSED`, `POLICY_REEVALUATED`). Why: shows how far validation actually got (`STATIC_ASSESSED` when the isolated Terraform runner is off, `VALIDATED` when it ran) and flags destructive plans. **Append-only**.
- **`validation_reports`** — `analysis_id`, `report`. Per-analysis parser/validator diagnostics and coverage. Why: feeds `load_snapshot` and `/v1/graph/{id}/sync`. Unique `analysis_id`.
- **`decision_packages`** — `analysis_id`, `payload`, `immutable`. The frozen read model consumed by console, CLI and IDE: `policy_outcomes`, `recommendation`, `patches`, `validation`, `ai_verified_claims`, `claim_envelope`, `finding_ids`, `versions`. Why: one immutable, versioned artifact means all three surfaces show the same answer. **Immutable**, unique `analysis_id`.
- **`recommendation_anchors`** — `organization_id`, `analysis_id`, `workspace_fingerprint`, `file_path`, `line_start`, `line_end`, `requirement_id`, `option_id`, `preferred_option_id`, `payload`. The line-level binding for `rds.tf:46` with `before_text`, `after_text`, unified diff, plan action, destructive flag, validation status, evidence refs, assumptions, AI assumptions, evidence gaps and reviewer questions. Why: this is the row that makes "recommendation on the exact line" possible and safe. **RLS + immutable**, unique `(analysis_id, option_id, file_path, line_start)`, indexed on `workspace_fingerprint`.

### Layer 9 · Human authorization and execution (2 tables)

Written *only* by explicit console actions. Neither the worker nor the assessment pipeline can touch them. Both are immutable.

- **`approval_decisions`** — `organization_id`, `analysis_id`, `option_id`, `decision` (`APPROVED` | `REJECTED`), `actor`, `actor_role`, `reason`, `plan_fingerprint`, `decision_fingerprint`, `immutable`. Why: binds a named human to a specific validated option and diff hash; a second decision for the same option returns 409. **RLS + immutable**, unique `(analysis_id, option_id)`.
- **`authorized_executions`** — `organization_id`, `analysis_id`, `approval_id`, `option_id`, `plan_fingerprint`, `mode` (`APPLY` | `PR` | `DEPLOY`), `status`, `actor`, `result_ref`, `error_message`, `immutable`. Why: one execution attempt per approval, re-verifying the fingerprint; `PR` produces a reviewable patch artifact, while `APPLY`/`DEPLOY` are refused unless `APPLY_ENABLED=true` and `TERRAFORM_RUNNER=local`. **RLS + immutable**, unique `approval_id`.

### Layer 10 · Audit (1 table)

- **`audit_logs`** — `organization_id`, `actor`, `action`, `resource_type`, `resource_id`, `reason`, `details`, `occurred_at`. Append-only trail of `cli.bootstrap.discovered`, `cli.auth.verified`, `cli.context.selected`, `policy.selection.auto_applied`, `policy.assignment.upserted`, `policy_document_uploaded`, `policy_requirements_published`, `policy_version_approved`, `analysis_created`, `option_approved`, `authorized_execution_started`/`finished`, `finding_status_transition`, `policy_exception_created` and more. Why: the answer to "who did what, when and why" cannot be edited. **RLS + append-only**.

### Cross-cutting invariants worth saying out loud

| Invariant | Where it's enforced | Tables |
| --- | --- | --- |
| Tenant isolation | `ALTER TABLE ... FORCE ROW LEVEL SECURITY` with `organization_id = current_setting('app.current_org_id', true)`; `bind_tenant` sets it transaction-locally on every request | **30** RLS tables |
| Immutability | `BEFORE UPDATE OR DELETE ... WHEN (OLD.immutable = true)` trigger; sole exception is `DRAFT → APPROVED` on `policy_versions.status` | **9**: `ai_context_snapshots`, `approval_decisions`, `authorized_executions`, `decision_packages`, `policy_assignment_selections`, `policy_snapshots`, `policy_versions`, `recommendation_anchors`, `repository_snapshots` |
| Append-only | `BEFORE UPDATE OR DELETE` trigger with no exception | **8**: `ai_claims`, `audit_logs`, `evidence`, `finding_occurrences`, `policy_documents`, `policy_requirements`, `remediation_patches`, `validation_results` |
| Referential integrity | 24 database foreign keys (mostly `RESTRICT`, some `SET NULL` / `CASCADE`); other IDs are application-level references validated by services | See [data model](data-model-and-flow.md) §FKs |
| Honest schema status | 5 **model-only** tables (`memberships`, `policy_rule_bundles`, `resource_identities`, `tool_executions`, `user_identities`) and 2 **write-only** tables (`cloud_connections`, `policy_assignment_selections`) | Call these out, don't gloss over them |

If you open DBeaver against local Postgres (`127.0.0.1:5433`, DB `engineering_intelligence`, user `ei`, password `ei_local_dev_only`), run `SET app.current_org_id = 'demo-org';` first or every RLS table will look empty. That's a good live proof of the isolation story.

---

## 5. Product components: use case, capability, usage, payoff

### 5.1 Backend API and durable worker

- **Use case:** run assessments reliably and expose one governed API to all clients.
- **Capability:** `/v1/*` public API, `/internal/v1/*` internal API, `/health`, `/ready`, `/metrics`, security context middleware, rate limiting, transaction-local tenant binding, and a separate worker process that claims `stage_executions` leases and retries retryable failures.
- **Usage:** `POST /v1/analyses` then `POST /v1/analyses/{id}/run`, or `run_async` in the console; worker picks up queued work via `python -m app.workers.runner`.
- **Payoff:** no long HTTP request holds the pipeline hostage; stage-level caching, retry and cancellation come for free.

### 5.2 Policy engine and document ingestion

- **Use case:** make approved policy authoritative and traceable to its source document.
- **Capability:** deterministic effective-policy resolution across ORG/BU/project/environment assignments, approved-version enforcement, scoped time-bound exceptions, PDF/DOCX ingestion (10 MB, magic bytes, encrypted/scanned/empty rejected), private versioned storage, parsed text and exact-location sections, advisory AI extraction draft, human requirement publication and one-way `DRAFT → APPROVED` approval.
- **Usage:** console **Policy Documents** tab; `ei policy catalog` and read-only `ei policy documents list` for CLI visibility.
- **Payoff:** policy stops being prose in a wiki; reviewers can jump from a failing requirement to the paragraph in the approved document that demanded it.

### 5.3 AI layer and claim verification

- **Use case:** help humans understand context without letting a model make authoritative claims.
- **Capability:** `ModelRouter` maps all seven `AITask`s to three tiers and supports `deterministic_mock`, `openai_compatible`, `anthropic`, `azure_openai` and `bedrock`; task overrides are strictly validated and clamped by global token/timeout/cost ceilings. Immutable context snapshots, run-level token/latency/cost telemetry, and deterministic claim verification (`SUPPORTED` / `PARTIALLY_SUPPORTED` / `UNSUPPORTED`).
- **Usage:** automatic in `ai_explanation` and `ai_recommendation_enrichment`; interactive via **Copilot** → `POST /v1/copilot/ask`.
- **Payoff:** you get explanations and reviewer questions, while prompt-injection directives, secret-bearing text and unsupported claims are discarded. Provider failure degrades to a warning; deterministic results stand.

### 5.4 Recommendation engine, validation and anchors

- **Use case:** propose a safe, exact change with evidence and trade-offs.
- **Capability:** candidate generation → simulated policy filtering → trade-off analysis → ordered deterministic ranking (no numeric risk score) → per-stage validation with destructive detection → frozen decision package → immutable line anchors.
- **Usage:** automatic at stages 5–8; consumed by all three clients.
- **Payoff:** the same diff, requirement, policy version, evidence refs and validation status appear everywhere, tied to one fingerprint.

### 5.5 Angular console (`/ui`)

- **Use case:** governance and full-lifecycle review in the browser.
- **Capability:** 9 lazy-loaded tabs, session bar, scope mapping, assessment creation/inspection, anchor review with `vscode://file` deep links, decision package inspector, approvals and authorized execution, findings lifecycle, advisory Copilot, plan-only pipeline generator, PDF/DOCX policy document lifecycle, append-only audit viewer.
- **Usage:** `http://127.0.0.1:8000/ui/` (serve the built bundle from the backend), or `npm start` on `:4200` with the dev proxy.
- **Payoff:** it's the only surface with authority to approve, execute, triage findings, publish policy requirements, generate pipelines and inspect audit history.

### 5.6 Enterprise CLI (`ei`)

- **Use case:** bootstrap a Terraform repo's org/policy context and review fixes from a terminal or CI job.
- **Capability:** verified-domain org discovery, hashed CLI sessions, cached `.ei/context.json`, approved policy catalog/selection, `SOURCE_STATIC` scan creation, fingerprint-bound anchor pull, terminal red/green `ei review` with Accept/Reject, `ei doctor`.
- **Usage:** `pip install -e cli`, then `ei init --email ... --api ...`, `ei scan create --wait`, `ei review`.
- **Payoff:** one command gets a developer into the right org, BU, project and approved policy context without them knowing the API's header conventions. Tokens live in keyring or a `0600` credentials file, never in workspace files.

### 5.7 VS Code extension

- **Use case:** see policy failures inline on the exact Terraform lines while editing.
- **Capability:** red strikethrough current lines and green `+` suggestions, per-anchor Accept/Reject CodeLens and Quick Fix, `Accept all in file`, diagnostics with evidence refs, status bar summary, recommendation webview with embedded console, offline cached anchors, shared decisions file, plus CLI-equivalent context/Doctor/policy/scan commands over direct HTTP.
- **Usage:** F5 Extension Development Host or install `engineering-intelligence-1.3.0.vsix`; `ei anchors pull --format vscode` bootstraps settings and cached anchors.
- **Payoff:** the fix lands in the developer's editor before a PR exists, and Accept only touches the unsaved buffer.

### 5.8 Storage and isolated execution

- **Use case:** keep originals private and never let validation get near host credentials.
- **Capability:** private versioned AES-256 S3 bucket (or `ei_artifacts` local volume in Compose) for PDF/DOCX originals with short-lived presigned GET URLs; optional `terraform_worker` profile with `network_mode: none`, `read_only: true`, `cap_drop: ALL`, 512 MB / 1 CPU / 128 PIDs limits, no host Docker socket and no mounted state or credentials.
- **Usage:** `DOCUMENT_STORAGE_BACKEND=s3` on AWS, `local` in Compose; `TERRAFORM_RUNNER=none` by default, opt-in isolated profile for validation.
- **Payoff:** sensitive policy documents and Terraform validation stay inside tight boundaries.

### 5.9 Who can do what — the surface boundary

This table is worth putting on a slide. It's the clearest way to show that the IDE and CLI are *review* surfaces, not *governance* surfaces.

| Capability | Angular console `/ui` | `ei` CLI | VS Code extension |
| --- | --- | --- | --- |
| Create scope / BU / project / environment / repo mapping | Yes (`/v1/scope/*`) | No | No |
| Verified-domain discovery + approved policy context selection | Via `/v1/cli/*` if needed | Yes (`ei init`, `ei policy select`) | Yes (Bootstrap Context, Select Approved Policy) |
| Create and run `SOURCE_STATIC` assessment | Yes (Overview) | Yes (`ei scan create --wait`) | Yes (Create & Run Assessment) |
| Read anchors and review red/green diff | Yes (Anchors & IDE) | Yes (`ei review`) | Yes (inline diff) |
| Accept/Reject edits | Deep link to IDE | Working tree only | Unsaved editor buffer only |
| Decision Package inspector | Yes | No | Embedded console iframe / webview |
| Approve option / execute PR or APPLY | Yes (role-gated) | No | No |
| Findings lifecycle transitions | Yes | No | No |
| Advisory Copilot | Yes | No | No |
| Plan-only pipeline generator | Yes | No | No |
| Policy documents: upload, publish requirements, approve | Yes (role-gated) | Read-only list | No |
| Audit log viewer | Yes | No | No |

---

## 6. Live demo script

Budget 25–30 minutes. The seeded fixture already has a completed assessment, so the happy path needs no waiting; run `ei scan create --wait` live only if you want to show the pipeline executing.

### 6.0 Prep (before the room fills up)

```bash
# 1. Full local stack (PostgreSQL + migration + seed + API + worker + built UI)
cp infra/.env.example infra/.env
bash scripts/preflight.sh
cd ui && npm ci && npm run build && cd ..
cd infra && docker compose --profile demo up --build -d

# 2. Verify the backend
curl http://127.0.0.1:8000/health

# 3. Install the CLI and bootstrap the fixture
py -3 -m pip install -e cli
py -3 -m ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000 --path fixtures/stage3_ecs_alb_rds
py -3 -m ei anchors pull --format vscode --path fixtures/stage3_ecs_alb_rds
py -3 -m ei doctor --json
```

Expected fingerprint: `1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8`.

**Windows note:** `ui/src/index.html` sets `<base href="/ui/">`, so open `http://127.0.0.1:8000/ui/` (with the trailing slash) and use `--serve-path /ui/` if running `ng serve` outside Compose. Git Bash on Windows mangles `/ui/` into `/Program Files/Git/ui/`; use PowerShell or prefix with `MSYS_NO_PATHCONV=1`.

**Extension launch:**

```powershell
& "C:\Program Files\Microsoft VS Code\bin\code.cmd" `
  --extensionDevelopmentPath="C:\Users\HarshalSolanki\Desktop\AWS Security Posture\ide\vscode" `
  "C:\Users\HarshalSolanki\Desktop\AWS Security Posture\fixtures\stage3_ecs_alb_rds" `
  "C:\Users\HarshalSolanki\Desktop\AWS Security Posture\fixtures\stage3_ecs_alb_rds\rds.tf"
```

Then run **Command Palette → Engineering Intelligence: Refresh Anchors** if decorations don't appear immediately on activation.

### 6.1 Segment A — Console: from context to decision package (8 min)

1. Open `http://127.0.0.1:8000/ui/`. Leave **API endpoint** blank (same origin), keep `demo-org` / `alice` / `ANALYST`, click **Apply session**.
   - *Say:* "The demo uses trusted headers so we can move fast. In production this is JWT with scoped RBAC; the server still enforces roles, not the dropdown."
2. **Overview**: point at **Current context** (`GET /v1/context`) and the Assessments table. Show `Status = COMPLETED`, `Mode = SOURCE_STATIC`, and the `workspace_fingerprint`. Click **Inspect** on the seeded analysis.
   - *Say:* "One analysis row carries scope, fingerprint, coverage, limitations and versions. Clicking Inspect selects this analysis across the other tabs."
3. **Anchors & IDE**: show the `ORG-NET-01` anchor on `rds.tf:46`, badges (`ORG`, `ORG-BASELINE v1.0`, `PREFERRED`, `update`, `STATIC_ASSESSED`), the unified diff and advisory context. Click **Open in VS Code: rds.tf:46**.
   - *Say:* "This isn't a text search. The anchor carries the exact line span, policy version, diff and evidence digest, all frozen in an immutable table."
4. **Decision Package**: show the validation banner (`STATIC_ASSESSED` amber — deliberate), policy outcomes (`ORG-NET-01` red FAIL, non-PASS states amber), the preferred option and alternatives, patches, claim-verified AI statements, and post-change outcomes / plan actions JSON.
   - *Say:* "Notice the amber. Static analysis cannot prove runtime reachability, so we show what we know and what we don't instead of calling everything green."

### 6.2 Segment B — CLI: context discovery and terminal review (7 min)

```bash
py -3 -m ei context show
py -3 -m ei policy catalog
py -3 -m ei policy documents list --scope-type ORG
py -3 -m ei review --path fixtures/stage3_ecs_alb_rds --no-color
py -3 -m ei review status --json
py -3 -m ei review accept 1 --dry-run
py -3 -m ei doctor --json
```

- *Say:* "The verified domain `godigitaltc.com` discovered `demo-org` and auto-selected `ORG-BASELINE v1.0`. That is a discovery hint, not a role grant and not a policy mutation."
- *Say:* "`ei review` uses the same diff and edit planner as the extension — `cli/src/ei/diff.py` mirrors `ide/vscode/src/diff.ts`. `--dry-run` previews the exact edit without touching files."
- Optional live pipeline run: `py -3 -m ei scan create --wait --path fixtures/stage3_ecs_alb_rds`, then `py -3 -m ei scan status <analysis_id>`.

### 6.3 Segment C — VS Code: inline red/green review (5 min)

1. In the Extension Development Host showing `fixtures/stage3_ecs_alb_rds/rds.tf`, locate line 46.
   - Red strikethrough: `cidr_blocks = ["0.0.0.0/0"]`.
   - Green `+`: `source_security_group_id = aws_security_group.ecs_tasks.id`.
   - CodeLens: `Accept · Reject · ORG-NET-01 · ORG v1.0 · update — View recommendation`.
2. Hover the red line for requirement, scope, version, Terraform address and plan action. Open the Problems panel for diagnostics with evidence refs; point at the status bar `EI: <pending> pending · <accepted> accepted · <rejected> rejected`.
3. Click **Accept**. Show the unsaved buffer change and the toast: *"Applied to editor buffer only (unsaved). Nothing was written to disk, committed, pushed or deployed."* Undo freely.
4. Open **View recommendation** for the colorized diff, advisory assumptions/gaps and embedded console.
5. Optional: set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` and show `ei review status` reflecting the same Accept/Reject state.
   - *Say:* "CLI edits the working tree, IDE edits the buffer. Neither commits, approves or applies. That's deliberate."

### 6.4 Segment D — Governance: policy documents, approval, audit (7 min)

1. **Approvals**: switch **Role** to `APPROVER` in the session bar, click **Apply session**, click **Approve option** with the pre-filled option ID and a reason. Then **Execute authorized decision** with `Mode: PR`.
   - *Say:* "Two immutable rows just appeared: `approval_decisions` and `authorized_executions`. PR mode hands off a patch artifact; no cloud API was called."
2. **Findings**: refresh, show `EI-NET-001`, and demonstrate a legal transition using the state machine (for example `OPEN → IN_PROGRESS` or `ACCEPTED_RISK → REOPENED`). Don't type `FALSE_POSITIVE` — it isn't in `ALLOWED_TRANSITIONS`.
3. **Copilot**: ask *"Why is ORG-NET-01 failing and what evidence is missing?"* Point out the `SUPPORTED` / non-`SUPPORTED` badges and static coverage warning.
4. **Pipelines**: generate a workflow and show `apply_allowed: false`.
5. **Policy Documents**: switch to `ORG_ADMIN` and upload a text-based `.pdf` or `.docx` (≤ 10 MB) for `ORG-BASELINE`, version `v2.0`, scope `ORG`. Inspect **Parsed content** (parsed text, exact-location sections, advisory AI draft), **Preview** / **Download** via short-lived presigned URL, paste human-reviewed `PolicyRequirement` JSON into **Publish draft requirements**, then **Approve version** with a reason.
   - *Say:* "The PDF goes to private versioned S3. Postgres keeps the pointer, hash and parsed sections. The AI draft is advisory — only human-reviewed requirements get published, and only an approver can flip DRAFT to APPROVED."
   - Switch role to `VIEWER` and confirm org-wide read still works while upload/publish/approve are denied.
6. **Audit**: refresh and point at `policy_document_uploaded`, `policy_requirements_published`, `policy_version_approved`, `option_approved`, `authorized_execution_started`/`finished`.
7. Optional DB proof: in DBeaver/psql run `SET app.current_org_id = 'demo-org';` then query `recommendation_anchors` and try to `UPDATE` a row in `decision_packages` — the immutability trigger fires.

### 6.5 Negative demos that win the room

| Try this | Expected result | Point it makes |
| --- | --- | --- |
| Edit `rds.tf`, then run `ei anchors pull` or refresh IDE anchors | No current anchors; stale-text / fingerprint warning | Anchors are bound to analysed bytes |
| Try `POST /v1/approvals/{id}/execute` with `mode = "APPLY"` while `APPLY_ENABLED=false` | 409 conflict | No autonomous apply even after approval |
| Switch to `VIEWER` and try uploading a policy document | 403 | Read is org-wide, mutation is role- and scope-gated |
| Upload a `.md`, encrypted PDF or scanned image-only PDF | 400 | Document ingestion validates type, magic bytes and extractable text |
| Point the CLI at an email domain that isn't verified | Org discovery fails (exit 5) | Domain match is governed, not guessed |

### 6.6 If something misbehaves mid-demo

| Symptom | Quick fix |
| --- | --- |
| `/ui` gives 404 or broken assets | Use `/ui/` with trailing slash; rebuild `ui/dist` and restart `api`; in Git Bash avoid `/ui/` path mangling |
| Empty tables / 403 | Check session bar org/actor/role; with direct DB access run `SET app.current_org_id = 'demo-org';` |
| `No anchors matched` | Copy the current `workspace_fingerprint` from **Overview**, or run `ei scan create --wait` then `ei anchors pull --format vscode` |
| IDE shows no red/green | Run `Engineering Intelligence: Refresh Anchors`; verify `engineeringIntelligence.endpoint`, `organizationId`, `workspaceFingerprint` |
| `ei` exit 3 / 5 | `ei auth status --json`, `ei context show`, then `ei init --email harshal.solanki@godigitaltc.com --api http://127.0.0.1:8000` |

---

## 7. Feature cheat sheet for the demo

Use this when someone asks "what else does that tab / command / setting do?"

### 7.1 Angular console (9 tabs + session bar)

Lazy routes under `ui/src/app/features/`, configured in `ui/src/app/app.routes.ts`; shared interceptors and services under `ui/src/app/core/`. Every API request carries `X-Organization-Id`, `X-Actor`, `X-Role` and optional `Authorization: Bearer <token>` from `SessionService`; errors show in the red banner, successes in the green notice banner. Presigned S3 URLs never get console auth headers.

**Session bar** — `API endpoint` (blank = same origin), `Organization` (`demo-org`), `Actor` (`alice`), `Role` (`VIEWER` / `ANALYST` / `APPROVER` / `ADMIN` / `SECURITY_APPROVER` / `PROJECT_LEAD` / `BU_MANAGER` / `ORG_ADMIN`), `JWT (production)`, **Apply session** (saves to `localStorage` key `ei-console-config` and reloads).

| Tab | Features and actions | Backend endpoints |
| --- | --- | --- |
| **Overview** (`/ui/overview`) | **Save mapping** for BU / project / environment / repository (defaults `demo-platform`, `stage3-project`, `production`, `demo-infra`, `stage3_ecs_alb_rds`); **Current context** JSON; **Create & run** assessment with `Project`, `Snapshot root`, `Mode` (`SOURCE_STATIC`, `TERRAFORM_PLAN`, `AWS_OBSERVED`); Assessments table (`Analysis`, `Project`, `Status`, `Mode`, `Workspace fingerprint`, **Inspect**), which selects the analysis across tabs and jumps to Anchors. Auto-adopts the first fingerprint into the session bar. | `GET /v1/context`, `POST /v1/scope/*`, `POST /v1/analyses`, `GET /v1/analyses` |
| **Anchors & IDE** (`/ui/anchors`) | Filters: `Workspace fingerprint`, `Analysis ID`, `File path`, `Preferred only` (default `Yes`). Anchor cards with badges (`requirement_id`, `policy_scope`, `policy_version_id`, `PREFERRED`, `tf_address`, `plan_action`, `validation_status`), **Open in VS Code: `<file>:<line>`** deep link, org/BU/project/env/option/finding metadata, proposed change unified diff, and advisory context (`Assumption`, `AI assumption`, `Evidence gap`, `Reviewer question`). | `GET /v1/anchors` |
| **Decision Package** (`/ui/decision-package`) | `Analysis ID` + **Load** (auto-loaded by **Inspect**). Validation banner (`TERRAFORM_VALIDATED` green / `STATIC_ASSESSED` amber, `stage`, `destructive`, `preferred_option_id`); policy outcomes table (PASS green, FAIL red, everything else amber); ranked options with `PREFERRED` badge, patches and advisory lists; claim-verified AI statements with `SUPPORTED` badge; raw JSON of post-change outcomes and plan actions. Pre-fills option ID into Approvals. | `GET /v1/analyses/{id}/decision-package` |
| **Approvals** (`/ui/approvals`) | **Approve option**: `Analysis ID`, `Option ID`, optional `Plan fingerprint`, `Reason`; returns approval ID and refreshes audit. **Execute authorized decision**: `Approval ID`, `Mode` (`PR` default or `APPLY`); prints result JSON. | `POST /v1/analyses/{id}/approvals`, `POST /v1/approvals/{id}/execute`, `GET /v1/audit-logs` |
| **Findings** (`/ui/findings`) | Table of `Finding` fingerprint, `Rule family`, `Title`, `Status`; type a target status from the valid state machine and click **Apply** with reason `Console triage`. | `GET /v1/findings`, `POST /v1/findings/{id}/transition` |
| **Copilot** (`/ui/copilot`) | `Analysis ID` + `Question` (default: *"Why is ORG-NET-01 failing and what evidence is missing?"*) + **Ask**; renders claim-verified JSON with coverage warnings. | `POST /v1/copilot/ask` |
| **Pipelines** (`/ui/pipelines`) | `Analysis ID`, `Repository` (default `acme/infra`), **Generate workflow**; shows `apply_allowed: false` and `workflow_yaml`. | `POST /v1/pipelines/generate` |
| **Policy Documents** (`/ui/policy-documents`) | Upload form (`file`, `policy_key`, `version`, `scope_type`, `scope_key`, `change_summary`); org-wide document library with filters; detail drawer with parsed content, exact-location sections and advisory AI draft; Preview/Download; requirements editor; Approve version button. Subcomponents in `features/policy-documents/`: `policy-upload-form`, `policy-document-library`, `policy-document-detail`, `policy-requirements-editor`, plus `policy-requirements.template.ts`. | `POST /v1/policy-documents`, `GET /v1/policy-documents`, `GET /v1/policy-documents/{id}`, `GET /v1/policy-documents/{id}/download`, `PUT /v1/policies/{version_id}/requirements`, `POST /v1/policies/{version_id}/approve` |
| **Audit** (`/ui/audit`) | **Refresh**; table of `When`, `Action`, `Actor`, `Resource` (`resource_type:resource_id`), `Reason`. | `GET /v1/audit-logs` |

### 7.2 VS Code extension (15 commands, 11 settings)

**Rendering and review:** inline red whole-line strikethrough of `before_text` plus green `+` suggested lines; hover with requirement, scope, version, Terraform address and plan action; CodeLens `Accept · Reject · <requirement> · <version> · <plan action> — View recommendation`; top-of-file `Accept all N suggestions in this file (buffer only)` / `Reject all N`; Quick Fix lightbulb with `isPreferred` marking; modal confirmation for `destructive: true`; inline diagnostics (`Warning`, `code: requirement_id`) with up to 5 evidence refs; status bar `EI: <pending> pending · <accepted> accepted · <rejected> rejected` (click to refresh); fallback ghost text + `InlayHint` when `inlineDiff.enabled` is `false`.

**Safety mechanics:** `locateBlock()` finds each anchor by its exact `before_text` block in the current buffer, so accepting one suggestion relocates the rest. Stale or overlapping anchors are skipped with an explicit reason rather than corrupting the file. `applyPlannedEdits()` uses `editor.edit(...)` — unsaved buffer only.

**Recommendation webview:** policy scope/version, org/BU/project, Terraform resource and `file:line`, option ID, `plan_action`, `validation_status`, colorized unified diff, advisory context labelled *never authoritative*, and an embedded `<endpoint>/ui/?workspace_fingerprint=<fp>` iframe with a restrictive CSP.

**Command Palette:**

| Command | What it does |
| --- | --- |
| `Engineering Intelligence: Refresh Anchors` | Recomputes/resolves fingerprint and fetches `/v1/anchors` |
| `Open Recommendation Details` | Webview for the anchor on the cursor line (or general console panel) |
| `Accept Suggestion (Editor Buffer Only)` / `Reject Suggestion` | Active-line or CodeLens-supplied anchor |
| `Accept All Suggestions in File (Editor Buffer Only)` / `Reject All Suggestions in File` | Bulk per-file actions |
| `Clear Accept/Reject Decisions` | Clears decisions for the current fingerprint |
| `Apply Preferred Change to Editor` | Quick Fix shortcut for the cursor-line anchor |
| `Bootstrap Context (Org Discovery)` | Verified-domain discovery, in-memory token, scope + approved policy selection |
| `Show CLI Context` / `Doctor (Readiness Check)` | Print `/v1/cli/context` / readiness report in Output channel |
| `Policy Catalog` / `Select Approved Policy` | Browse and select an `APPROVED` version into the session context (never mutates policy) |
| `Create & Run Assessment` / `Assessment Status` | Create/run a `SOURCE_STATIC` analysis; pick an analysis and print status, coverage, limitations |

**Settings** (all prefixed `engineeringIntelligence.`): `endpoint` (`http://127.0.0.1:8000`), `organizationId` (`demo-org`), `projectId` (`stage3-project`), `actor` (`alice`), `role` (`ANALYST`), `token` (User settings only for `AUTH_MODE=jwt`), `workspaceFingerprint` (blank = compute locally), `preferredOnly` (`true`), `inlineDiff.enabled` (`true`), `inlineDiff.confirmDestructive` (`true`), `showGhostText` (`true`, deprecated fallback), `decisionsFile` (blank uses `workspaceState`; set `.ei/review-decisions.json` to share with `ei review`).

Offline fallback: if the API is unreachable, the extension loads `<workspace>/.ei/anchors.json` (from `ei anchors pull --format vscode`) **only when its fingerprint matches the current workspace**, and the status bar shows `EI: cached anchors`.

### 7.3 Enterprise CLI (`ei`)

Global flags on every command: `--api <url>`, `--path <dir>`, `--json`. Config lives in `~/.ei/config.json` (`%APPDATA%\ei\config.json`), tokens in keyring or `~/.ei/credentials.json` (`0600`), repo context in `<repo>/.ei/context.json`, anchors in `.ei/anchors.json`, shared decisions in `.ei/review-decisions.json`. None of those workspace files contain tokens.

| Command group | Commands | Notes |
| --- | --- | --- |
| `ei auth` | `login`, `status`, `logout` | `login` uses `/v1/cli/auth/demo` (local only; disabled in `RUNTIME_PROFILE=production`) |
| `ei init` | `init --email --org --bu --project --env --repo --root --role` | 4-step bootstrap: discover → auth → context options → select; auto-selects approved org policy (`AUTO_ORG_DOMAIN`) |
| `ei context` | `show`, `sync`, `clear` | Inspect or refresh cached `.ei/context.json` |
| `ei policy` | `catalog`, `select`, `documents list` | `select --scope org\|bu\|project --policy --version [--assign --reason]`; `documents list` is read-only (upload/publish/approve are console-only) |
| `ei scan` | `create [--wait]`, `status <analysis_id>` | Fingerprint as idempotency key; `--wait` runs the 8 stages immediately |
| `ei anchors` | `pull --format json\|vscode [--output --preferred-only --fingerprint]` | Writes `.ei/anchors.json` and merges non-secret `engineeringIntelligence.*` keys into `.vscode/settings.json` |
| `ei review` | `show`, `accept <selector>`, `reject <selector>`, `accept-all`, `reject-all`, `status`, `clear` | Terminal red/green diff parity with VS Code; selector = 1-based index, `anchorKey`, `requirement_id`, `option_id` or `file:line`; accept flags `--dry-run`, `--patch <file>`, `--buffer <dir>`, `--yes` |
| `ei doctor` | `doctor --json` | Reports Git email/remote, API URL, authentication, context, workspace fingerprint |

Exit codes: `0` OK, `2` usage / missing Git email, `3` auth, `4` forbidden, `5` context required (`409 CLI_CONTEXT_REQUIRED`), `6` other API error, `7` conflict.

---

## 8. Tech stack and infrastructure

### Stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12+, FastAPI 0.115+, Uvicorn, SQLAlchemy 2.0+, Alembic 1.13+, Pydantic 2.10+, psycopg 3, python-hcl2 7, boto3, httpx, pypdf, python-docx |
| Database | PostgreSQL 16 (RLS, immutability and append-only triggers; SQLite only for fast unit tests) |
| Console | Angular 22, TypeScript 6, RxJS 7.8, served same-origin at `/ui` |
| VS Code extension | TypeScript 5.7 (`@types/vscode ^1.90.0`), Node test runner, packaged as `.vsix` |
| CLI | Python 3.10+, `httpx`, optional `keyring`; wheel + sdist |
| AI gateway | `deterministic_mock` locally; `openai_compatible`, `anthropic`, `azure_openai`, `bedrock` via `ModelRouter` |
| Terraform validation | Optional isolated `hashicorp/terraform:1.9.8` container |
| CI/CD | GitHub Actions, GHCR images, Docker Compose, EKS manifests, CloudFormation for S3 |

### Local Compose stack (`infra/docker-compose.yml`)

Profiles: `demo`, `dev`, `prod`, `isolated`, `graph`. The `demo` profile runs `postgres:16-alpine` (host port 5433), `migrate` (`alembic upgrade head`), `api` (`:8000`, mounts fixtures read-only and the built UI), `worker` (`python -m app.workers.runner`), and `seed` (`python -m app.demo.seed`). `dev` adds hot-reload Angular on `:4200`; `graph` adds optional Neo4j 5.23; `isolated` adds the networkless Terraform worker. All services set `no-new-privileges:true`.

Key flags in `infra/.env.example`: `RUNTIME_PROFILE=local`, `AUTH_MODE=trusted_headers`, `WORKER_ENABLED=true`, `TERRAFORM_RUNNER=none`, `APPLY_ENABLED=false`, `UI_ENABLED=true`, `DOCUMENT_STORAGE_BACKEND=local`, `MAX_POLICY_DOC_BYTES=10485760`, `PRESIGNED_URL_TTL_SECONDS=900`. Enterprise flags `ENTERPRISE_RBAC_ENABLED`, `INTERACTIVE_CONTEXT_REQUIRED`, `CLI_SESSION_TTL_MINUTES=720`, `CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE=20`, `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=false`. `scripts/preflight.sh` checks the Docker daemon, Compose and guardrails.

### AWS Demo

EC2 (`t3.medium`, Docker Compose `--profile demo`) in a public subnet behind an ALB with ACM/Route53 HTTPS, plus RDS PostgreSQL 16 Multi-AZ in private subnets with TLS, encryption and PITR. `RUNTIME_PROFILE=local`, `AUTH_MODE=jwt`, demo CLI login enabled for one-command `ei init`, IP/VPN restricted. Secrets in Secrets Manager / SSM; logs and `/metrics` to CloudWatch. Policy originals in a private, versioned, AES-256 S3 bucket accessed through an EC2 instance profile, with presigned GET for browser previews.

### AWS Production

EKS manifests in `infra/k8s/` (`api.yaml`, `worker.yaml`, `migrate-job.yaml`, `configmap.yaml`) for separated api/worker/migrate deployments, or hardened EC2 Compose + RDS. `RUNTIME_PROFILE=production`, `AUTH_MODE=jwt`, `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true`, demo login disabled at `backend/app/api/public/v1/cli.py`, verified org domains and scoped memberships. S3 accessed via IRSA. No trusted headers, no autonomous apply.

### CI/CD

- `.github/workflows/ci.yml` runs on PRs and pushes to `main`: Ruff check + format, mypy, pytest, contract schema export check (`export_schemas --check`), Docker build, Angular build, VS Code extension compile/test, CLI checks and a full Compose demo smoke test verifying `/ui`, `/v1/analyses`, `/v1/anchors` and the `rds.tf:46` `ORG-NET-01` anchor.
- `.github/workflows/deploy.yml` runs on `push` to `main` after CI succeeds (Demo only) and on `v*` tags (GitHub Release with the `.vsix`, CLI wheel/sdist, plus reviewer-gated Production rollout), with `workflow_dispatch` for manual target/component selection. It publishes GHCR sha/semver tags and rolls out with healthcheck and rollback.

**No-autonomous-apply rule (ADR-55):** CI/CD ships *this platform's own artifacts only*. It never runs `terraform apply`, never merges PRs and never performs customer deployment. Generated CI workflows are plan-only (`apply_allowed: false`, `autonomous_apply: false`).

---

## 9. Two more worked examples

### 9.1 `ORG-BASELINE v2.0` from PDF to approved policy

Suppose the security owner revises the baseline and uploads `org_baseline_v2.pdf` in **Policy Documents**:

1. `POST /v1/policy-documents` validates `.pdf`/`.docx`, ≤ 10 MB, magic bytes, reject encrypted/scanned/empty files, and rejects duplicate content hash (`409 DUPLICATE_POLICY_DOCUMENT`) or duplicate version label.
2. It creates a **DRAFT** `policy_versions` row and an append-only `policy_documents` row with `s3_url` (`s3://...` or `local://...`), SHA-256 `content_hash`, `parsed_text`, exact-location `parsed_sections` and advisory `ai_draft`. Audits `policy_document_uploaded` and `policy_version_drafted`.
3. A `SECURITY_APPROVER` / `ORG_ADMIN` reviews the AI draft (advisory only), publishes validated `PolicyRequirement` JSON via `PUT /v1/policies/{version_id}/requirements`, binding `source_provenance.document_id` to the document row. A second publish returns `409 REQUIREMENTS_ALREADY_PUBLISHED`.
4. Explicit `POST /v1/policies/{version_id}/approve` with a human reason performs the **one permitted immutable update** (`DRAFT → APPROVED`) and sets `approved_by`, `approved_at`, `effective_from`. Approving twice returns 409.
5. Existing analyses are unaffected: their `policy_snapshots` still hold `v1.0`. New analyses use `v2.0` only once a `policy_assignments` row points to it (pinned) or `EFFECTIVE_DATE` selects the newest approved version.

That's the whole "policy approval is a human act" story in five steps.

### 9.2 An exception that never launders a FAIL into a PASS

An `APPROVER` creates a 30-day time-boxed exception with `POST /v1/exceptions` (`exception_id`, `requirement_id`, `scope`, `reason`, `compensating_controls`, `valid_from`, `expires_at`; `expires_at` must be after `valid_from`). The row lands in `policy_exceptions`, audited as `policy_exception_created`.

On the next analysis, `policy_resolution` loads active exceptions into the frozen `policy_snapshots`. During `policy_evaluation`, the underlying `ORG-NET-01` `FAIL` **is retained**, and a companion `EXCEPTION_APPROVED` row is emitted so the exception is visible without erasing the failure. Missing or partial evidence still cannot become PASS. If you later want to change the Terraform, you still go through review, approval and `authorized_executions`.

Findings follow their own state machine in `finding_lifecycle.py`: `NEW → OPEN → IN_PROGRESS → RESOLVED` (with `ACCEPTED_RISK`, `EXCEPTION`, `REOPENED`, `SUPERSEDED` paths), each transition appended to `finding_status_history` with actor, reason and optional `recommendation_id` / `exception_id`. Illegal transitions return 409.

### 9.3 CLI ↔ IDE shared review decisions

`ei anchors pull --format vscode` writes `.ei/anchors.json` and non-secret workspace settings. Setting `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` makes `ei review accept` / `reject` and VS Code Accept/Reject read and write the same fingerprint-keyed decision map. Accepting in the terminal means the IDE shows the anchor as accepted; switching to a new analysed fingerprint intentionally resets decisions so you never carry an old approval onto new Terraform.

---

## 10. End-user guide and best practices

### Pick the right surface

| I want to… | Use |
| --- | --- |
| Get set up on a repo and know which approved policy applies | `ei init` + `ei doctor` |
| See a policy violation while editing Terraform | VS Code extension inline red/green |
| Review a diff from the terminal or a script | `ei review` |
| Understand the full evidence chain, options and validation | Console **Decision Package** |
| Upload a policy document, publish requirements, approve a version | Console **Policy Documents** |
| Approve a fix, hand off a PR patch, triage findings, ask Copilot, check audit | Console |

### Day-to-day flow

1. **Bootstrap once per repo:** `ei init --email <you>@<verified-domain> --api <url> --path <tf-root>`. Confirm with `ei context show` and `ei policy catalog`.
2. **Wire the IDE:** `ei anchors pull --format vscode --path <tf-root>`, open the root in VS Code, run **Refresh Anchors**. Put your `engineeringIntelligence.token` in VS Code **User settings** in JWT mode — never in workspace settings.
3. **Scan when Terraform changes:** `ei scan create --wait` (or **Create & run** in **Overview**). Note the printed `workspace_fingerprint`.
4. **Review where you work:** accept/reject in VS Code or `ei review`. Remember Accept is an edit suggestion, not an approval. Save the edited Terraform, review `git diff`, and open a PR normally.
5. **Govern in the console:** inspect **Decision Package**, approve the option as an approver, execute `PR` mode, triage **Findings**, and check **Audit**.

### Roles and capabilities

`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD` is the scoped hierarchy; `SECURITY_APPROVER` handles requirement publication and policy/option approval; `ANALYST` and `VIEWER` are read/review roles. In enterprise mode, roles come from JWT claims (with `memberships` as the intended persisted store) and capabilities are checked server-side. **A verified email domain is only a discovery hint** — it discovers the org and auto-selects the approved org policy, never grants a role, never approves policy, never applies infrastructure.

### Best practices that keep you out of trouble

- **Always check coverage and limitations before trusting a PASS.** `SOURCE_STATIC` cannot prove runtime reachability or effective IAM permissions. Amber is a feature.
- **Treat fingerprint mismatches as a stop sign.** Edit Terraform → re-scan → re-pull anchors. Never hand-edit an anchor file to make a suggestion fit.
- **Keep tokens out of the repo.** CLI uses keyring or a `0600` file; IDE uses User settings; `ei anchors pull --format vscode` deliberately merges only non-secret keys. `.gitignore` excludes `credentials.json`, `config.json`, `.ei/` and `.angular/`.
- **Use `--dry-run` before bulk CLI accepts** and keep `inlineDiff.confirmDestructive` on for `destructive: true` suggestions.
- **One command, one purpose in governance:** upload and approve policy in the console, approve options in the console, execute `PR` by default. Leave `APPLY_ENABLED=false` and `TERRAFORM_RUNNER=none` unless a named human has explicitly authorized an apply with short-lived scoped credentials.
- **Publish human-reviewed requirements only.** The AI extraction draft is a starting point, not authority.
- **Use exceptions sparingly and always with compensating controls and an expiry.** They sit alongside the FAIL, not in place of it.
- **Check the audit log after any governance action** — if it isn't in `audit_logs`, it didn't happen through the governed path.
- **Bound RLS connections in direct SQL tools** with `SET app.current_org_id = 'demo-org';` before querying.

---

## 11. Candid notes for lead and staff engineers

This section is what you keep for the Q&A so you don't oversell.

**What's genuinely enforced:** tenant RLS with `FORCE`, nine immutable tables and eight append-only tables via Postgres triggers, deterministic policy evaluation, claim-verified advisory AI, fingerprint-bound anchors with a shared diff planner between CLI and IDE, human-only approval and execution with fingerprint checks, private versioned document storage with short-lived presigned URLs, and a networkless isolated Terraform worker profile.

**What is deliberately not wired yet:**

- Five **model-only** tables — `memberships`, `policy_rule_bundles`, `resource_identities`, `tool_executions`, `user_identities`. They're in the schema and models for enterprise RBAC, evaluator caching, physical resource identity and tool telemetry, but no runtime reader or writer touches them yet. Runtime roles come from JWT claims or `cli_sessions.roles_json`.
- Two **write-only** tables — `cloud_connections` (registration endpoint exists, no provider consumer) and `policy_assignment_selections` (immutable selection history written by CLI endpoints, read via SQL/audit tooling).
- `SOURCE_STATIC` is the mode that actually runs. `TERRAFORM_PLAN`, `AWS_OBSERVED`, live graph sync via Neo4j and isolated Terraform validation are optional profiles/contracts, not the default demo path.
- `LLM_PROVIDER=deterministic_mock` by default; no external model is required to run or demo the product.
- Unit tests use SQLite for speed; RLS and triggers are Postgres-only and are exercised by the Compose demo smoke test.

**Trade-offs worth defending:**

- *One migration (`0001_initial_schema.py`) instead of incremental migrations.* For a v1.3 proof-of-platform this keeps the RLS and trigger definitions in one auditable place; the cost is that schema changes require recreating the database volume, which is called out in the README.
- *Application-level IDs for most cross-table references, only 24 real FKs.* Tenant-scoped business keys (`demo-org`, `stage3-project`, `ORG-NET-01`, `rds.tf:46`) are what APIs and clients exchange, and services validate them. FKs are reserved for hard parent/child lifetime relationships.
- *Immutable artifacts plus one recomputable table.* `policy_evaluations` is delete-and-reinserted per analysis because evaluations are a pure function of a frozen `policy_snapshots` row and an immutable `repository_snapshots` row. Everything else that matters is immutable or append-only.
- *Static analysis first.* It works on any Terraform repo without cloud credentials, produces deterministic evidence at exact line numbers, and is honest about what it cannot prove.
- *No autonomous apply, ever in automation.* A staff engineer should be able to audit the entire deployment pipeline and confirm that no path from CI to production can call `terraform apply` on customer infrastructure.

**Where we'd take it next:** wire `memberships` and `user_identities` to the OIDC login path so RBAC is database-backed; connect `cloud_connections` to a read-only AWS collector for `AWS_OBSERVED` mode; enable the isolated Terraform runner for `VALIDATED` (not just `STATIC_ASSESSED`) recommendations; add incremental Alembic migrations before multiple environments exist; and add claim-verification regression fixtures for each model provider.

---

## 12. Where to look next

| Question | Document |
| --- | --- |
| What each function reads and writes, table by table | [docs/data-model-and-flow.md](data-model-and-flow.md) and `Purpose:` / `Use case:` / `Tables:` docstrings in `backend/app/**/*.py` |
| Full CLI commands, flags, exit codes, troubleshooting | [docs/cli-guide.md](cli-guide.md), [cli/README.md](../cli/README.md) |
| Full console tab reference and policy document workflow | [docs/ui-guide.md](ui-guide.md) |
| Full extension commands, settings and demo walkthrough | [docs/extension-guide.md](extension-guide.md), [ide/vscode/README.md](../ide/vscode/README.md) |
| Bring up the local stack | [docs/run-local.md](run-local.md) |
| Deploy all components, AWS Demo and Production topology | [docs/deployment.md](deployment.md), [docs/run-production.md](run-production.md) |
| Why the architecture is shaped this way | [docs/adr/INDEX.md](adr/INDEX.md), especially ADR-54–ADR-59 |
| Threat model and open items | [docs/threat_model.md](threat_model.md), [docs/open_questions.md](open_questions.md) |
