# Data model and end-to-end data flow

This document is the map of the Engineering Intelligence PostgreSQL schema: **all 50 tables** created by the single migration [`backend/alembic/versions/0001_initial_schema.py`](../backend/alembic/versions/0001_initial_schema.py) from the SQLAlchemy models in [`backend/app/db/models/`](../backend/app/db/models/), grouped **chronologically** by the lifecycle that fills them, followed by the cross-cutting invariants (RLS, immutability, append-only, foreign keys) and a **worked end-to-end example** using the seeded demo data (`demo-org` → `harshal.solanki@godigitaltc.com` → `ORG-NET-01` on `rds.tf:46`).

The schema is the persistence half of the v1.3 architecture; the behaviour half lives in the backend code. Every function and method in `backend/app/**/*.py` carries a structured docstring with `Purpose:`, `Use case:` and `Tables:` lines naming the exact `__tablename__` values it reads or writes (directly or through the functions it calls). `Tables: none (pure helper)` marks functions that never touch the database. Use those docstrings when you need the function-level source of truth; this document gives the table-level view.

## How to read this document

- **Chronology.** Layers 1–3 are created before an assessment can run (tenancy/identity, scope mapping, policy catalog and documents). Layers 4–8 are produced by one assessment run, in the order of the 8 pipeline stages. Layer 9 is created only by an explicit human decision, and Layer 10 records everything across the lifecycle.
- **Paths.** All `Written by` / `Read by` paths are relative to `backend/app/`. `workflow` means `workflows/security_assessment.py`; `runner` means `workers/runner.py`; `seed` means `demo/seed.py`; `api/router` means `api/public/v1/router.py`; `api/cli` means `api/public/v1/cli.py`; `api/policy-docs` means `api/public/v1/policy_documents.py`.
- **Markers.** `RLS` = table has `organization_id` and therefore gets a PostgreSQL row-level security policy. `immutable` = listed in `IMMUTABLE_TABLES`. `append-only` = listed in `APPEND_ONLY_TABLES`. `model-only` = the table exists in the schema and models but no runtime code or docstring `Tables:` line references it yet (5 tables: `memberships`, `policy_rule_bundles`, `resource_identities`, `tool_executions`, `user_identities`).
- **Keys.** Every table has a 36-character string surrogate `id` (`IDMixin`); most also have `created_at` / `updated_at` (`TimestampMixin`). Business keys (shown per table) are what the APIs, CLI and contracts actually exchange.

## Schema at a glance

| # | Layer | Created when | Tables (count) |
| --- | --- | --- | --- |
| 1 | Tenancy, identity and access | Seed / admin bootstrap / CLI login | `organizations`, `organization_domains`, `user_identities`, `memberships`, `cli_sessions`, `policy_assignment_selections`, `cloud_connections`, `resource_identities` (8) |
| 2 | Scope mapping | Seed or console `/v1/scope/*` before any analysis | `business_units`, `projects`, `environments`, `repositories`, `terraform_roots` (5) |
| 3 | Policy catalog, documents and assignments | Seed fixtures or console policy-document upload + approval | `policies`, `policy_versions`, `policy_documents`, `policy_requirements`, `policy_rule_bundles`, `policy_assignments`, `policy_exceptions` (7) |
| 4 | Assessment orchestration and repository snapshot | `POST /v1/analyses` and the `infrastructure_scan` stage | `analyses`, `stage_executions`, `repository_snapshots`, `terraform_files`, `modules`, `tool_executions`, `coverage_records` (7) |
| 5 | Infrastructure graph and evidence | `infrastructure_scan` (parse + scan + persist) | `resources`, `resource_attributes`, `resource_relationships`, `evidence` (4) |
| 6 | Policy snapshots, evaluations and findings | `policy_resolution`, `policy_evaluation` and `reconcile_findings` | `policy_snapshots`, `policy_evaluations`, `findings`, `finding_occurrences`, `finding_status_history` (5) |
| 7 | Advisory AI | `ai_explanation`, `ai_recommendation_enrichment` and `/v1/copilot/ask` | `prompt_versions`, `ai_context_snapshots`, `ai_task_runs`, `ai_claims` (4) |
| 8 | Recommendations, validation, decision package and anchors | `recommendation`, `validation` and `decision_package` stages | `recommendations`, `recommendation_options`, `remediation_patches`, `validation_results`, `validation_reports`, `decision_packages`, `recommendation_anchors` (7) |
| 9 | Human authorization and execution | Console approval + execute actions only | `approval_decisions`, `authorized_executions` (2) |
| 10 | Audit | Every mutating API, workflow, CLI and policy action | `audit_logs` (1) |

**Total: 50 tables.** Model source map:

| Model module | Tables |
| --- | --- |
| `db/models/tenancy.py` | `organizations`, `business_units`, `projects`, `repositories`, `terraform_roots`, `environments`, `cloud_connections`, `resource_identities`, `memberships`, `organization_domains`, `user_identities`, `cli_sessions`, `policy_assignment_selections`, `audit_logs` (14) |
| `db/models/policy.py` | `policies`, `policy_documents`, `policy_versions`, `policy_requirements`, `policy_rule_bundles`, `policy_assignments`, `policy_snapshots`, `policy_evaluations`, `policy_exceptions` (9) |
| `db/models/workflow.py` | `analyses`, `stage_executions` (2) |
| `db/models/infrastructure.py` | `repository_snapshots`, `terraform_files`, `modules`, `resources`, `resource_attributes`, `resource_relationships`, `evidence`, `findings`, `finding_occurrences`, `finding_status_history`, `coverage_records`, `tool_executions`, `validation_reports` (13) |
| `db/models/ai.py` | `prompt_versions`, `ai_context_snapshots`, `ai_task_runs`, `ai_claims` (4) |
| `db/models/recommendation.py` | `recommendations`, `recommendation_options`, `remediation_patches`, `validation_results`, `decision_packages`, `recommendation_anchors`, `approval_decisions`, `authorized_executions` (8) |

## Lifecycle diagram

```mermaid
flowchart TD
    subgraph SETUP["Setup: tenancy, scope mapping, policy catalog (seed or console)"]
        ORG["organizations<br/>id = key = demo-org"] --> DOM["organization_domains"]
        ORG --> BU["business_units"] --> PRJ["projects"] --> ENV["environments"]
        PRJ --> REPO["repositories"] --> TFR["terraform_roots"]
        ORG --> POL["policies"] --> PV["policy_versions"] --> PREQ["policy_requirements"]
        POL --> PASSIGN["policy_assignments"]
    end

    subgraph CLIFLOW["Enterprise CLI bootstrap (optional)"]
        DISC["POST /v1/cli/bootstrap/discover"] --> SESS["cli_sessions"]
        SESS --> SEL["policy_assignment_selections"]
    end

    subgraph ASSESS["Assessment pipeline: analyses + 8 stage_executions"]
        A0["POST /v1/analyses or worker claim"] --> S1["1 infrastructure_scan"]
        S1 --> S2["2 policy_resolution"]
        S2 --> S3["3 policy_evaluation"]
        S3 --> S4["4 ai_explanation (advisory)"]
        S4 --> S5["5 recommendation (in-memory)"]
        S5 --> S6["6 validation"]
        S6 --> S7["7 ai_recommendation_enrichment (advisory)"]
        S7 --> S8["8 decision_package"]
    end

    S1 --> W1["repository_snapshots, terraform_files, modules<br/>resources, resource_attributes, resource_relationships<br/>evidence, coverage_records, validation_reports<br/>findings, finding_occurrences, analyses.workspace_fingerprint"]
    S2 --> W2["policy_snapshots (immutable)"]
    S3 --> W3["policy_evaluations<br/>ORG-NET-01 FAIL on aws_security_group_rule.db_ingress_bad"]
    S4 --> W4["ai_context_snapshots, ai_task_runs, ai_claims"]
    S6 --> W6["recommendations, recommendation_options<br/>remediation_patches, validation_results"]
    S7 --> W7["ai_context_snapshots, ai_task_runs, ai_claims"]
    S8 --> W8["decision_packages (immutable)<br/>recommendation_anchors (immutable)<br/>analyses status, coverage, limitations, versions"]

    W8 --> REVIEW["Review: console /ui, ei review, VS Code inline anchors<br/>GET /v1/analyses/{id}/decision-package, GET /v1/anchors"]
    REVIEW --> APPROVE["POST /v1/analyses/{id}/approvals<br/>approval_decisions (immutable)"]
    APPROVE --> EXEC["POST /v1/approvals/{id}/execute<br/>authorized_executions (immutable, one per approval)"]
    APPROVE --> AUD["audit_logs (append-only)"]
    EXEC --> AUD

    subgraph DOCS["Policy document branch (console only)"]
        UPL["POST /v1/policy-documents (PDF/DOCX)"] --> PDOC["policy_versions DRAFT + policy_documents (append-only)"]
        PDOC --> UREQ["PUT /v1/policies/{version_id}/requirements"] --> PREQ2["policy_requirements (append-only)"]
        PREQ2 --> APV["POST /v1/policies/{version_id}/approve"] --> PV2["policy_versions DRAFT to APPROVED<br/>the only allowed immutable update"]
    end
    PV2 -.->|next policy_resolution| POL
    DISC -.->|reads| DOM
    DISC -.->|reads| PASSIGN
    SETUP -.->|provides scope and policy| ASSESS
```

---

## 1 · Tenancy, identity and access (8 tables)

Everything is anchored on `organizations`; each tenant-scoped column stores the organization key (`demo-org`), which equals `organizations.id` by default and is the value PostgreSQL compares against `current_setting('app.current_org_id')`.

### `organizations`

- **Purpose:** Root tenant row; every tenant-scoped row, RLS binding and audit entry keys off it.
- **Use case:** `demo-org` ("Demo Organization") seeded by `seed`; `GET /v1/context` and CLI discovery resolve it by key.
- **Written by:** `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/router.py`, `demo/seed.py`.
- **Key fields & invariants:** `key` unique (String(64)); `name`. `Organization.__init__` defaults `id = key`, so tenant foreign keys reference `organizations.id` with the stable key. No `organization_id` column (this is the tenant itself, no RLS).

### `organization_domains`

- **Purpose:** Verified email-domain → organization mapping used by CLI bootstrap discovery.
- **Use case:** `godigitaltc.com` is mapped to `demo-org` with `is_verified = true`, `verification_method = ADMIN_SEED`; `ei init --email harshal.solanki@godigitaltc.com` discovers `demo-org`.
- **Written by:** `demo/seed.py::seed` (domain registration itself is an admin/console task).
- **Read by:** `api/public/v1/cli.py` (`discover`, `demo_login`).
- **Key fields & invariants:** `organization_id` FK → `organizations.id` (RESTRICT); `domain` unique; `is_verified`, `verification_method`, `verified_at`, `created_by`. **RLS**; index `ix_org_domains_domain_verified (domain, is_verified)`. A verified domain is only a discovery hint: it never grants a role, selects a role, or mutates/approves policy.

### `user_identities`

- **Purpose:** Links an external identity-provider subject to one normalized email per organization.
- **Use case:** A user signing in through an OIDC provider is matched to their organization account by `(provider, subject)` and `email_normalized`.
- **Written by:** **model-only** today (no runtime writer or reader).
- **Read by:** **model-only** today.
- **Key fields & invariants:** `organization_id`, `email`, `email_normalized` (indexed), `provider`, `subject`, `email_verified`, `last_login_at`; unique `uq_identity_provider_subject (provider, subject)`. **RLS**.

### `memberships`

- **Purpose:** Scoped role assignments: which actor holds which role at which organization / business-unit / project scope.
- **Use case:** Seeded or admin-managed membership rows would back enterprise RBAC (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`, plus `SECURITY_APPROVER`, `ANALYST`, `VIEWER`) when JWT claims carry the roles.
- **Written by:** **model-only** today (runtime RBAC roles come from JWT claims or `cli_sessions.roles_json`).
- **Read by:** **model-only** today.
- **Key fields & invariants:** `organization_id`, `actor`, `role`, `scope_type`, `scope_id`, `email`, `identity_subject`, `status`, `invited_by`; unique `uq_membership_scope_role (organization_id, actor, scope_type, scope_id, role)` plus index `ix_memberships_scope`. **RLS**.

### `cli_sessions`

- **Purpose:** Persists hashed enterprise CLI sessions (token, actor, scoped roles, bound context and selected policy refs).
- **Use case:** `POST /v1/cli/auth/demo` (local only) or OIDC login issues an `ei_sess_…` token; `POST /v1/cli/context/select` stores `demo-org` / `demo-platform` / `stage3-project` / fingerprint and `selected_policy_refs` on the session.
- **Written by:** `shared/security/sessions.py::issue_cli_session` (called by `api/public/v1/cli.py::demo_login`); updated by `api/public/v1/cli.py::select_context` and `shared/security/sessions.py::resolve_cli_session_token` (`last_seen_at`).
- **Read by:** `shared/security/sessions.py::resolve_cli_session_token` (request middleware), `api/public/v1/cli.py` (`get_context`, `select_context`), `main.py` auth middleware.
- **Key fields & invariants:** `token_hash` unique — only the SHA-256 of `ei_sess_*` tokens is stored, never the raw token; `organization_id`, `actor`, `actor_email`, `role`, `roles_json` (scoped roles), `scope_type`/`scope_id`, `business_unit_id`, `project_id`, `environment_id`, `repository_id`, `terraform_root_id`, `workspace_fingerprint`, `selected_policy_refs`, `auth_method`, `expires_at`, `revoked_at`, `last_seen_at`. **RLS**; index `ix_cli_sessions_org_actor (organization_id, actor)`.

### `policy_assignment_selections`

- **Purpose:** Append-only history of which approved policy version a CLI session (or admin) selected at a scope.
- **Use case:** `ei init` auto-applies `ORG-BASELINE v1.0` with `source = AUTO_ORG_DOMAIN`; a user choosing `PROJECT-ADDON v1.0` for `stage3-project` records `source = USER_SELECTED`; `PUT /v1/cli/policy-assignments` records `source = ADMIN_ASSIGNED`.
- **Written by:** `api/public/v1/cli.py` (`select_context`, `upsert_policy_assignment`).
- **Read by:** no runtime reader (write-only audit trail read via SQL/audit tooling).
- **Key fields & invariants:** `organization_id`, `cli_session_id`, `scope_type`, `scope_id`, `policy_id`, `policy_version_id`, `source` (`AUTO_ORG_DOMAIN` | `USER_SELECTED` | `ADMIN_ASSIGNED`), `selected_by`, `created_at`, `immutable = true`. **RLS + immutable**.

### `cloud_connections`

- **Purpose:** Read-only cloud account connection metadata (role ARN, external id, account ids, permitted regions, status) for future provider-backed evidence collection.
- **Use case:** Console `POST /v1/scope/cloud-connections` registers a read-only role for an account; analyses remain `SOURCE_STATIC` until a provider integration consumes it.
- **Written by:** `api/public/v1/router.py::create_cloud_connection`.
- **Read by:** no runtime reader today (write-only registration endpoint so far).
- **Key fields & invariants:** `organization_id`, `name`, `role_arn`, `external_id`, `account_ids` (JSON), `permitted_regions` (JSON), `status`. **RLS**.

### `resource_identities`

- **Purpose:** Cross-analysis stable identity for a physical cloud resource (`provider, account_id, region, physical_id`), distinct from per-analysis `resources` rows.
- **Use case:** Would let findings or evidence refer to the same real-world resource across repeated analyses and accounts.
- **Written by:** **model-only** today.
- **Read by:** **model-only** today.
- **Key fields & invariants:** `organization_id`, `project_id`, `environment_id`, `provider`, `account_id`, `region`, `physical_id`, `terraform_address`; unique `uq_physical_resource (organization_id, provider, account_id, region, physical_id)`. **RLS**.

---

## 2 · Scope mapping (5 tables)

Scope tables are the hierarchy that turns a repository root and environment into the context an assessment runs in. They are created by the seed or by console `/v1/scope/*` endpoints; CLI and extension do not create them. `shared/evidence/workspace.py::resolve_scope_mapping` walks `terraform_roots → repositories → environments → projects → business_units` to resolve a workspace fingerprint to a scope.

### `business_units`

- **Purpose:** Organizational grouping between the tenant and projects; one level of the enterprise role scope hierarchy.
- **Use case:** `demo-platform` ("Platform Engineering") is the parent of `stage3-project` and the scope for `BU_MANAGER`.
- **Written by:** `api/public/v1/router.py::create_business_unit`, `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `domains/policy_engine/effective_policy.py`, `shared/evidence/workspace.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id` FK → `organizations.id` (RESTRICT), `key`, `name`; unique `uq_bu_org_key (organization_id, key)`. **RLS**.

### `projects`

- **Purpose:** Project scope that owns environments, repositories, analyses and project-level policy assignments.
- **Use case:** `stage3-project` ("Stage 3 ECS/ALB/RDS") under `demo-platform`; project-scoped policy `PROJECT-ADDON` is assigned to it.
- **Written by:** `api/public/v1/router.py::create_project`, `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `domains/policy_engine/effective_policy.py`, `shared/evidence/workspace.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id` FK → `organizations.id` (RESTRICT); `business_unit_id` FK → `business_units.id` (SET NULL); `key`, `name`; unique `uq_project_org_key (organization_id, key)`. **RLS**.

### `environments`

- **Purpose:** Deployment environment within a project, carrying the AWS account ids, regions and variable-set reference used for applicability.
- **Use case:** `production` under `stage3-project` with `account_ids = ["111122223333"]` and `regions = ["us-east-1"]`; `ORG-NET-01` applies to `production`.
- **Written by:** `api/public/v1/router.py::create_environment`, `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `shared/evidence/workspace.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `project_id` FK → `projects.id` (RESTRICT), `key`, `account_ids` (JSON), `regions` (JSON), `variable_set_ref`; unique `uq_env_project_key (project_id, key)`. **RLS**.

### `repositories`

- **Purpose:** Repository record (key, provider, default branch) linked to a project.
- **Use case:** `demo-infra` (provider `local`) under `stage3-project`; `repositories.key` + `terraform_roots` identify the seeded fixture workspace.
- **Written by:** `api/public/v1/router.py::create_repository`, `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/router.py`, `shared/evidence/workspace.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id` FK → `organizations.id` (RESTRICT), `project_id` FK → `projects.id` (RESTRICT), `key`, `provider`, `default_branch`; unique `uq_repo_scope (organization_id, project_id, key)`. **RLS**.

### `terraform_roots`

- **Purpose:** Maps a Terraform root path + workspace in a repository to an environment; the join that makes a workspace fingerprint resolvable to scope.
- **Use case:** `root_path = "stage3_ecs_alb_rds"`, `workspace = "default"`, `environment_id = production`, `mapped = true`; the IDE/CLI computes the workspace fingerprint and the backend maps it here.
- **Written by:** `api/public/v1/router.py` (repository/root mapping endpoints), `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/router.py`, `shared/evidence/workspace.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `repository_id` FK → `repositories.id` (RESTRICT), `environment_id` FK → `environments.id` (SET NULL), `root_path`, `workspace`, `mapped`; unique `uq_tf_root (repository_id, root_path, workspace)`. **RLS**.

---

## 3 · Policy catalog, documents, requirements and assignments (7 tables)

Policy data exists before an assessment and is frozen per analysis in Layer 6 (`policy_snapshots`). Approved policy versions are immutable; the only immutable-table update allowed anywhere in the schema is `policy_versions.status` moving `DRAFT → APPROVED` during human approval.

### `policies`

- **Purpose:** Policy catalog entry (key, name, owner, platform-safeguard flag) per organization.
- **Use case:** `ORG-BASELINE` ("Org Baseline") and `PROJECT-ADDON` ("Project Addon") seeded for `demo-org`.
- **Written by:** `workflows/policy_ingestion.py::load_policy_fixture`, `demo/seed.py::seed`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/policy_documents.py`, `workflows/policy_ingestion.py`.
- **Key fields & invariants:** `organization_id`, `key`, `name`, `owner`, `platform_safeguard`; unique `uq_policy_org_key (organization_id, key)`. **RLS**.

### `policy_versions`

- **Purpose:** Versioned, immutable policy releases with explicit human approval metadata.
- **Use case:** `ORG-BASELINE v1.0` and `PROJECT-ADDON v1.0` are seeded `APPROVED`; uploading a new PDF `v2.0` creates a `DRAFT` row that becomes `APPROVED` only after requirements are published and an approver calls `POST /v1/policies/{version_id}/approve`. Selecting a DRAFT version for a CLI context returns 409.
- **Written by:** `workflows/policy_ingestion.py` (`load_policy_fixture`, `ingest_policy_document` creates DRAFT, `approve_policy_version` sets APPROVED).
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `domains/policy_engine/effective_policy.py`, `runner`, `workflow`, `workflows/policy_ingestion.py`.
- **Key fields & invariants:** `organization_id`, `policy_id` FK → `policies.id` (RESTRICT), `version`, `status` (`DRAFT` | `APPROVED`), `approved_by`, `approved_at`, `effective_from`, `retired_at`, `change_summary`, `immutable = true`; unique `uq_policy_version (policy_id, version)`. **RLS + immutable**; the trigger allows only `DRAFT → APPROVED`.

### `policy_documents`

- **Purpose:** Append-only record of an uploaded PDF/DOCX original in private versioned storage plus its parsed text/sections and advisory AI draft.
- **Use case:** Uploading `org_baseline_v2.pdf` creates a `DRAFT` `policy_versions` row and a `policy_documents` row with `s3_bucket`, `s3_key`, `s3_url` (`s3://…` on AWS, `local://local-policy-docs/…` in Compose), SHA-256 `content_hash`, `parsed_text`, `parsed_sections` and the AI extraction draft. Identical re-upload returns 409 `DUPLICATE_POLICY_DOCUMENT`.
- **Written by:** `workflows/policy_ingestion.py::ingest_policy_document` (via `api/public/v1/policy_documents.py::upload_policy_document`).
- **Read by:** `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `workflows/policy_ingestion.py`.
- **Key fields & invariants:** `organization_id`, `policy_id` FK, `policy_version_id` FK, `filename`, `content_type`, `content_hash`, `file_size_bytes` (≤ 10 MB), `page_count`, `s3_bucket`, `s3_key`, `s3_url`, `parsed_text`, `parsed_sections`, `ai_draft`, `ai_draft_model_version`, `ai_draft_prompt_version`, `scope_type`, `scope_id`, `uploaded_by`, `status` (`AVAILABLE`); unique `uq_policy_doc_content (organization_id, policy_id, content_hash)`; index `ix_policy_doc_scope`. **RLS + append-only**.

### `policy_requirements`

- **Purpose:** Normalized `PolicyRequirement` contract rows for a policy version.
- **Use case:** `ORG-BASELINE v1.0` holds `ORG-NET-01` (CRITICAL, BLOCK, DETERMINISTIC, attribute `cidr_blocks NOT_IN ["0.0.0.0/0", "::/0"]`), `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04`; `PROJECT-ADDON v1.0` holds `PROJECT-OPS-01`. Publishing extracted requirements binds `source_provenance.document_id` to the uploaded `policy_documents.id`.
- **Written by:** `workflows/policy_ingestion.py` (`load_policy_fixture`, `publish_policy_requirements` via `api/public/v1/policy_documents.py::put_policy_requirements`).
- **Read by:** `api/public/v1/policy_documents.py`, `api/public/v1/router.py`, `domains/policy_engine/effective_policy.py`, `runner`, `workflow`, `workflows/policy_ingestion.py`.
- **Key fields & invariants:** `policy_version_id` FK → `policy_versions.id` (RESTRICT), `requirement_id`, `payload` (full requirement contract), `is_active`; unique `uq_req_in_version (policy_version_id, requirement_id)`. **append-only**; child of `policy_versions` (no own `organization_id`, scoped through the parent).

### `policy_rule_bundles`

- **Purpose:** Prepared evaluator version map and validation report for a policy version.
- **Use case:** Would cache which deterministic evaluator versions implement the requirements of a version.
- **Written by:** **model-only** today.
- **Read by:** **model-only** today.
- **Key fields & invariants:** `policy_version_id` FK → `policy_versions.id` (RESTRICT), `evaluator_version_map` (JSON), `validation_report` (JSON). Child of `policy_versions` (no own `organization_id`).

### `policy_assignments`

- **Purpose:** Binds a policy (and either a pinned approved version or an effective-date strategy) to an organization / business-unit / project / environment scope.
- **Use case:** `ORG-BASELINE` pinned `v1.0` at `ORG demo-org`; `PROJECT-ADDON` pinned `v1.0` at `PROJECT stage3-project`. Updating an assignment deactivates the previous active row and inserts a new one; the CLI helper `PUT /v1/cli/policy-assignments` does this for role-holders only.
- **Written by:** `workflows/policy_ingestion.py::load_policy_fixture` (seed), `api/public/v1/cli.py::upsert_policy_assignment`.
- **Read by:** `api/public/v1/cli.py`, `api/public/v1/router.py`, `domains/policy_engine/effective_policy.py`, `runner`, `workflow`, `workflows/policy_ingestion.py`.
- **Key fields & invariants:** `organization_id`, `policy_id` FK → `policies.id` (RESTRICT), `scope_type` (`PLATFORM` | `ORG` | `BUSINESS_UNIT` | `PROJECT` | `ENVIRONMENT`), `scope_id`, `version_strategy` (`PINNED` | `EFFECTIVE_DATE`), `pinned_version_id` FK → `policy_versions.id` (RESTRICT), `effective_from`, `effective_to`, `active`; index `ix_assignment_scope (organization_id, scope_type, scope_id)`. **RLS**; updates are soft (deactivate + insert), never in-place history rewrites.

### `policy_exceptions`

- **Purpose:** Time-boxed, approved exception to a policy requirement at a scope.
- **Use case:** An approver records a temporary exception with compensating controls and an expiry; effective-policy resolution loads active exceptions into the snapshot, and evaluation emits a companion `EXCEPTION_APPROVED` row while the underlying `FAIL` is retained — an exception never turns a failure or missing/partial evidence into a PASS.
- **Written by:** `api/public/v1/router.py::create_policy_exception` (`POST /v1/exceptions`).
- **Read by:** `domains/policy_engine/effective_policy.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `exception_id`, `requirement_id`, `scope` (JSON), `reason`, `compensating_controls` (JSON), `approver`, `valid_from`, `expires_at`, `status` (`ACTIVE`); unique `uq_exception_org (organization_id, exception_id)`. **RLS**.

---

## 4 · Assessment orchestration and repository snapshot (7 tables)

An assessment starts as an `analyses` row plus one `stage_executions` row per stage (8 total). The first stage, `infrastructure_scan`, writes the snapshot manifest and coverage before the graph and evidence layers.

### `analyses`

- **Purpose:** The durable assessment job and result envelope: scope, mode, status, claim envelope, coverage, limitations, versions, workspace fingerprint and worker lease.
- **Use case:** The seeded `SOURCE_STATIC` analysis for `demo-org` / `stage3-project` / `production` / `demo-infra` resolves the `stage3_ecs_alb_rds` fixture root, receives `workspace_fingerprint = 1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8`, and moves `QUEUED → RUNNING → COMPLETED` (or `COMPLETED_WITH_WARNINGS`).
- **Written by:** `api/public/v1/router.py` and `api/internal/v1/router.py` (create/run), `demo/seed.py::seed`, `runner` (claim lease, status), `workflow` (`execute_stage` / `_run`: status, workspace_fingerprint, coverage, limitations, versions, finished_at).
- **Read by:** `api/public/v1/router.py`, `api/internal/v1/router.py`, `domains/ai_intelligence/copilot.py`, `domains/ai_intelligence/pipeline_builder.py`, `domains/infrastructure_intelligence/repository.py`, `domains/infrastructure_intelligence/service.py`, `domains/recommendation_engine/approval.py`, `runner`, `workflow`, `seed`.
- **Key fields & invariants:** `organization_id`, `project_id`, `environment_id`, `repository_id` (scope keys, application-level references), `commit_sha`, `root_module`, `analysis_mode` (`SOURCE_STATIC` | …), `status`, `idempotency_key`, `claim_envelope` (scope `snapshot_root`, `cancelled`, …), `coverage` (`evaluation_counts`, `ai_metrics`), `limitations`, `versions`, `created_by`, `started_at`, `finished_at`, `queued_at`, `workspace_fingerprint` (SHA-256), `lease_owner`, `lease_expires_at`; unique `uq_analysis_idempotency (organization_id, idempotency_key)`; indexes `ix_analyses_status`, `ix_analyses_project_id`. **RLS**.

### `stage_executions`

- **Purpose:** Durable, idempotent per-stage execution state with input fingerprint caching, attempts, retry/backoff and lease fields.
- **Use case:** `infrastructure_scan` runs once per `(analysis_id, stage_name)`; re-running with the same `input_fingerprint` returns the cached stage, while a provider failure leaves `ai_explanation` or `ai_recommendation_enrichment` in `RETRYING` with `next_retry_at` for the worker.
- **Written by:** `workflow` (`execute_stage`, `_run` error handling), `demo/seed.py::seed` (creates the 8 `PENDING` rows), `runner` (claim/release/backoff).
- **Read by:** `runner`, `workflow`, `api/public/v1/router.py`, `api/internal/v1/router.py`.
- **Key fields & invariants:** `organization_id`, `analysis_id`, `stage_name` (one of the 8 `STAGES`), `stage_ordinal`, `status` (`PENDING` | `RUNNING` | `SUCCEEDED` | `SKIPPED` | `RETRYING` | `FAILED` | `CANCELLED`), `input_fingerprint`, `attempt_count`, `max_attempts` (default 3), `error_classification` (`RETRYABLE` | `NON_RETRYABLE` | `EXHAUSTED`), `error_message`, `output_artifact_ref`, `started_at`, `ended_at`, `lease_owner`, `lease_expires_at`, `next_retry_at`, `cancelled`; unique `uq_analysis_stage (analysis_id, stage_name)`; indexes `ix_stage_executions_status`, `ix_stage_next_retry (status, next_retry_at)`. **RLS**.

### `repository_snapshots`

- **Purpose:** Content-addressed record of the exact workspace snapshot analysed (commit, manifest, snapshot root).
- **Use case:** The Stage 3 fixture snapshot is stored once per analysis with `snapshot_root = …/stage3_ecs_alb_rds`; immutable so evidence always maps to the bytes that were scanned.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot` (via `service.py::analyze_repository`).
- **Read by:** `domains/infrastructure_intelligence/repository.py`, `domains/infrastructure_intelligence/service.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `project_id`, `commit_sha`, `content_hash`, `manifest` (JSON), `snapshot_root`, `immutable = true`; index `ix_repository_snapshots_content_hash`. **RLS + immutable**.

### `terraform_files`

- **Purpose:** Per-snapshot manifest of scanned Terraform files (path, SHA-256, size, line count, redaction count).
- **Use case:** `rds.tf` (plus `alb.tf`, `ecs.tf`, `keys.tf`, `network.tf`) are recorded under the snapshot so evidence locations and anchors can be traced back to the exact file digest.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`.
- **Read by:** `domains/infrastructure_intelligence/repository.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `snapshot_id` FK → `repository_snapshots.id` (RESTRICT), `path`, `sha256`, `size_bytes`, `line_count`, `redactions`; unique `uq_snapshot_file (snapshot_id, path)`. Child of `repository_snapshots` (no own `organization_id`).

### `modules`

- **Purpose:** List of Terraform modules discovered in a repository snapshot for an analysis.
- **Use case:** The fixture root module (`stage3_ecs_alb_rds`) is recorded with its source, version constraint and resolution status (`LOCAL`/resolved).
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`.
- **Read by:** `domains/infrastructure_intelligence/repository.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `module_path`, `source`, `version`, `resolution_status`; unique `uq_analysis_module (analysis_id, module_path)`. Child of `analyses` (no own `organization_id`).

### `tool_executions`

- **Purpose:** Telemetry for external tool invocations per analysis (tool name/version, status, exit code, diagnostics, files checked, duration).
- **Use case:** Would record an isolated `terraform validate`/parser run for an analysis.
- **Written by:** **model-only** today.
- **Read by:** **model-only** today.
- **Key fields & invariants:** `analysis_id`, `tool_name`, `tool_version`, `status`, `exit_code`, `diagnostics` (JSON), `files_checked` (JSON), `duration_ms`; index `ix_tool_executions_analysis_id`. Child of `analyses` (no own `organization_id`).

### `coverage_records`

- **Purpose:** Explicit record of what each analysis capability could and could not verify, and why.
- **Use case:** A static analysis records `SOURCE_STATIC` limitations (runtime reachability, IAM effective permissions, provider state) so they propagate to `analyses.limitations` and the decision package claim envelope instead of becoming implicit PASSes.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot` (from scanner coverage output).
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `scope`, `capability`, `status`, `reason`, `attempted_at`, `limitation`; index `ix_coverage_analysis_capability (analysis_id, capability)`. Child of `analyses` (no own `organization_id`). Non-PASS coverage must remain visible: unknown/partial coverage never evaluates to PASS.

---

## 5 · Infrastructure graph and evidence (4 tables)

Written by `infrastructure_scan` (`domains/infrastructure_intelligence/service.py::analyze_repository` → `repository.py::persist_snapshot`) and read back by `repository.py::load_snapshot`, the graph API and Copilot.

### `resources`

- **Purpose:** Per-analysis resource nodes of the infrastructure graph (Terraform address, type, module, source location, classification).
- **Use case:** `aws_security_group_rule.db_ingress_bad` on `rds.tf` (source range covering line 46) and `aws_db_instance.postgres`, plus the ALB/ECS/network resources of the fixture.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`, `domains/infrastructure_intelligence/graph_store.py`.
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/infrastructure_intelligence/graph_store.py`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py` (`get_graph`), `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `organization_id`, `resource_id`, `terraform_address`, `resource_type`, `provider_source`, `provider_alias`, `module_path`, `source_file`, `source_line_range` (JSON), `account_id`, `region`, `physical_id`, `classification`; unique `uq_analysis_tf_address (analysis_id, terraform_address)`. **RLS**.

### `resource_attributes`

- **Purpose:** One row per parsed attribute of a resource, with value, status and provenance back to Terraform.
- **Use case:** `aws_security_group_rule.db_ingress_bad` attribute `cidr_blocks = ["0.0.0.0/0"]` with provenance `rds.tf:46`; the policy evaluator reads this value to FAIL `ORG-NET-01`.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`.
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py` (`sync_graph`), `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `resource_row_id` FK → `resources.id` (CASCADE), `attribute_path`, `value` (JSON), `value_status`, `expression`, `provenance`, `sensitivity`; indexes `ix_res_attr_path`, GIN `ix_res_attr_value_gin`. Child of `resources` (no own `organization_id`).

### `resource_relationships`

- **Purpose:** Directed graph edges between resources with derivation method, status, confidence, evidence refs and limitations.
- **Use case:** `aws_security_group_rule.db_ingress_bad → aws_security_group.db` and the ALB → ECS → RDS attachment/reachability edges used by scanners, Copilot and `GET /v1/graph/{analysis_id}`.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`, `domains/infrastructure_intelligence/graph_store.py`.
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/infrastructure_intelligence/graph_store.py`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py` (`get_graph`), `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `edge_id`, `source_id`, `target_id`, `relationship_type`, `direction`, `derivation_method`, `status` (`DECLARED` | …), `evidence_refs` (JSON), `confidence`, `limitations` (JSON); indexes `ix_edges_source`, `ix_edges_target`, `ix_edges_type`. Child of `analyses` (no own `organization_id`).

### `evidence`

- **Purpose:** Append-only evidence items grounding every finding, evaluation and AI claim in a source location and digest.
- **Use case:** `source_type = TERRAFORM_DECLARED`, `source_locator = rds.tf:46`, `classification = TERRAFORM_DECLARED`, `digest` of the attribute value; `ORG-NET-01`'s failure and the claim-verification refs cite this evidence id.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`.
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `organization_id`, `evidence_id`, `source_type`, `source_locator`, `subject_resource`, `captured_at`, `observed_at`, `digest` (SHA-256), `classification`, `redaction_state`, `provenance`, `content`; unique `uq_analysis_evidence (analysis_id, evidence_id)`. **RLS + append-only**.

---

## 6 · Policy snapshots, evaluations and findings (5 tables)

`policy_resolution` freezes the effective policy for the analysis into `policy_snapshots`; `policy_evaluation` computes deterministic outcomes into `policy_evaluations`; `reconcile_findings` (run right after `infrastructure_scan`) upserts long-lived `findings` and per-analysis `finding_occurrences`, while console/API transitions append `finding_status_history`.

### `policy_snapshots`

- **Purpose:** Immutable frozen effective policy for one analysis (resolved versions, requirements, scopes, exceptions).
- **Use case:** The seeded analysis gets one snapshot combining `ORG-BASELINE v1.0` (ORG scope) and `PROJECT-ADDON v1.0` (PROJECT `stage3-project`); later policy approvals never change an existing snapshot.
- **Written by:** `domains/policy_engine/effective_policy.py::resolve_effective_policy`.
- **Read by:** `domains/ai_intelligence/copilot.py`, `domains/policy_engine/effective_policy.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `analysis_id` (unique), `snapshot_id` (unique), `payload` (`PolicySnapshot` contract), `created_at`, `immutable = true`. **RLS + immutable**.

### `policy_evaluations`

- **Purpose:** Deterministic evaluation outcome rows per requirement × subject for an analysis.
- **Use case:** `ORG-NET-01` → `FAIL` on `subject_id = aws_security_group_rule.db_ingress_bad` with reason `cidr_blocks contains 0.0.0.0/0` and evidence refs pointing at `rds.tf:46`; `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04`, `PROJECT-OPS-01` produce PASS or an explicit non-PASS outcome when evidence is insufficient.
- **Written by:** `workflow::_persist_evaluations` (deletes previous rows for the analysis, inserts the current set).
- **Read by:** `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py`, `api/internal/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `policy_snapshot_id`, `requirement_id`, `subject_id`, `outcome` (`PASS` | `FAIL` | `WARNING` | `NOT_APPLICABLE` | `NOT_VERIFIABLE` | `INSUFFICIENT_EVIDENCE` | `EXCEPTION_APPROVED` | `PENDING_REVIEW`), `reason`, `evidence_refs` (JSON), `evaluator` (`{id, version}`), `evaluated_at`; index `ix_eval_snapshot_outcome (analysis_id, outcome)`. Child of `analyses` (no own `organization_id`). Deterministic only — AI never writes or alters outcomes.

### `findings`

- **Purpose:** Long-lived logical finding identity per organization (stable fingerprint across analyses).
- **Use case:** The world-open ingress on `rds.tf:46` produces rule `EI-NET-001`; re-running the assessment reuses the same `findings` row and adds a new occurrence, while console users can transition its status (`NEW → OPEN → RESOLVED`, …).
- **Written by:** `domains/infrastructure_intelligence/finding_lifecycle.py::reconcile_findings` (create if missing), `::transition_finding` (status update).
- **Read by:** `domains/infrastructure_intelligence/finding_lifecycle.py`, `domains/infrastructure_intelligence/repository.py`, `api/public/v1/router.py` (`GET /v1/findings`, `POST /v1/findings/{id}/transition`), `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `fingerprint`, `rule_family`, `title`, `status` (`NEW` | `OPEN` | `IN_PROGRESS` | `ACCEPTED_RISK` | `EXCEPTION` | `RESOLVED` | `REOPENED` | `SUPERSEDED`); unique `uq_finding_fingerprint (organization_id, fingerprint)`. **RLS**.

### `finding_occurrences`

- **Purpose:** Append-only occurrence of a finding within one analysis, with full rule/severity/resource/evidence context.
- **Use case:** The seeded analysis records an `EI-NET-001` occurrence for `aws_security_group_rule.db_ingress_bad` with `source_location = rds.tf:46`, severity, affected resources and evidence refs.
- **Written by:** `domains/infrastructure_intelligence/finding_lifecycle.py::reconcile_findings`.
- **Read by:** `domains/infrastructure_intelligence/finding_lifecycle.py`, `domains/infrastructure_intelligence/repository.py`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `finding_id` FK → `findings.id` (RESTRICT), `occurrence_id`, `fingerprint`, `rule_id`, `rule_version`, `category`, `severity`, `affected_resources` (JSON), `source_location`, `description`, `evidence_refs` (JSON), `lifecycle_status`; unique `uq_occurrence (analysis_id, fingerprint)`. **append-only**; child of `findings`/`analyses` (no own `organization_id`).

### `finding_status_history`

- **Purpose:** History of finding lifecycle transitions (who, when, from → to, why, linked recommendation/exception).
- **Use case:** `POST /v1/findings/{finding_id}/transition` from `OPEN` to `RESOLVED` appends a history row with actor, reason and optional `analysis_id`, `recommendation_id`, `exception_id`.
- **Written by:** `domains/infrastructure_intelligence/finding_lifecycle.py::transition_finding` (with an `audit_logs` entry).
- **Read by:** `api/public/v1/router.py` (finding detail/history).
- **Key fields & invariants:** `finding_id` FK → `findings.id` (RESTRICT), `analysis_id`, `actor`, `from_status`, `to_status`, `reason`, `recommendation_id`, `exception_id`, `changed_at`; index `ix_finding_status_history_finding_id`. Child of `findings` (no own `organization_id`); written only through the validated state-machine transition.

---

## 7 · Advisory AI (4 tables)

AI output is advisory only: contexts are content-addressed and immutable, every run is recorded, and every material claim is deterministically verified against scoped evidence before it can surface. Provider failures never invalidate deterministic results.

### `prompt_versions`

- **Purpose:** Registry of trusted system/task prompts and their output schema versions.
- **Use case:** `FINDING_CONTEXTUALIZATION`, `RECOMMENDATION_ENRICHMENT`, `ARCHITECTURE_ASSESSMENT`, `POLICY_REQUIREMENT_EXTRACTION` each resolve to a versioned prompt; the chosen version is recorded on `ai_task_runs.prompt_version`.
- **Written by:** `domains/ai_intelligence/prompt_registry.py::get_prompt` (seeds/updates known prompt definitions).
- **Read by:** `domains/ai_intelligence/prompt_registry.py`, `workflows/policy_ingestion.py` (advisory extraction prompt).
- **Key fields & invariants:** `task`, `version`, `instructions`, `output_schema_version`, `active`; unique `uq_task_prompt_version (task, version)`. Global reference table (no `organization_id`).

### `ai_context_snapshots`

- **Purpose:** Immutable, content-addressed snapshot of the exact context given to a model.
- **Use case:** Before calling the model for `ai_explanation`, the focused resources/findings/evidence/evaluations are packed into a context with `content_hash` and `context_id`; re-running with identical context reuses the same row (`uq_ai_context_hash`), and every `ai_task_runs.context_id` points here for reproducibility.
- **Written by:** `domains/ai_intelligence/context_builder.py::build_context`.
- **Read by:** `domains/ai_intelligence/reasoning_tasks.py`, `domains/ai_intelligence/copilot.py`, `domains/ai_intelligence/recommendation_enrichment.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `context_id` (unique), `content_hash`, `payload` (JSON), `immutable = true`, `created_at`; unique `uq_ai_context_hash (organization_id, content_hash)`. **RLS + immutable**.

### `ai_task_runs`

- **Purpose:** One row per model invocation: task, context, model/prompt/schema versions, token usage, latency, cost, status, error and structured result.
- **Use case:** The `ai_explanation` stage records a `FINDING_CONTEXTUALIZATION` run against the deterministic mock provider locally (or the configured provider) with `model_version` returned by the provider; `ai_recommendation_enrichment` records its own run.
- **Written by:** `domains/ai_intelligence/reasoning_tasks.py::run_reasoning_task`.
- **Read by:** `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py` (`list_ai_claims`), `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id`, `task`, `context_id`, `model_version`, `prompt_version`, `output_schema_version`, `tokens_in`, `tokens_out`, `latency_ms`, `cost_usd`, `status`, `error`, `result` (JSON); index `ix_ai_task_runs_analysis_id`. Child of `analyses` (no own `organization_id`).

### `ai_claims`

- **Purpose:** Append-only verification records for each material AI claim.
- **Use case:** A claim such as "public ingress on port 5432 is the failing control" is checked against evidence/evaluations and stored `SUPPORTED` with evidence refs; an unsupported claim is stored `UNSUPPORTED` (for audit) and discarded from what the console shows.
- **Written by:** `domains/ai_intelligence/claim_verification.py::verify_claims`.
- **Read by:** `api/public/v1/router.py` (`GET /v1/ai-claims/{analysis_id}`), `domains/ai_intelligence/copilot.py`, `domains/ai_intelligence/recommendation_enrichment.py`, `runner`, `workflow`.
- **Key fields & invariants:** `task_run_id`, `analysis_id`, `claim_text`, `evidence_refs` (JSON), `verification_status` (`SUPPORTED` | `PARTIALLY_SUPPORTED` | `UNSUPPORTED`), `reasons` (JSON), `checked_at`; unique `uq_claim_per_run (task_run_id, claim_text)`. **append-only**; child of `ai_task_runs`/`analyses` (no own `organization_id`).

---

## 8 · Recommendations, validation, decision package and anchors (7 tables)

Produced after evaluation: `recommendation` computes ranked candidates in memory; `validation` persists the recommendation, its options, patches and stage results; `ai_recommendation_enrichment` may attach advisory context; `decision_package` freezes the `DecisionPackage` payload and the workflow derives line anchors for the console, CLI and IDE.

### `recommendations`

- **Purpose:** The recommendation record for an analysis (target resources, finding ids, preferred option, validation status, generator and ranking versions).
- **Use case:** The seeded analysis gets one recommendation targeting `aws_security_group_rule.db_ingress_bad` with `preferred_option_id` = the deterministic app-SG restriction option `opt:<12-hex>`.
- **Written by:** `domains/recommendation_engine/validation.py::validate_preferred` → `persist_recommendation`.
- **Read by:** `domains/recommendation_engine/decision_package.py`, `domains/recommendation_engine/validation.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `analysis_id`, `recommendation_id`, `policy_snapshot_id`, `target_resources` (JSON), `finding_ids` (JSON), `preferred_option_id`, `status` (`RecommendationStatus`, e.g. `SUGGESTED`, `VALIDATED`, `APPROVAL_PENDING`; the seeded static demo persists `APPROVAL_PENDING`), `generator_version`, `ranking_version`; unique `uq_rec_analysis (analysis_id, recommendation_id)`. **RLS**. Ranking uses ordered structured criteria — no opaque numeric risk score is persisted or exposed.

### `recommendation_options`

- **Purpose:** One row per ranked remediation option with its full candidate payload.
- **Use case:** For `rds.tf:46` the preferred `sg-restrict-to-app-sg` option (`source_security_group_id = aws_security_group.ecs_tasks.id`) and grounded alternatives such as `sg-restrict-to-private-cidr`, each with preconditions, assumptions, unknowns and impact.
- **Written by:** `domains/recommendation_engine/validation.py::persist_recommendation`.
- **Read by:** `domains/recommendation_engine/validation.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `recommendation_row_id` FK → `recommendations.id` (CASCADE), `option_id`, `payload` (JSON candidate contract); unique `uq_option_in_rec (recommendation_row_id, option_id)`. Child of `recommendations` (no own `organization_id`).

### `remediation_patches`

- **Purpose:** Exact before/after edits and unified diff for each option, tied to source file and line range.
- **Use case:** Patch for `rds.tf` lines `[46, 46]`: before `cidr_blocks = ["0.0.0.0/0"]`, after `source_security_group_id = aws_security_group.ecs_tasks.id`, `generated_by = deterministic_pattern`. This is what the IDE decorations, `ei review` and `approval_decisions` fingerprints use.
- **Written by:** `domains/recommendation_engine/validation.py::persist_recommendation`.
- **Read by:** `domains/recommendation_engine/validation.py`, `api/public/v1/router.py`, `runner`, `workflow`. (`anchors.py` reads patch data from the in-memory decision package, not from this table.)
- **Key fields & invariants:** `recommendation_row_id` FK → `recommendations.id` (CASCADE), `option_id`, `source_file`, `source_range` (JSON `[start, end]`), `before` (JSON), `after` (JSON), `unified_diff`, `generated_by`; unique `uq_patch_option (recommendation_row_id, option_id)`. **append-only**; child of `recommendations`.

### `validation_results`

- **Purpose:** Append-only per-stage validation results for a recommendation (syntax, Terraform validate/plan, simulated policy re-evaluation).
- **Use case:** In `SOURCE_STATIC` the isolated Terraform runner is disabled, so validation records stages `GENERATED`, `SYNTAX_VALIDATED`, `TERRAFORM_VALIDATED` (`UNAVAILABLE`), `PLAN_GENERATED`, `PLAN_IMPACT_ASSESSED` and `POLICY_REEVALUATED` with final status `STATIC_ASSESSED`; when the isolated runner is enabled the final stage can reach `VALIDATED`, or `FAILED`/`BLOCKED` plus `destructive = true` when a plan would destroy or replace resources or policy re-evaluation does not pass.
- **Written by:** `domains/recommendation_engine/validation.py` (`validate_preferred` → `persist_recommendation` → `_record_stage`).
- **Read by:** `domains/recommendation_engine/validation.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `recommendation_row_id` FK → `recommendations.id` (CASCADE), `stage`, `status`, `destructive`, `payload` (JSON). **append-only**; child of `recommendations`.

### `validation_reports`

- **Purpose:** Structured per-analysis validation report (parser/validator diagnostics and coverage).
- **Use case:** `infrastructure_scan` persists the parse/validation report for the fixture snapshot (`rds.tf` parsed with zero errors), which `load_snapshot` reads back and `/v1/graph/{id}/sync` can resync.
- **Written by:** `domains/infrastructure_intelligence/repository.py::persist_snapshot`.
- **Read by:** `domains/infrastructure_intelligence/repository.py::load_snapshot`, `domains/ai_intelligence/copilot.py`, `api/public/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id` (unique), `report` (JSON); index `ix_validation_reports_analysis_id`. Child of `analyses` (no own `organization_id`).

### `decision_packages`

- **Purpose:** Immutable frozen `DecisionPackage` payload for an analysis — the single read model consumed by console, CLI and IDE.
- **Use case:** `GET /v1/analyses/{analysis_id}/decision-package` returns the payload containing `policy_outcomes` (including `ORG-NET-01` FAIL), `recommendation` (preferred option and ranked alternatives), `patches`, `validation`, `ai_verified_claims`, `claim_envelope`, `finding_ids` and `versions`.
- **Written by:** `domains/recommendation_engine/decision_package.py::build_decision_package`.
- **Read by:** `api/public/v1/router.py` (`get_decision_package`, `approve_option`, `execute_authorized`), `domains/recommendation_engine/approval.py`, `api/internal/v1/router.py`, `runner`, `workflow`.
- **Key fields & invariants:** `analysis_id` (unique), `payload` (JSON), `immutable = true`. **immutable**; child of `analyses` (no own `organization_id`).

### `recommendation_anchors`

- **Purpose:** Line-anchored, tenant-scoped, immutable recommendations that bind a diff to an exact file/line span, policy requirement/version/scope, option and workspace fingerprint.
- **Use case:** The seeded analysis produces the anchor at `rds.tf:46` (`ORG-NET-01`, `ORG-BASELINE v1.0`, ORG scope) with `before_text = cidr_blocks = ["0.0.0.0/0"]`, `after_text = source_security_group_id = aws_security_group.ecs_tasks.id`, `workspace_fingerprint = 1be6d804…`; `GET /v1/anchors?workspace_fingerprint=…` feeds the VS Code decorations and `ei anchors pull`.
- **Written by:** `domains/recommendation_engine/anchors.py::persist_anchors` (idempotent insert; called by `workflow::_run` after the decision package stage).
- **Read by:** `domains/recommendation_engine/anchors.py`, `api/public/v1/router.py` (`GET /v1/anchors`, `GET /v1/analyses/{id}/anchors`), `runner`, `workflow`.
- **Key fields & invariants:** `organization_id`, `analysis_id`, `workspace_fingerprint`, `file_path`, `line_start`, `line_end`, `requirement_id`, `option_id`, `preferred_option_id`, `payload` (full `RecommendationAnchor` contract: tf address, policy version/scope, before/after, unified diff, plan action, destructive flag, validation status, evidence refs, assumptions, AI assumptions/evidence gaps/reviewer questions), `immutable = true`; unique `uq_anchor_line_option (analysis_id, option_id, file_path, line_start)`; index `ix_anchors_workspace (workspace_fingerprint)`. **RLS + immutable**. A mismatched fingerprint never returns stale anchors.

---

## 9 · Human authorization and execution (2 tables)

Created only by explicit console actions (`POST /v1/analyses/{analysis_id}/approvals`, `POST /v1/approvals/{approval_id}/execute`); out of scope for the CLI and VS Code extension by design. Both tables are immutable and guarded by fingerprints; `APPLY`/`DEPLOY` additionally require `APPLY_ENABLED=true` and `TERRAFORM_RUNNER=local`, and nothing here ever runs `terraform apply` autonomously.

### `approval_decisions`

- **Purpose:** Immutable record of an explicit human approval (or rejection) of one validated option.
- **Use case:** An `APPROVER`/`ADMIN` approves the preferred `ORG-NET-01` option: the row stores actor, actor role, reason, and `plan_fingerprint`/`decision_fingerprint` (SHA-256 over `analysis_id`, `option_id`, `plan_actions` and `unified_diff`). A second decision for the same option returns 409.
- **Written by:** `domains/recommendation_engine/approval.py::approve_option` (also appends `audit_logs` `option_approved`).
- **Read by:** `domains/recommendation_engine/approval.py::execute_authorized`, `api/public/v1/router.py`.
- **Key fields & invariants:** `organization_id`, `analysis_id`, `option_id`, `decision` (`APPROVED` | `REJECTED`), `actor`, `actor_role`, `reason`, `plan_fingerprint`, `decision_fingerprint`, `immutable = true`; unique `uq_approval_analysis_option (analysis_id, option_id)`. **RLS + immutable**.

### `authorized_executions`

- **Purpose:** Immutable record of one human-authorized execution attempt (PR hand-off patch, or local apply/deploy when explicitly enabled).
- **Use case:** After approving `rds.tf:46`, `mode = PR` writes a reviewable patch hand-off artifact (`result_ref`) without cloud changes; `mode = APPLY`/`DEPLOY` is refused unless `APPLY_ENABLED=true`, and if run, status/error are finalized with `authorized_execution_started`/`authorized_execution_finished` audit entries.
- **Written by:** `domains/recommendation_engine/approval.py::execute_authorized`.
- **Read by:** `api/public/v1/router.py` (`POST /v1/approvals/{approval_id}/execute`), `domains/recommendation_engine/approval.py`.
- **Key fields & invariants:** `organization_id`, `analysis_id`, `approval_id` FK → `approval_decisions.id` (RESTRICT), `option_id`, `plan_fingerprint`, `mode` (`APPLY` | `PR` | `DEPLOY`), `status`, `actor`, `result_ref`, `error_message`, `immutable = true`; unique `uq_execution_approval (approval_id)` — at most one execution per approval. **RLS + immutable**.

---

## 10 · Audit (1 table)

### `audit_logs`

- **Purpose:** Append-only, tenant-scoped trail of governance-relevant actions.
- **Use case:** `cli.bootstrap.discovered`, `cli.auth.verified`, `cli.context.selected`, `policy.selection.auto_applied`, `policy.assignment.upserted`, `policy_document_uploaded`, `policy_version_drafted`, `policy_requirements_published`, `policy_version_approved`, `analysis_created`, `option_approved`, `authorized_execution_started`/`finished`, `finding_status_transition`, `policy_exception_created`; console reads them via `GET /v1/audit-logs`.
- **Written by:** `shared/security/audit.py::record_audit`, `api/public/v1/cli.py::_audit`, `api/public/v1/router.py`, `api/public/v1/policy_documents.py`, `api/internal/v1/router.py`, `workflows/policy_ingestion.py`, `domains/infrastructure_intelligence/finding_lifecycle.py`, `domains/recommendation_engine/approval.py`.
- **Read by:** `api/public/v1/router.py::list_audit_logs`.
- **Key fields & invariants:** `organization_id`, `actor`, `action`, `resource_type`, `resource_id`, `reason`, `details` (JSON), `occurred_at`; index `ix_audit_logs_organization_id`. **RLS + append-only** (no update or delete is possible).

---

## Cross-cutting invariants

### Row-level security (RLS) — 30 tables

The migration enables and **forces** RLS on every table with an `organization_id` column:

```sql
ALTER TABLE <table> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <table> FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON <table>
  USING      (organization_id = current_setting('app.current_org_id', true))
  WITH CHECK (organization_id = current_setting('app.current_org_id', true));
```

`app/db/session.py::bind_tenant` sets the transaction-local value (`SELECT set_config('app.current_org_id', :org, true)`) from the authenticated context; middleware and every route dependency call it before querying. `FORCE` means even the table owner is filtered.

**30 RLS tables:** `ai_context_snapshots`, `analyses`, `approval_decisions`, `audit_logs`, `authorized_executions`, `business_units`, `cli_sessions`, `cloud_connections`, `environments`, `evidence`, `findings`, `memberships`, `organization_domains`, `policies`, `policy_assignment_selections`, `policy_assignments`, `policy_documents`, `policy_exceptions`, `policy_snapshots`, `projects`, `recommendation_anchors`, `recommendations`, `repositories`, `repository_snapshots`, `resource_identities`, `resources`, `stage_executions`, `terraform_roots`, `user_identities`, `policy_versions`.

**20 tables without their own `organization_id`** are either the tenant root itself (`organizations`) / global reference tables (`prompt_versions`), or child tables scoped through a parent (`analysis_id`, `snapshot_id`, `recommendation_row_id`, `policy_version_id`, `finding_id`, `task_run_id`): `ai_claims`, `ai_task_runs`, `coverage_records`, `decision_packages`, `finding_occurrences`, `finding_status_history`, `modules`, `organizations`, `policy_evaluations`, `policy_requirements`, `policy_rule_bundles`, `prompt_versions`, `recommendation_options`, `remediation_patches`, `resource_attributes`, `resource_relationships`, `terraform_files`, `tool_executions`, `validation_reports`, `validation_results`.

Querying manually (psql/DBeaver) requires binding the tenant first:

```sql
SET app.current_org_id = 'demo-org';
SELECT id, status, workspace_fingerprint FROM analyses;
SELECT file_path, line_start, line_end, requirement_id, option_id
  FROM recommendation_anchors
 WHERE workspace_fingerprint = '1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8';
SELECT requirement_id, subject_id, outcome, reason
  FROM policy_evaluations
 WHERE analysis_id = '<analysis_id>';
```

`SET app.current_org_id = '…'` covers the session; the API uses `set_config(..., true)` which is transaction-local. Without it, RLS tables return zero rows.

### Immutability and append-only triggers

The migration (PostgreSQL only) creates two trigger functions and attaches triggers per row:

- **`IMMUTABLE_TABLES` (9)** — `trg_immutable_<table>` is `BEFORE UPDATE OR DELETE … FOR EACH ROW WHEN (OLD.immutable = true)` calling `ei_enforce_immutable()`. Any update or delete of an immutable row raises `immutable artifact in <table> cannot be modified or deleted`. **Single exception:** an `UPDATE` where `to_jsonb(OLD)->>'status' = 'DRAFT'` and `to_jsonb(NEW)->>'status' = 'APPROVED'` is allowed, which is how human policy-version approval flips `policy_versions.status`. The tables: `ai_context_snapshots`, `approval_decisions`, `authorized_executions`, `decision_packages`, `policy_assignment_selections`, `policy_snapshots`, `policy_versions`, `recommendation_anchors`, `repository_snapshots`.
- **`APPEND_ONLY_TABLES` (8)** — `trg_append_only_<table>` is `BEFORE UPDATE OR DELETE … FOR EACH ROW` (no `immutable` guard) calling `ei_enforce_append_only()`. Any update or delete always raises `append-only artifact in <table> cannot be modified or deleted`. The tables: `ai_claims`, `audit_logs`, `evidence`, `finding_occurrences`, `policy_documents`, `policy_requirements`, `remediation_patches`, `validation_results`.

Implication for re-runs: immutable artifacts are never rewritten. A new analysis gets new snapshot/context/decision/anchor rows; `policy_evaluations` is the deliberate exception that is delete-and-reinserted per analysis by `_persist_evaluations`.

### Foreign keys (24 edges)

All other cross-table references (`analysis_id`, `organization_id` on non-FK tables, `policy_snapshot_id`, `subject_id`, `requirement_id`, `finding_id` on `recommendation_anchors`, …) are application-level identifiers validated by the services, not database FKs.

| Child column | Parent | On delete |
| --- | --- | --- |
| `business_units.organization_id`, `projects.organization_id`, `repositories.organization_id` | `organizations.id` | RESTRICT |
| `organization_domains.organization_id` | `organizations.id` | RESTRICT |
| `projects.business_unit_id` | `business_units.id` | SET NULL |
| `environments.project_id` | `projects.id` | RESTRICT |
| `repositories.project_id` | `projects.id` | RESTRICT |
| `terraform_roots.repository_id` | `repositories.id` | RESTRICT |
| `terraform_roots.environment_id` | `environments.id` | SET NULL |
| `policy_versions.policy_id` | `policies.id` | RESTRICT |
| `policy_documents.policy_id` | `policies.id` | RESTRICT |
| `policy_documents.policy_version_id` | `policy_versions.id` | RESTRICT |
| `policy_requirements.policy_version_id` | `policy_versions.id` | RESTRICT |
| `policy_rule_bundles.policy_version_id` | `policy_versions.id` | RESTRICT |
| `policy_assignments.policy_id` | `policies.id` | RESTRICT |
| `policy_assignments.pinned_version_id` | `policy_versions.id` | RESTRICT |
| `terraform_files.snapshot_id` | `repository_snapshots.id` | RESTRICT |
| `resource_attributes.resource_row_id` | `resources.id` | CASCADE |
| `finding_occurrences.finding_id` | `findings.id` | RESTRICT |
| `finding_status_history.finding_id` | `findings.id` | RESTRICT |
| `recommendation_options.recommendation_row_id` | `recommendations.id` | CASCADE |
| `remediation_patches.recommendation_row_id` | `recommendations.id` | CASCADE |
| `validation_results.recommendation_row_id` | `recommendations.id` | CASCADE |
| `authorized_executions.approval_id` | `approval_decisions.id` | RESTRICT |

### Unique keys and extra indexes

- **Idempotency / identity keys:** `organizations.key`; `uq_org_domain (domain)`; `uq_identity_provider_subject (provider, subject)`; `uq_membership_scope_role (organization_id, actor, scope_type, scope_id, role)`; `uq_bu_org_key (organization_id, key)`; `uq_project_org_key (organization_id, key)`; `uq_env_project_key (project_id, key)`; `uq_repo_scope (organization_id, project_id, key)`; `uq_tf_root (repository_id, root_path, workspace)`; `uq_policy_org_key (organization_id, key)`; `uq_policy_version (policy_id, version)`; `uq_policy_doc_content (organization_id, policy_id, content_hash)`; `uq_req_in_version (policy_version_id, requirement_id)`; `uq_exception_org (organization_id, exception_id)`; `uq_analysis_idempotency (organization_id, idempotency_key)`; `uq_analysis_stage (analysis_id, stage_name)`; `uq_snapshot_file (snapshot_id, path)`; `uq_analysis_module (analysis_id, module_path)`; `uq_analysis_tf_address (analysis_id, terraform_address)`; `uq_analysis_evidence (analysis_id, evidence_id)`; `uq_finding_fingerprint (organization_id, fingerprint)`; `uq_occurrence (analysis_id, fingerprint)`; `uq_task_prompt_version (task, version)`; `uq_ai_context_hash (organization_id, content_hash)` (plus unique `context_id`); `uq_claim_per_run (task_run_id, claim_text)`; `uq_rec_analysis (analysis_id, recommendation_id)`; `uq_option_in_rec` and `uq_patch_option` `(recommendation_row_id, option_id)`; `uq_anchor_line_option (analysis_id, option_id, file_path, line_start)`; `uq_approval_analysis_option (analysis_id, option_id)`; `uq_execution_approval (approval_id)`; single-column unique `decision_packages.analysis_id`, `policy_snapshots.analysis_id`, `policy_snapshots.snapshot_id`, `validation_reports.analysis_id`, `cli_sessions.token_hash`, `ai_context_snapshots.context_id`.
- **Extra indexes created explicitly by the migration:** `ix_anchors_workspace (workspace_fingerprint)`, `ix_stage_next_retry (status, next_retry_at)`, `ix_org_domains_domain_verified (domain, is_verified)`, `ix_cli_sessions_org_actor (organization_id, actor)`, `ix_memberships_scope (organization_id, scope_type, scope_id)`.

### Safety invariants reflected in the schema

- **Unknown/partial coverage never PASS.** `coverage_records` and `analyses.limitations` record gaps; evaluation outcomes include explicit non-PASS states (`INSUFFICIENT_EVIDENCE`, `NOT_VERIFIABLE`, `PENDING_REVIEW`, `NOT_APPLICABLE`), and `SOURCE_STATIC` analyses always carry coverage warnings.
- **AI is advisory and claim-verified.** AI writes only `ai_context_snapshots`, `ai_task_runs` and `ai_claims`; it cannot write `policy_evaluations`, `recommendations`, `remediation_patches`, `decision_packages`, `approval_decisions` or `authorized_executions`. Unsupported claims are stored but filtered from surfaced output.
- **No opaque numeric risk weights.** `recommendations` and `recommendation_anchors` carry no numeric risk score; ranking is reproducible from versioned deterministic criteria (`ranking_version`, `generator_version`).
- **No autonomous apply.** `authorized_executions` requires an existing `approval_decisions` row (`approval_id` FK, unique), fingerprint match, and `APPLY_ENABLED=true` for `APPLY`/`DEPLOY`; nothing in the worker or assessment pipeline can write either table.

---

## Worked end-to-end example: `ORG-NET-01` on `rds.tf:46`

The demo seed (`python -m app.demo.seed`, run by the Compose `seed` service) and the enterprise CLI bootstrap exercise the schema end to end. The anchor in question is line 46 of `fixtures/stage3_ecs_alb_rds/rds.tf`, inside `resource "aws_security_group_rule" "db_ingress_bad"`:

```hcl
cidr_blocks       = ["0.0.0.0/0"]
```

…with requirement `ORG-NET-01` ("Production RDS security groups deny public ingress", CRITICAL, BLOCK, DETERMINISTIC) from `ORG-BASELINE v1.0`.

### Step 0 — Seed creates the baseline rows

`demo/seed.py::seed` runs under tenant context `demo-org` with RLS bound and writes:

| Table | Rows for the demo |
| --- | --- |
| `organizations` | `id = key = demo-org`, name `Demo Organization` |
| `organization_domains` | `godigitaltc.com` → `demo-org`, `is_verified = true`, `verification_method = ADMIN_SEED` |
| `business_units` | `demo-platform` ("Platform Engineering") |
| `projects` | `stage3-project` ("Stage 3 ECS/ALB/RDS"), `business_unit_id = demo-platform` |
| `environments` | `production`, `account_ids = ["111122223333"]`, `regions = ["us-east-1"]` |
| `repositories` | `demo-infra`, provider `local` |
| `terraform_roots` | `stage3_ecs_alb_rds` / workspace `default` → `production`, `mapped = true` |
| `policies` | `ORG-BASELINE` ("Org Baseline"), `PROJECT-ADDON` ("Project Addon") |
| `policy_versions` | `ORG-BASELINE v1.0` and `PROJECT-ADDON v1.0`, status `APPROVED`, `approved_by = fixture-reviewer`, `immutable = true` |
| `policy_requirements` | `ORG-BASELINE v1.0`: `ORG-NET-01`, `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04` (all DETERMINISTIC); `PROJECT-ADDON v1.0`: `PROJECT-OPS-01` (DETERMINISTIC, WARN) |
| `policy_assignments` | `ORG-BASELINE` pinned `v1.0` at `ORG demo-org`; `PROJECT-ADDON` pinned `v1.0` at `PROJECT stage3-project` |
| `analyses` | one `SOURCE_STATIC` analysis for `demo-org` / `stage3-project` / `production` / `demo-infra` with `claim_envelope.scope.snapshot_root = <fixtures>/stage3_ecs_alb_rds`, `created_by = demo-seed` |
| `stage_executions` | 8 `PENDING` rows, one per stage (`infrastructure_scan` … `decision_package`) |

Then `run_security_assessment(db, analysis.id)` runs the 8 stages (next sections) and commits.

### Step 1 — Enterprise CLI bootstrap and context selection

| Call | Reads | Writes |
| --- | --- | --- |
| `POST /v1/cli/bootstrap/discover` (`ei init --email harshal.solanki@godigitaltc.com`) | `organization_domains` + `organizations` (verified match on `godigitaltc.com`), `policies` / `policy_assignments` / `policy_versions` (active ORG assignment → `ORG-BASELINE v1.0` as the default org policy) | `audit_logs` (`cli.bootstrap.discovered`) |
| `POST /v1/cli/auth/demo` (local profile; refused when `RUNTIME_PROFILE=production`; JWT/OIDC otherwise) | `organization_domains`, `organizations` | `cli_sessions` (hashed `ei_sess_…` token, actor `harshal.solanki@godigitaltc.com`, role, scoped roles, expiry) + `audit_logs` (`cli.auth.verified`) |
| `POST /v1/cli/context/select` (org `demo-org`, BU `demo-platform`, project `stage3-project`, environment `production`, repository `demo-infra`, root `stage3_ecs_alb_rds`, `workspace_fingerprint = 1be6d804…`) | scope tables, `organizations`, `policies` / `policy_versions` / `policy_assignments` | `policy_assignment_selections` (`AUTO_ORG_DOMAIN` for ORG; `USER_SELECTED` for BU/project policies), updates the `cli_sessions` row (`business_unit_id`, `project_id`, `environment_id`, `repository_id`, `terraform_root_id`, `workspace_fingerprint`, `selected_policy_refs`, `scope_type`/`scope_id`), `audit_logs` (`cli.context.selected`, `policy.selection.auto_applied`) |
| `PUT /v1/cli/policy-assignments` (role-gated `policy.assignment.*.manage`) | scope tables, `policies`, `policy_versions` (must be `APPROVED`), existing `policy_assignments` | deactivates prior active assignment rows, inserts a new `PINNED`/`EFFECTIVE_DATE` `policy_assignments` row, appends `policy_assignment_selections` (`ADMIN_ASSIGNED`), `audit_logs` (`policy.assignment.upserted`) |

A verified domain only discovers the organization and pre-selects the already-approved ORG policy (`AUTO_ORG_DOMAIN`); it never changes policy, grants privileged roles, or executes anything.

### Step 2 — The 8 pipeline stages

Each stage is wrapped in `workflow::execute_stage`, which records state on the matching `stage_executions` row (`input_fingerprint`, `attempt_count`, `status`, timestamps, retry info). On the seeded workspace the stages produce:

| # | Stage | Reads | Writes / outcome for the demo |
| --- | --- | --- | --- |
| 1 | `infrastructure_scan` (`analyze_repository` → `persist_snapshot`) | `analyses` (`claim_envelope.scope.snapshot_root`, mode) and the workspace files | `repository_snapshots`, `terraform_files` (`rds.tf` etc.), `modules`, `resources`, `resource_attributes` (`cidr_blocks = ["0.0.0.0/0"]` at `rds.tf:46`), `resource_relationships`, `evidence` (source `rds.tf:46`), `coverage_records` (static-mode limitations), `validation_reports`; then `reconcile_findings` writes `findings` + `finding_occurrences` (e.g. `EI-NET-001` world-open ingress on `aws_security_group_rule.db_ingress_bad`); `analyses.workspace_fingerprint = 1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8` |
| 2 | `policy_resolution` (`resolve_effective_policy`) | `business_units`, `projects`, `environments`, `policies`, `policy_versions` (APPROVED only), `policy_requirements`, `policy_assignments` (active at ORG/BU/project/environment), `policy_exceptions` | one immutable `policy_snapshots` row for the analysis: `ORG-BASELINE v1.0` (ORG scope) + `PROJECT-ADDON v1.0` (PROJECT `stage3-project`) |
| 3 | `policy_evaluation` (`evaluate_policy` → `_persist_evaluations`) | `policy_snapshots` payload + infrastructure snapshot (`resources`, `resource_attributes`, `resource_relationships`, `evidence`) | replaces the analysis's `policy_evaluations`: **`ORG-NET-01` FAIL** on `subject_id = aws_security_group_rule.db_ingress_bad` (reason: `cidr_blocks` contains `0.0.0.0/0`, evidence ref to `rds.tf:46`); `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04`, `PROJECT-OPS-01` evaluated deterministically to PASS or an explicit non-PASS outcome when evidence is insufficient |
| 4 | `ai_explanation` (`run_reasoning_task` + `verify_claims`, advisory) | `prompt_versions` (`FINDING_CONTEXTUALIZATION`), snapshot/evaluations from prior stages | immutable `ai_context_snapshots` (content-addressed focused context), `ai_task_runs` (task, `model_version`, `prompt_version`, tokens, latency, cost, result), `ai_claims` (`SUPPORTED`/`PARTIALLY_SUPPORTED`/`UNSUPPORTED` per claim); a provider failure degrades to a retryable stage warning without invalidating deterministic results |
| 5 | `recommendation` (`_recommend`) | in-memory infrastructure snapshot, policy snapshot, evaluations | no DB writes (candidates → `filter_candidates` simulated policy check → `analyze_tradeoffs` → `rank_candidates`) |
| 6 | `validation` (`validate_preferred` → `persist_recommendation`) | snapshot, policy snapshot, evaluations, fixture `rds.tf` | `recommendations` (one row, `status = APPROVAL_PENDING` in the static demo, preferred option = `opt:<12-hex>` for `sg-restrict-to-app-sg`), `recommendation_options` (preferred + grounded alternatives), `remediation_patches` (`rds.tf` lines `[46, 46]`: before `cidr_blocks = ["0.0.0.0/0"]`, after `source_security_group_id = aws_security_group.ecs_tasks.id`, unified diff), `validation_results` (stage rows `GENERATED` … `POLICY_REEVALUATED` with final `STATIC_ASSESSED` and `destructive = false`) |
| 7 | `ai_recommendation_enrichment` (`enrich_recommendations`, advisory) | `prompt_versions` (`RECOMMENDATION_ENRICHMENT`), snapshot, evaluations, options, validation | advisory-only additions to `ai_context_snapshots` / `ai_task_runs` / `ai_claims`; never changes preferred option, plan actions, policy outcomes, patches or validation status. A `ProviderError` leaves the stage `RETRYING`/`FAILED` and adds a warning to `analyses.limitations` |
| 8 | `decision_package` (`build_decision_package`) then `build_anchors` / `persist_anchors` | `recommendations` row plus in-memory outputs | immutable `decision_packages` row (payload with `policy_outcomes`, `recommendation`, `patches`, `validation`, `ai_verified_claims`, `claim_envelope`, `finding_ids`, `versions`), then `recommendation_anchors` (idempotent insert), then `analyses` status (`COMPLETED`, or `COMPLETED_WITH_WARNINGS` if AI degraded or coverage gaps exist), `coverage`, `limitations`, `versions`, `finished_at` |

After the stage loop, every `stage_executions` row for the analysis is `SUCCEEDED` (or `SKIPPED`/`RETRYING` where an optional AI stage degraded).

### Step 3 — What the reviewer sees (console, CLI, IDE)

- `GET /v1/analyses/{analysis_id}/decision-package` reads `decision_packages` and `analyses`.
- `GET /v1/analyses/{analysis_id}` reads the analysis envelope (`status`, `coverage`, `limitations`, `versions`, `workspace_fingerprint`).
- `GET /v1/anchors?workspace_fingerprint=1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8&preferred_only=true` reads `recommendation_anchors` (the per-analysis variant `GET /v1/analyses/{analysis_id}/anchors` also reads `analyses`) and returns the anchor:

| Field | Value |
| --- | --- |
| `organization_id` | `demo-org` |
| `analysis_id` | `<analysis_id>` (the seeded analysis) |
| `workspace_fingerprint` | `1be6d804aeb189ef5c25118d81d4e90686c220fb9b44134140f346d1759439a8` |
| `file_path` / `line_start` / `line_end` | `rds.tf` / `46` / `46` |
| `requirement_id` / `policy_version_id` / `policy_scope` | `ORG-NET-01` / `ORG-BASELINE v1.0` / `ORG` |
| `option_id` (and `preferred_option_id`) | `opt:<12-hex>` — deterministic hash of pattern `sg-restrict-to-app-sg`, subject `aws_security_group_rule.db_ingress_bad`, replacements `{cidr_blocks: null, source_security_group_id: "aws_security_group.ecs_tasks.id"}` |
| `before_text` / `after_text` | `cidr_blocks       = ["0.0.0.0/0"]` / `source_security_group_id = aws_security_group.ecs_tasks.id` |
| plan action / validation status | `update` (in-place, not destructive) / package validation `STATIC_ASSESSED` in the local static demo (`VALIDATED` when isolated Terraform ran) |
| `evidence_refs` / `finding` | evidence at `rds.tf:46`; `EI-NET-001` finding occurrence for `aws_security_group_rule.db_ingress_bad` |

The Angular console renders it in the Anchors & IDE tab, `ei review` renders the same red/green diff in the terminal, and the VS Code extension decorates line 46 with the red current line and green suggestion. Accept/Reject decisions in either client are buffer/working-tree edits only — they write no database rows.

### Step 4 — Human approval and execution (console only)

1. `POST /v1/analyses/{analysis_id}/approvals` with the option id and optional `plan_fingerprint` (an `APPROVER`/`ADMIN`/`SECURITY_APPROVER`/`ORG_ADMIN` role): `approval.py::approve_option` verifies the decision package, recomputes `decision_fingerprint` from `{analysis_id, option_id, plan_actions, unified_diff}`, inserts one immutable `approval_decisions` row, and appends `audit_logs` (`option_approved`). A second decision returns 409 (`uq_approval_analysis_option`).
2. `POST /v1/approvals/{approval_id}/execute` with `mode = "PR"`: `approval.py::execute_authorized` re-verifies the fingerprint, inserts one immutable `authorized_executions` row (`result_ref` = reviewable patch artifact, no cloud changes), and audits `authorized_execution_started` / `authorized_execution_finished`. `mode = "APPLY"`/`"DEPLOY"` is refused with 409 unless `APPLY_ENABLED=true`; when enabled and `TERRAFORM_RUNNER=local`, it runs the local Terraform runner with environment-provided short-lived credentials and records status/error on the same row. One execution per approval (`uq_execution_approval`).

### Step 5 — Policy document upload branch (console only)

Uploading a `v2.0` PDF/DOCX for `ORG-BASELINE` via `POST /v1/policy-documents`:

1. `ingest_policy_document` validates the file (PDF/DOCX only, ≤ 10 MB, magic bytes, rejects encrypted/scanned/empty), rejects duplicate content (`uq_policy_doc_content`) or duplicate version labels (`uq_policy_version`), inserts a `DRAFT` `policy_versions` row, stores the original in private versioned storage, inserts `policy_documents` (`s3_url`, `parsed_text`, `parsed_sections`, advisory `ai_draft`), and audits `policy_document_uploaded` + `policy_version_drafted`.
2. `PUT /v1/policies/{version_id}/requirements` publishes human-reviewed normalized requirements into `policy_requirements` (binding `source_provenance.document_id = policy_documents.id`), audits `policy_requirements_published`; a second publish returns 409 (`REQUIREMENTS_ALREADY_PUBLISHED`).
3. `POST /v1/policies/{version_id}/approve` requires `SECURITY_APPROVER` rank or above and at least one active requirement; it is the single allowed immutable update (`DRAFT → APPROVED`), sets `approved_by`, `approved_at`, `effective_from`, and audits `policy_version_approved`; approving twice returns 409.
4. Nothing in `v1.0` rows changes: existing `policy_snapshots` keep the v1.0 effective policy, while new analyses resolve whichever version a `policy_assignments` row now points to (via `PUT /v1/cli/policy-assignments` or console assignment) or `EFFECTIVE_DATE` picking the newest approved version.

---

## Related code and documents

- Schema: [`backend/alembic/versions/0001_initial_schema.py`](../backend/alembic/versions/0001_initial_schema.py) (single migration; recreate the database volume on schema change) and [`backend/app/db/models/`](../backend/app/db/models/).
- Pipeline: [`backend/app/workflows/security_assessment.py`](../backend/app/workflows/security_assessment.py), [`backend/app/api/public/v1/router.py`](../backend/app/api/public/v1/router.py), [`backend/app/api/public/v1/cli.py`](../backend/app/api/public/v1/cli.py), [`backend/app/api/public/v1/policy_documents.py`](../backend/app/api/public/v1/policy_documents.py).
- Decisions: [ADR-54](adr/ADR-54.md)–[ADR-59](adr/ADR-59.md) in [docs/adr/INDEX.md](adr/INDEX.md) (public API/console/IDE anchors, human-authorized apply, Compose demo, optional adapters, enterprise CLI/RBAC, private-S3 policy documents).
- Guides: [CLI guide](cli-guide.md), [Angular console guide](ui-guide.md), [VS Code extension guide](extension-guide.md), [local runbook](run-local.md), [deployment](deployment.md), [production runbook](run-production.md), [threat model](threat_model.md).
