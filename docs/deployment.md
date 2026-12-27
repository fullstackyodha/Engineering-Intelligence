# Engineering Intelligence — Deployment Guide

This is the component-by-component deployment manual for **Postgres, Backend, UI, VS Code Extension, CLI**, and the **GitHub Actions** pipelines that build and deploy them when the latest code is pushed.

Companion runbooks: [docs/run-local.md](run-local.md) (local demo), [docs/run-production.md](run-production.md) (hardened production posture), [cli/README.md](../cli/README.md), [ide/vscode/README.md](../ide/vscode/README.md).

> **No-autonomous-apply rule (ADR-55):** every deployment in this guide ships *this platform only*. Automated workflows never run `terraform apply`, never merge PRs, and never perform autonomous customer deployment. `APPLY_ENABLED=false` and `TERRAFORM_RUNNER=none` are the defaults everywhere; generated CI pipelines contain `terraform plan` only (`autonomous_apply: false`).

---

## 1. Environments and deployable artifacts

| Tier | Target | Runtime | Auth profile | CLI demo login |
| --- | --- | --- | --- | --- |
| **Local dev/demo** | Developer laptop | `docker compose --profile demo` / `--profile dev` | `RUNTIME_PROFILE=local`, `AUTH_MODE=trusted_headers` | Enabled |
| **AWS Demo** | EC2 + RDS + ALB/ACM, IP/VPN restricted | `docker compose --profile demo` on EC2 | `RUNTIME_PROFILE=local`, `AUTH_MODE=jwt` | Enabled (for one-command `ei init`) |
| **AWS Production** | EKS (`infra/k8s/`) or hardened EC2 Compose + RDS | `--profile prod` or Kubernetes manifests | `RUNTIME_PROFILE=production`, `AUTH_MODE=jwt`, `ENTERPRISE_RBAC_ENABLED=true`, `INTERACTIVE_CONTEXT_REQUIRED=true` | **Disabled** at `backend/app/api/public/v1/cli.py:208` |

Five artifacts are produced from one commit:

| # | Component | Source | Built artifact | Deployed to |
| --- | --- | --- | --- | --- |
| 1 | **Postgres** | `postgres:16-alpine` or AWS RDS | Database + single fresh Alembic migration (`0001_initial_schema.py`) | Local volume / RDS |
| 1b | **Policy documents** | `infra/aws/policy-docs-bucket.yaml` | Private, versioned, AES-256 S3 bucket + least-privilege IAM role (`ei-policy-docs-role`) | S3 (`orgs/<org>/policies/...`) or local volume in Compose |
| 2 | **Backend** | `backend/Dockerfile` | Container image `ei-api:<tag>` (API + worker + migrate + seed commands) | EC2 Compose / EKS |
| 3 | **UI** | `ui/` (`ui/Dockerfile` optional) | Static bundle `ui/dist/console/browser` | Mounted read-only into `api` at `/ui/dist`, or S3/CloudFront/nginx |
| 4 | **Extension** | `ide/vscode/` | `engineering-intelligence-1.3.0.vsix` | Developers (VS Code) |
| 5 | **CLI** | `cli/pyproject.toml`, `cli/src/ei/` | `engineering_intelligence_cli-<ver>-py3-none-any.whl` + sdist | Developers (pip / internal PyPI) |

---

## 2. Before you deploy (checklist)

### 2.1 Security invariants — non-negotiable
- `APPLY_ENABLED=false`, `TERRAFORM_RUNNER=none`; generated pipelines stay plan-only.
- Never expose `AUTH_MODE=trusted_headers` beyond loopback. It trusts `X-Actor`/`X-Role` headers.
- `RUNTIME_PROFILE=production` requires `AUTH_MODE=jwt`, `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=false`, `ENTERPRISE_RBAC_ENABLED=true`, and `INTERACTIVE_CONTEXT_REQUIRED=true` (`scripts/preflight.sh` enforces the last two together).
- Verified email domain (`organization_domains`) is **only a discovery hint**; roles come from verified `user_identities` + scoped `memberships` (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`). Domain match never grants a privileged role.
- Tenant RLS (`app.current_org_id`) and immutability/append-only triggers on `decision_packages`, `recommendation_anchors`, `approval_decisions`, `authorized_executions`, `policy_documents`. The **single** fresh-database migration `0001_initial_schema.py` must succeed before rollout (start from an empty DB).
- PDF/DOCX policy originals live in a private, versioned S3 bucket (`DOCUMENT_STORAGE_BACKEND=s3`, `POLICY_DOCS_BUCKET`, TLS-only bucket policy, no public access), accessed via EC2 instance profile or EKS IRSA; Postgres stores `s3_url`, SHA-256 hash and parsed text/sections, and org-wide preview/download uses short-lived presigned GET URLs.
- No secrets in container images, git, `.vscode/settings.json`, CI logs, or `/v1/audit-logs`. CLI tokens live in OS keyring or `0600` credentials file; IDE token lives in VS Code **User** settings only.
- Unknown/partial/stale coverage never becomes PASS; AI is advisory and claim-verified.

### 2.2 AWS prerequisites (Demo tier)

#### 2.2.1 Complete AWS Demo topology (as deployed by `deploy.yml`)

The diagram below matches the current deployment path: GitHub Actions builds/publishes artifacts and SSHes into an EC2 host running Docker Compose (`--profile demo`), with RDS PostgreSQL in private subnets and an ALB/ACM/Route53 HTTPS entry point.

```mermaid
flowchart TB
  Dev["Developers / Approvers<br/>ei CLI · VS Code .vsix · Browser /ui"]
  GHA["GitHub Actions<br/>CI + Deploy workflow"]
  GHCR["GHCR / ECR<br/>ei-api image · ui-dist · .vsix · CLI wheel"]
  R53["Route53<br/>ei-demo.example.com"]
  ACM["ACM certificate<br/>ei-demo.example.com"]
  SM["Secrets Manager / SSM Parameter Store<br/>DATABASE_URL · JWT_SECRET · API_KEYS"]
  CW["CloudWatch<br/>Logs · /metrics · Alarms · SIEM audit"]

  subgraph VPC["VPC 10.20.0.0/16"]
    IGW["Internet Gateway"]
    PubRT["Public route table<br/>10.20.0.0/16 local · 0.0.0.0/0 -> IGW"]
    PrivRT["Private route table<br/>10.20.0.0/16 local · 0.0.0.0/0 -> NAT"]

    subgraph Pub["Public subnets (2 AZs)"]
      ALB["Application Load Balancer<br/>sg-alb · :443 ACM · :80 redirect<br/>target group :8000 · /health"]
      NAT["NAT Gateway + EIP (AZ-a)"]
      EC2["EC2 t3.medium + EIP<br/>sg-app · Docker Compose --profile demo<br/>api :8000 · worker · migrate · seed<br/>IAM profile: Secrets Manager read + policy docs S3"]
    end

    subgraph Priv["Private subnets (2 AZs)"]
      RDS["RDS PostgreSQL 16 (Multi-AZ)<br/>sg-db · :5432 TLS · encrypted · PITR"]
    end
  end

  PDOC["Private S3 bucket (versioned, AES-256)<br/>ei-policy-docs-demo-&lt;account&gt;<br/>orgs/&lt;org&gt;/policies/... + short-lived presigned GET"]

  Dev -->|"HTTPS :443"| R53
  R53 --> ALB
  ACM -.->|"TLS certificate"| ALB
  ALB -->|"HTTP :8000 (sg-alb -> sg-app)"| EC2
  GHA -->|"SSH :22 (CI CIDR / bastion)"| EC2
  GHA -->|"push image + artifacts"| GHCR
  GHCR -->|"HTTPS :443 pull"| EC2
  EC2 -->|"Postgres :5432 sslmode=require (sg-app -> sg-db)"| RDS
  EC2 -->|"S3 :443 PutObject/GetObject via IAM profile"| PDOC
  Dev -.->|"presigned GET :443"| PDOC
  EC2 -->|"HTTPS :443 via IAM role"| SM
  EC2 -->|"logs + /metrics"| CW
  EC2 -->|"outbound 0.0.0.0/0"| NAT
  NAT --> IGW
  PubRT --- Pub
  PrivRT --- Priv
```

**Plain-text box diagram (renders in any Markdown viewer or terminal):**

```text
  +--------------------------------------+        +------------------------------------------+
  | Developers / Approvers               |        | GitHub Actions (CI + Deploy)             |
  | ei CLI | VS Code .vsix | Browser /ui |        | build/push artifacts | SSH rollout       |
  +--------------------------------------+        +------------------------------------------+
                     | HTTPS :443                                      | push
                     v                                                 v
  +--------------------------------------+        +------------------------------------------+
  | Route53  ei-demo.example.com         |        | GHCR / ECR                               |
  | DNS alias -> ALB                     |        | ei-api image | ui-dist | .vsix | wheel   |
  +--------------------------------------+        +------------------------------------------+
                     | HTTPS                                           |
                     v                                                 |
  +--------------------------------------+                             |
  | ACM certificate                      |                             | pull :443 / SSH :22
  | TLS :443 for ei-demo.example.com     |                             |
  +--------------------------------------+                             |
                     | :443 from stakeholder CIDR/VPN                  |
+  VPC 10.20.0.0/16  |-------------------------------------------------------------------------+
|                    |      PUBLIC SUBNETS (2 AZs)  [Public RT: 0.0.0.0/0 -> IGW]              |
|                    v                                                                         |
|   +------------------------------------+          +--------------------------------------+   |
|   | ALB (sg-alb)                       |          | EC2 t3.medium + EIP (sg-app)         |   |
|   | :443 ACM | :80 -> :443             |HTTP :8000| Docker Compose --profile demo        |   |
|   | target group :8000 | /health       |--------->| api :8000 | worker | migrate | seed  |   |
|   +------------------------------------+          +--------------------------------------+   |
|                                         sg-alb -> sg-app                                     |
|                                                                      |                       |
|                                      |-------------------------------|                       |
|                                      |    outbound :443 / 0.0.0.0/0  |                       |
|                                      v                               |                       |
|   +------------------------------------+                             |                       |
|   | NAT Gateway + EIP (AZ-a)           |                             |                       |
|   | private subnets egress             |                             | :5432 sslmode=require |
|   +------------------------------------+                             | sg-app -> sg-db       |
|                                                                      |                       |
|   PRIVATE SUBNETS (2 AZs)   [Private RT: 0.0.0.0/0 -> NAT]           |                       |
|                                                                      |                       |
|                                                                      v                       |
|                   +------------------------------------------------+                         |
|                   | RDS PostgreSQL 16 (sg-db)                      |                         |
|                   | :5432 TLS | Multi-AZ | PITR | encrypted        |                         |
|                   | Inbound 5432 from sg-app only                  |                         |
|                   +------------------------------------------------+                         |
|                                                                                              |
+----------------------------------------------------------------------------------------------+

  +--------------------------+    +--------------------------+    +--------------------------+
  | Secrets Manager          |    | CloudWatch / SIEM        |    | S3 / EFS (optional)      |
  | IAM role :443            |    | logs | /metrics | audit  |    | artifacts :443           |
  +--------------------------+    +--------------------------+    +--------------------------+

  +------------------------------------------------------------------------------------------+
  | Private S3: ei-policy-docs-demo-<account> (versioned · AES-256 · public access blocked)  |
  | EC2 IAM profile :443 PutObject/GetObject/DeleteObject on orgs/*                         |
  | Browser presigned GET :443 (TTL 900s) for org-wide PDF/DOCX preview/download            |
  +------------------------------------------------------------------------------------------+
```


> **SSH placement assumption:** `.github/workflows/deploy.yml` connects directly to `DEPLOY_HOST` over SSH, so EC2 is placed in a **public subnet with an EIP** and inbound `:22` is restricted to a fixed CI/bastion CIDR (GitHub-hosted runner IPs are not static). Alternative: place EC2 in a private subnet with **no inbound SSH** and have the workflow use SSM Session Manager (`aws ssm send-command`) — this requires changing `deploy.yml`.
>
> **Compose note:** `infra/docker-compose.yml` defines the local `postgres` service without a profile, so on AWS with RDS it may also start an unused local container; `DATABASE_URL` in `infra/.env` is what both `migrate` and `api`/`worker` use, so set it to the RDS endpoint.

#### 2.2.2 Subnets, route tables and security groups (copy into AWS console)

| Subnet | CIDR (example) | AZ | Route table | Resources |
| --- | --- | --- | --- | --- |
| `ei-public-a` | `10.20.1.0/24` | `us-east-1a` | `rtb-public` (`0.0.0.0/0` → IGW) | ALB, NAT Gateway + EIP, EC2 + EIP |
| `ei-public-b` | `10.20.2.0/24` | `us-east-1b` | `rtb-public` | ALB (second AZ) |
| `ei-private-a` | `10.20.11.0/24` | `us-east-1a` | `rtb-private` (`0.0.0.0/0` → NAT) | RDS primary (AZ-a) |
| `ei-private-b` | `10.20.12.0/24` | `us-east-1b` | `rtb-private` | RDS standby (AZ-b) |

| Security group | Inbound rules | Outbound rules |
| --- | --- | --- |
| `sg-alb` (ALB) | `443` TCP from stakeholder CIDRs / VPN (`0.0.0.0/0` for public prod); `80` TCP from same CIDRs (redirect only) | `8000` TCP → `sg-app` |
| `sg-app` (EC2) | `8000` TCP from `sg-alb` only; `22` TCP from CI/bastion CIDR only (or none with SSM) | `5432` TCP → `sg-db`; `443` TCP → Secrets Manager / GHCR / ECR / **private policy-docs S3** (or VPC endpoints); `0.0.0.0/0` via NAT for package installs |
| `sg-db` (RDS) | `5432` TCP from `sg-app` only | None |

#### 2.2.3 Step-by-step AWS Demo build order

1. **VPC**: create `10.20.0.0/16`, DNS hostnames + DNS resolution enabled.
2. **Subnets**: create the 4 subnets in §2.2.2 across 2 AZs.
3. **Internet + routing**: create IGW, attach to VPC; create `rtb-public` with `0.0.0.0/0 → IGW` and associate both public subnets; allocate EIP and create NAT Gateway in `ei-public-a`; create `rtb-private` with `0.0.0.0/0 → NAT` and associate both private subnets (or use VPC endpoints for Secrets Manager/S3 and omit NAT).
4. **Security groups**: create `sg-alb`, `sg-app`, `sg-db` with the exact rules from §2.2.2 (reference SG IDs for `8000` and `5432`, never public CIDRs).
5. **RDS**: create DB subnet group (`ei-private-a`, `ei-private-b`), then RDS PostgreSQL 16 (`db.t4g.medium` demo / Multi-AZ prod), master user `ei`, encrypted storage, TLS enforced, automated backups + PITR, parameter group compatible with RLS; note the endpoint and attach `sg-db`.
6. **Secrets Manager**: store `DATABASE_URL` (`postgresql+psycopg://ei:<pwd>@<rds-endpoint>:5432/engineering_intelligence?sslmode=require`), `POSTGRES_PASSWORD`, `JWT_SECRET` (32+ random bytes), `JWT_ISSUER`, `JWT_AUDIENCE`, `API_KEYS`, optional `LLM_API_KEY`.
7. **Policy documents S3 + IAM**: deploy `infra/aws/policy-docs-bucket.yaml` with `EnvironmentName=demo` and `AllowedCorsOrigin=https://ei-demo.example.com` to create `ei-policy-docs-demo-<account>`, its bucket policy and `ei-policy-docs-demo-role` / instance profile (least-privilege `orgs/*` access, versioning, AES-256, public access blocked, TLS-only).
8. **EC2 + IAM**: create IAM role/instance profile allowing `secretsmanager:GetSecretValue`, `ssm:GetParameter` and the policy-docs bucket access (attach `ei-policy-docs-demo-profile`, or merge the policy statements; no long-lived AWS keys on host); launch `t3.medium` Amazon Linux 2023 / Ubuntu 22.04 in `ei-public-a` with EIP, `sg-app`, 30+ GiB EBS (for `/artifacts` and `ui/dist`), install Docker Engine + Compose v2; fetch secrets into `/opt/ei/infra/.env` (`0600`, root-owned) including `DOCUMENT_STORAGE_BACKEND=s3`, `POLICY_DOCS_BUCKET=ei-policy-docs-demo-<account>`, `S3_REGION`, `MAX_POLICY_DOC_BYTES=10485760`, `PRESIGNED_URL_TTL_SECONDS=900`.
9. **Build UI + boot stack**: `cd ui && npm ci && npm run build`; copy `ui/dist/console/browser` to `<DEPLOY_PATH>/ui/dist/console/browser`; then `cd /opt/ei/infra && bash /opt/ei/scripts/preflight.sh && docker compose --profile demo pull && docker compose run --no-deps --rm migrate && docker compose --profile demo up -d`.
10. **ALB + TLS + DNS**: create target group (type `instance`, port `8000`, health check `/health` → 200, deregistration delay 30s), register EC2, request ACM cert for `ei-demo.example.com`, add HTTPS `:443` listener with cert + HTTP `:80 → :443` redirect, create Route53 alias A record to ALB. Align ALB body-size/idle timeout with `MAX_REQUEST_BYTES` (default 20 MiB); ensure `CORS_ORIGINS` matches the exact HTTPS origin and S3 CORS allows it for presigned downloads.
11. **GitHub Actions + verify**: set `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PATH` (and `DEMO_DEPLOY_*` for auto demo), secret `DEPLOY_SSH_KEY`, and required reviewers on the `production` environment; then run the checks in §9.

#### 2.2.4 AWS Production topology (EKS variant)

For production scale, reuse the same VPC/subnet/SG pattern but run the backend on EKS: ALB in public subnets, worker nodes in private subnets, RDS and EFS/shared artifacts in private subnets, private versioned S3 for PDF/DOCX policy originals via IRSA, secrets via External Secrets/IRSA, and no direct SSH.

```mermaid
flowchart TB
  Dev["Developers / Approvers<br/>ei CLI · VS Code .vsix · Browser /ui"]
  CF["CloudFront (optional)<br/>static UI"]
  ALB["AWS Load Balancer Controller<br/>ALB + ACM :443"]
  EKS["EKS cluster (private subnets)<br/>ei-api · ei-worker · ei-migrate Job<br/>IRSA / External Secrets"]
  RDS["RDS PostgreSQL 16<br/>Multi-AZ · TLS · PITR (sg-db)"]
  EFS["EFS / S3<br/>shared /artifacts"]
  PDOC["Private S3 (versioned, AES-256)<br/>ei-policy-docs-production-&lt;account&gt;<br/>orgs/&lt;org&gt;/policies/..."]
  SM["Secrets Manager"]
  CW["CloudWatch / SIEM<br/>logs · /metrics · /v1/audit-logs"]
  GHCR["GHCR / ECR"]

  Dev -->|"HTTPS :443"| CF
  Dev -->|"HTTPS :443"| ALB
  CF -->|"HTTPS :443"| ALB
  ALB -->|"HTTP :8000 (Ingress)"| EKS
  GHCR -->|"image pull :443"| EKS
  EKS -->|"Postgres :5432 (sg-eks -> sg-db)"| RDS
  EKS -->|"NFS :2049 / S3 :443"| EFS
  EKS -->|"S3 :443 PutObject/GetObject via IRSA"| PDOC
  Dev -.->|"presigned GET :443"| PDOC
  EKS -->|"IRSA :443"| SM
  EKS -->|"logs / metrics / audit"| CW
```

**Plain-text box diagram (renders in any Markdown viewer or terminal):**

```text
  +--------------------------------------+  +------------------------------+    +------------+
  | Developers / Approvers               |->| GitHub Actions               |--->| GHCR / ECR |
  | ei CLI | VS Code .vsix | Browser /ui |  | image push | kubectl apply   |    +------------+
  +--------------------------------------+  +------------------------------+
                  | HTTPS :443                            |
                  v                                       |
  +--------------------------------------+                |
  | CloudFront (optional)                |                |
  | static /ui                           |                | deploy / image pull :443
  +--------------------------------------+                |
                  |                                       |
                  |                                       |
                  v                                       v
  +------------------------------------------+      +----------------------------------------+
  | ALB + ACM (AWS Load Balancer Controller) |:8000 | EKS cluster (private subnets)          |
  | :443 HTTPS | Ingress -> :8000            |----->| ei-api | ei-worker | ei-migrate | IRSA |
  +------------------------------------------+      +----------------------------------------+
                  |                                                     |
                  |                                                     |
                  v                                                     v
  +------------------------------+  +--------------------------+  +------------------------------+
  | RDS PostgreSQL 16            |  | EFS / S3 artifacts       |  | Secrets Manager              |
  | :5432 TLS | Multi-AZ | PITR  |  | NFS :2049 / S3 :443      |  | External Secrets / IRSA :443 |
  +------------------------------+  +--------------------------+  +------------------------------+
                                     | Private S3 policy docs (versioned, AES-256, orgs/*)
                                     | ei-api ServiceAccount IRSA :443; browser presigned GET :443


  +--------------------------------------------+
  | CloudWatch / SIEM                          |
  | logs | /metrics | /v1/audit-logs           |  <-- logs / metrics / audit from EKS
  +--------------------------------------------+
```


Provision with `kubectl apply -f infra/k8s/configmap.yaml`, `kubectl create secret generic ei-secrets ...`, `kubectl apply -f infra/k8s/migrate-job.yaml` (wait for completion), then `kubectl apply -f infra/k8s/api.yaml -f infra/k8s/worker.yaml` (see §4.4). `api.yaml` declares the `ei-api` ServiceAccount with IRSA annotation pointing at the role from `infra/aws/policy-docs-bucket.yaml`; replace `REPLACE_ACCOUNT_ID` in the ConfigMap/ServiceAccount/CloudFormation parameter with your account ID.

1. **VPC**: 2 public + 2 private subnets, NAT gateway (or VPC endpoints including S3), route tables.
2. **Security groups**:
   - ALB SG: inbound `443` from stakeholder CIDRs/VPN, outbound to app SG.
   - App/EKS node SG: inbound `8000` from ALB SG only; no inbound SSH (use SSM Session Manager or `kubectl exec`); outbound `5432` to RDS SG and `443` to S3 (policy documents + shared artifacts).
   - RDS SG: inbound `5432` from app SG only.
3. **RDS PostgreSQL 16+**: TLS enforced, encrypted storage, automated backups + PITR, dedicated non-superuser `ei`, parameter group supporting RLS, `sslmode=require` in `DATABASE_URL`.
4. **EKS cluster + managed node group** in private subnets: EFS persistent volume (or S3 artifact backend) shared by `ei-api`/`ei-worker` for `/artifacts`; `ei-api` ServiceAccount annotated with the IRSA role ARN for Secrets Manager/SSM and policy-docs S3 (no long-lived AWS keys in pods).
5. **ALB + ACM + Route53**: HTTPS listener 443 with ACM cert, target group on port `8000`, health check `/health` → 200, 80→443 redirect, DNS alias for the production console origin. Align ALB body-size/idle timeout with `MAX_REQUEST_BYTES` (default 20 MiB).
6. **Secrets Manager / SSM Parameter Store**: `DATABASE_URL`, `POSTGRES_PASSWORD`, `JWT_SECRET` (32+ random bytes), `JWT_ISSUER`, `JWT_AUDIENCE`, `API_KEYS`, optional `LLM_API_KEY`, `NEO4J_PASSWORD`.
7. **Policy documents S3 + IRSA**: deploy `infra/aws/policy-docs-bucket.yaml` with `EnvironmentName=production`, `AllowedCorsOrigin=https://<your-console-origin>` and `EksOidcProviderArn=<EKS OIDC provider ARN>` to create the private versioned bucket and `ei-policy-docs-production-role` (trusting both EC2 and `system:serviceaccount:default:ei-api`). Set `DOCUMENT_STORAGE_BACKEND=s3` and `POLICY_DOCS_BUCKET` in `infra/k8s/configmap.yaml`.
8. **Identity**: for JWT demo, either an OIDC IdP (Cognito/Entra/Okta) issuing verifiable tokens or pre-issued demo JWTs signed with `JWT_SECRET` and matching `JWT_ISSUER`/`JWT_AUDIENCE`; provision verified org domain + scoped memberships in the DB.
9. **Observability**: CloudWatch log group + alarms (5xx, `/health`, CPU/mem/disk), `/metrics` scrape, SIEM export of `/v1/audit-logs`.

### 2.3 Local prerequisites
Docker Engine + Compose v2, Python 3.12+, Node.js 20+ (Node 24 in CI), `bash scripts/preflight.sh` passing.

### 2.4 Known code gaps to account for
- `infra/k8s/configmap.yaml` includes `ENTERPRISE_RBAC_ENABLED`, `INTERACTIVE_CONTEXT_REQUIRED`, `CLI_SESSION_TTL_MINUTES`, `CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE`, `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP` and `DOCUMENT_STORAGE_BACKEND=s3`; replace `REPLACE_ACCOUNT_ID` in `POLICY_DOCS_BUCKET`/`JWT_ISSUER` and align `CORS_ORIGINS` with your exact HTTPS origin.
- `ARTIFACT_BACKEND=local` works with the `ei_artifacts` Docker volume on one EC2 instance; for multi-replica EKS `api`/`worker`, use EFS or an S3 artifact backend so both pods see the same artifacts.
- `CORS_ORIGINS` defaults to localhost; set the exact HTTPS origin(s) on AWS.
- The Angular console's role selector includes both legacy and scoped roles and stores session config in browser `localStorage`; with `AUTH_MODE=jwt`, identity/role is enforced from the verified JWT and server-side memberships, not the dropdown. Presigned S3 downloads require the exact console origin in `AllowedCorsOrigin` and `CORS_ORIGINS`.
- Production CLI onboarding requires verified IdP JWT / OIDC device flow; `POST /v1/cli/auth/demo` returns 403 when `RUNTIME_PROFILE=production`.
- `ei anchors pull --format vscode` computes the SHA-256 workspace fingerprint over all `.tf`/`.tfvars`/`.tf.json` files in the repo root; developers must open that same root in VS Code.

---

## 3. Postgres deployment

### 3.1 Local demo (Compose)
`infra/docker-compose.yml:48` defines `postgres:16-alpine` with user `ei`, database `engineering_intelligence`, named volume `postgres_data`, and `pg_isready` healthcheck:

```bash
cp infra/.env.example infra/.env
bash scripts/preflight.sh
(cd infra && docker compose --profile demo up -d postgres)
docker compose -f infra/docker-compose.yml exec postgres \
  psql -U ei -d engineering_intelligence -c '\dt'
```

### 3.2 AWS RDS PostgreSQL
Create RDS PostgreSQL 16+ (e.g. `db.t4g.medium` for demo, Multi-AZ + PITR for production) in the private subnets, with TLS and encryption enabled. From the EC2 host, store the connection string in Secrets Manager and render it into `infra/.env` (root-owned, `0600`, never committed):

```env
DATABASE_URL=postgresql+psycopg://ei:<secret>@<rds-endpoint>:5432/engineering_intelligence?sslmode=require
```

Verify connectivity and TLS from the app host:

```bash
psql "$DATABASE_URL" -c 'SELECT version();'
```

### 3.3 Migrations (required before every backend rollout)
Migrations run as a one-shot `migrate` service (`infra/docker-compose.yml:66`, `command: ["alembic", "upgrade", "head"]`) that waits for `postgres` health, or as `infra/k8s/migrate-job.yaml` on EKS.

```bash
# Local / EC2 Compose (--no-deps avoids starting the unused local postgres container on RDS)
cd infra
docker compose run --no-deps --rm migrate

# Or directly from a backend environment with DATABASE_URL set
cd backend && alembic upgrade head
```

Verify schema invariants after migration:

```sql
-- Tenant RLS + immutability triggers
SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public' AND rowsecurity;
SELECT tgname, relname FROM pg_trigger JOIN pg_class ON pg_class.oid = pg_trigger.tgrelid
 WHERE NOT tgisinternal AND relname IN
   ('decision_packages','recommendation_anchors','approval_decisions','authorized_executions','policy_documents');
-- Enterprise CLI/RBAC + policy document tables from 0001
SELECT tablename FROM pg_tables WHERE schemaname = 'public'
 AND tablename IN ('organization_domains','user_identities','cli_sessions',
                   'policy_assignment_selections','policy_documents');
-- Verify parsed content and S3 reference on an uploaded document
SELECT id, s3_url, content_hash, length(parsed_text) FROM policy_documents LIMIT 5;
```

### 3.4 Backup and rollback
- Take an RDS snapshot (or `pg_dump`) before any migration rollout.
- Prefer **backend image rollback + forward-fix** over `alembic downgrade`, which drops all tables. The single migration `0001_initial_schema.py` assumes a fresh database.

---

## 4. Backend deployment (API + worker)

### 4.1 Build the image
```bash
# GHCR (matches .github/workflows/deploy.yml) or ECR
export EI_IMAGE=<account>.dkr.ecr.<region>.amazonaws.com/ei-api   # or ghcr.io/<org>/<repo>/api
export EI_IMAGE_TAG=demo-1
aws ecr get-login-password | docker login --username AWS --password-stdin "<account>.dkr.ecr.<region>.amazonaws.com"
docker build -t "$EI_IMAGE:$EI_IMAGE_TAG" ./backend
docker push "$EI_IMAGE:$EI_IMAGE_TAG"
```

`backend/Dockerfile` uses Python 3.12 slim, non-root `appuser`, exposes `8000`, and has a `/health` HEALTHCHECK. The same image runs `api` (`SERVICE_ROLE=api`, `uvicorn app.main:app`), `worker` (`SERVICE_ROLE=worker`, `python -m app.workers.runner`), `migrate`, and `seed`.

### 4.2 Environment configuration

| Variable | AWS Demo | AWS Production | Why |
| --- | --- | --- | --- |
| `DATABASE_URL` | RDS URL + `sslmode=require` | RDS URL + `sslmode=require` | Postgres/RLS |
| `RUNTIME_PROFILE` | `local` | `production` | `production` disables demo CLI login |
| `AUTH_MODE` | `jwt` | `jwt` | No trusted headers on network-exposed hosts |
| `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE` | Set (32+ byte secret) | Set from secret manager | HS256 verification |
| `ENTERPRISE_RBAC_ENABLED` | `true` | `true` | ADR-58 scoped roles |
| `INTERACTIVE_CONTEXT_REQUIRED` | `true` | `true` | `409 CLI_CONTEXT_REQUIRED` gate |
| `CLI_SESSION_TTL_MINUTES` | `720` | `120`–`720` | Hashed `ei_sess_*` expiry |
| `CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE` | `20` | `20` | Throttles unauthenticated discovery |
| `ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP` | `false` | `false` | Domain is a hint only |
| `CORS_ORIGINS` | `https://ei-demo.example.com` | Exact console origin(s) | No wildcard |
| `API_KEYS` | `{}` or scoped service keys | Scoped service keys JSON | Machine clients |
| `APPLY_ENABLED` | `false` | `false` | No autonomous apply |
| `TERRAFORM_RUNNER` | `none` | `none` (or `local` only with explicit authorization) | Isolated worker boundary |
| `ARTIFACT_BACKEND`, `ARTIFACT_ROOT` | `local`, `/artifacts` | EFS/S3-backed, `/artifacts` | Shared api/worker artifacts |
| `DOCUMENT_STORAGE_BACKEND` | `s3` (or `local` for pure-Linux Compose) | `s3` | Private PDF/DOCX originals (ADR-59) |
| `POLICY_DOCS_BUCKET`, `S3_REGION` | `ei-policy-docs-demo-<account>`, `us-east-1` | `ei-policy-docs-production-<account>`, `us-east-1` | Versioned AES-256 bucket via IAM profile / IRSA |
| `MAX_POLICY_DOC_BYTES`, `PRESIGNED_URL_TTL_SECONDS` | `10485760`, `900` | `10485760`, `900` | 10 MB upload cap; 15-min presigned GET |
| `RATE_LIMIT_PER_MINUTE` | `600` | Per-org budget | Abuse protection |
| `UI_ENABLED`, `UI_DIST` | `true`, `/ui/dist/console/browser` | `true`, `/ui/dist/console/browser` | Same-origin console |
| `WORKER_ENABLED` | `true` | `true` | Durable stage worker |

### 4.3 AWS Demo on EC2 + Compose (recommended demo path)
1. Install Docker Engine + Compose v2, create `/opt/ei/infra`, and fetch secrets into `/opt/ei/infra/.env` (`0600`, root-owned):

```env
EI_IMAGE=<account>.dkr.ecr.<region>.amazonaws.com/ei-api
EI_IMAGE_TAG=demo-1
DATABASE_URL=postgresql+psycopg://ei:<secret>@<rds>:5432/engineering_intelligence?sslmode=require
RUNTIME_PROFILE=local
AUTH_MODE=jwt
JWT_SECRET=<32+ byte secret>
JWT_ISSUER=https://<idp>
JWT_AUDIENCE=ei-api
CORS_ORIGINS=https://ei-demo.example.com
EI_API_PORT=8000
UI_ENABLED=true
APPLY_ENABLED=false
TERRAFORM_RUNNER=none
ENTERPRISE_RBAC_ENABLED=true
INTERACTIVE_CONTEXT_REQUIRED=true
CLI_SESSION_TTL_MINUTES=720
CLI_BOOTSTRAP_RATE_LIMIT_PER_MINUTE=20
ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=false
DOCUMENT_STORAGE_BACKEND=s3
POLICY_DOCS_BUCKET=ei-policy-docs-demo-123456789012
S3_REGION=us-east-1
MAX_POLICY_DOC_BYTES=10485760
PRESIGNED_URL_TTL_SECONDS=900
RATE_LIMIT_PER_MINUTE=600
WORKER_ENABLED=true
```

2. Build the UI bundle (§5) on the host or ship it via CI (§8), then run:
```bash
cd /opt/ei/infra
bash /opt/ei/scripts/preflight.sh
docker compose --profile demo pull
docker compose run --no-deps --rm migrate     # one-shot migration
docker compose --profile demo up -d           # seed (once) + api + worker
```
3. ALB target group → EC2 `:8000`, health check `/health` (200), deregistration delay 30s, HTTPS 443 with ACM cert, Route53 alias to `ei-demo.example.com`, SG restricted to stakeholder CIDRs.

### 4.4 AWS Production (EKS manifests in `infra/k8s/`)
```bash
# 1. Push backend image to ECR/GHCR, update image refs in api.yaml, worker.yaml, migrate-job.yaml
# 2. Ensure infra/k8s/configmap.yaml has the enterprise flags and S3 bucket (see §4.2)
kubectl apply -f infra/k8s/configmap.yaml
kubectl create secret generic ei-secrets \
  --from-literal=DATABASE_URL='postgresql+psycopg://...' \
  --from-literal=POSTGRES_PASSWORD='...' \
  --from-literal=JWT_SECRET='...' \
  --from-literal=API_KEYS='{}'
# 3. One-shot migration before rollout
kubectl apply -f infra/k8s/migrate-job.yaml
kubectl wait --for=condition=complete job/ei-migrate --timeout=300s
# 4. Separate api and worker deployments from the same image
kubectl apply -f infra/k8s/api.yaml -f infra/k8s/worker.yaml
kubectl rollout status deployment/ei-api deployment/ei-worker
```
Ingress: AWS Load Balancer Controller (ALB + ACM) or CloudFront → NLB. Mount a shared EFS claim (or configure S3 artifact backend) for `/artifacts`, keep `DOCUMENT_STORAGE_BACKEND=s3` with `POLICY_DOCS_BUCKET` in `ei-config` and the `ei-api` IRSA ServiceAccount from `api.yaml`, and keep `ENTERPRISE_RBAC_ENABLED`/`INTERACTIVE_CONTEXT_REQUIRED` enabled for enterprise CLI mode.

### 4.5 Verify and roll back
```bash
curl -fsS https://ei-demo.example.com/health
curl -fsS https://ei-demo.example.com/ready
curl -fsS https://ei-demo.example.com/metrics
curl -fsS https://ei-demo.example.com/v1/orchestration/plan   # autonomous_apply: false
```
**Rollback:** set `EI_IMAGE_TAG` back to the previous tag, `docker compose pull api worker && docker compose up -d api worker` (or `kubectl rollout undo deployment/ei-api deployment/ei-worker`), then poll `/health`. `.github/workflows/deploy.yml` automates this on failed healthcheck.

---

## 5. UI deployment (Angular console)

### 5.1 Build the static bundle
```bash
cd ui
npm ci --no-audit --no-fund
npm run typecheck
npm run build       # -> ui/dist/console/browser
```

### 5.2 Same-origin `/ui` (recommended for demo and EC2)
`infra/docker-compose.yml:99` mounts `../ui/dist:/ui/dist:ro` into `api`. With `UI_ENABLED=true` and `UI_DIST=/ui/dist/console/browser`, FastAPI serves the console at `https://ei-demo.example.com/ui` — no CORS configuration needed for the console itself. Copy `ui/dist/console/browser` to `<DEPLOY_PATH>/ui/dist/console/browser` on the host and restart `api` (GitHub Actions does this automatically in §8).

### 5.3 Separate static host (alternative)
`ui/Dockerfile` builds the bundle and serves it under `/ui` with `nginx:1.27-alpine` (`ui/nginx.conf`, redirects `/` → `/ui/`):

```bash
docker build -t ei-ui:<tag> ./ui
docker run --rm -p 8080:80 ei-ui:<tag>
```
For S3 + CloudFront, upload `ui/dist/console/browser` to `s3://<bucket>/ui/`, then set `CORS_ORIGINS=https://<cloudfront-domain>` on the backend (exact origin, no wildcard).

### 5.4 Dev hot reload
```bash
(cd infra && docker compose --profile dev up --build)   # ng serve on :4200, proxy -> api
# or
(cd ui && npm start)
```

### 5.5 Verify
```bash
curl -fsS -o /dev/null -w "ui=%{http_code}\n" https://ei-demo.example.com/ui/
```
In the browser: configure endpoint/org/actor/role (and JWT in `AUTH_MODE=jwt`), then check **Overview → Anchors & IDE → Decision Package → Approvals → Audit**, including the `vscode://file/<path>:<line>` deep link.

---

## 6. VS Code Extension deployment

### 6.1 Build, test, package
```bash
cd ide/vscode
npm install --no-audit --no-fund
npm test            # tsc compile + 5 node:test unit tests (out/diff.test.js)
npm run package     # vsce package -> engineering-intelligence-1.3.0.vsix
```

### 6.2 Distribute and install
Publish the `.vsix` to an internal VS Code gallery, a GitHub Release (§8.6), or S3. Developers install with:

```bash
code --install-extension engineering-intelligence-1.3.0.vsix
# or VS Code -> Extensions -> "..." -> Install from VSIX...
```
For development, press **F5** in `ide/vscode` to launch an Extension Development Host.

### 6.3 Workspace provisioning (via CLI — no secrets in workspace settings)
```bash
ei init --email <user>@<verified-domain> --api https://ei-demo.example.com --path <terraform-root>
ei anchors pull --format vscode --api https://ei-demo.example.com --path <terraform-root>
```
`ei anchors pull --format vscode` writes `<repo>/.ei/anchors.json` and merges non-secret `engineeringIntelligence.*` settings into `<repo>/.vscode/settings.json` (`endpoint`, `organizationId`, `projectId`, `actor`, `role`, `workspaceFingerprint`, `inlineDiff.enabled: true`). These workspace settings are safe to commit. Optionally set `engineeringIntelligence.decisionsFile` to `.ei/review-decisions.json` so `ei review` and the IDE share Accept/Reject state (fingerprint-keyed, no secrets).

For `AUTH_MODE=jwt`, set `engineeringIntelligence.token` in VS Code **User settings** only (never in workspace settings or git), along with your scoped `engineeringIntelligence.role` (`ORG_ADMIN` / `BU_MANAGER` / `PROJECT_LEAD` or legacy role). The extension also exposes CLI-equivalent Command Palette workflows (Context Bootstrap, CLI Context, Doctor, Policy Catalog/Select, Create & Run Assessment, Assessment Status) over direct backend HTTP, so extension-only users do not need the `ei` binary; in production JWT mode set `engineeringIntelligence.token` first because demo login is disabled.

### 6.4 Developer first-run and verification
1. Open the **exact Terraform root** that was analysed as the VS Code workspace folder (fingerprint is SHA-256 over all `.tf`/`.tfvars`/`.tf.json` files in that root).
2. Open the anchored `.tf` file (demo: `fixtures/stage3_ecs_alb_rds/rds.tf:46`, `ORG-NET-01`): red strikethrough on `cidr_blocks = ["0.0.0.0/0"]`, green `+ source_security_group_id = ...`, CodeLens `✔ Accept` / `✖ Reject` / `View recommendation`, diagnostics with evidence refs, status bar `EI: N pending · ...`.
3. `Accept` / `Reject` per anchor, `Accept all N suggestions in this file` / `Reject all`, `Clear Accept/Reject Decisions`. Acceptance edits the **unsaved editor buffer only** — never writes to disk, commits, pushes, approves, or applies. Destructive suggestions require confirmation.
4. If `EI: offline`: hover status bar for the API error (the status bar shows `EI: cached anchors` when matching `.ei/anchors.json` is loaded offline), run `ei doctor` or `Engineering Intelligence: Doctor (Readiness Check)`, check endpoint/token/fingerprint. `409 CLI_CONTEXT_REQUIRED` means `ei init` or `Engineering Intelligence: Bootstrap Context (Org Discovery)` must be run first.

---

## 7. CLI deployment

### 7.1 Build, publish, install
```bash
# Build (version set in cli/pyproject.toml)
python -m build cli        # dist/engineering_intelligence_cli-<ver>-py3-none-any.whl + .tar.gz
```
Publish the wheel/sdist to AWS CodeArtifact / internal PyPI, or attach to a signed GitHub Release / S3 bucket. Only runtime dependency: `httpx>=0.27` (`keyring` optional).

```bash
pip install engineering-intelligence-cli     # distributed wheel
# or for source contributors
pip install -e cli
ei --help && ei doctor --json
```

### 7.2 Developer handoff guide
```bash
ei init --email <user>@<verified-domain> --api https://ei-demo.example.com
ei context show                                   # cached org/BU/project/policy
ei policy catalog                                 # approved versions + assignments
ei policy select --scope org --policy ORG-BASELINE --version v1.0
ei scan create --wait                             # gated by configured context
ei review                                         # ANSI red/green inline terminal review
ei review status                                  # selector index + pending/accepted/rejected counts
ei review accept 1 --dry-run                      # exact-match edit preview (no write)
ei review accept 1                                # working-tree only (--patch / --buffer opt-outs)
ei review reject 1 / ei review clear
ei anchors pull --format vscode                   # prepares IDE workspace settings
ei doctor                                         # Git email/remote, auth, context, fingerprint
ei auth status / logout
```
Global flags on every command: `--api`, `--path`, `--json`. Token stored in OS keyring or `0600` `~/.ei/credentials.json` (override with `EI_HOME`). Exit codes: `0` ok, `2` usage, `3` auth, `4` forbidden, `5` context required, `6` API error, `7` conflict.

**CLI ↔ IDE parity:** `ei review` uses the same red/green line diff and exact-match, line-shift-safe edit planner as the VS Code extension (`cli/src/ei/diff.py` mirrors `ide/vscode/src/diff.ts`). Accept never commits, pushes, approves or applies Terraform; governance actions remain in `/ui`.

**Enterprise note:** selecting a policy context only updates the session/assignment within role permissions — it never mutates approved policy versions or calls `terraform apply`. Domain match is a discovery hint only. In `RUNTIME_PROFILE=production`, demo login is disabled: authenticate with a verified IdP JWT / OIDC device flow before bootstrapping a CLI session.

---

## 8. GitHub Actions — deploying on the latest code push

### 8.1 Workflows and triggers (as implemented)

**`.github/workflows/ci.yml`** — quality gate on `pull_request` and `push` to `main`:
`lint` (ruff, mypy) · `test` (pytest) · `contract` (schema export check) · `docker-build` · `ui-build` (Angular typecheck/build + extension `npm test`) · `cli` (install + `ei --help`/`ei doctor`) · `compose-demo` (full Compose stack + `/ui`, `/v1/analyses`, `rds.tf:46` anchor + `ei init`/`anchors pull` smoke).

**`.github/workflows/deploy.yml`** — artifact build and rollout:

| Trigger | Condition | What happens |
| --- | --- | --- |
| `push` to `main` | CI workflow completes `success` on `main` | Build/push backend image (`sha-<commit>`), build UI bundle, build VSIX + CLI wheel/sdist, upload artifacts, **auto-deploy to Demo** (when `DEMO_DEPLOY_HOST` is configured) |
| `push` tag `v*` | Tag push | Build/push versioned backend image, build UI bundle, build VSIX + CLI wheel/sdist, **create GitHub Release** with `.vsix` + wheel/sdist, then **Production deploy** gated by required reviewers on the `production` environment |
| `workflow_dispatch` | Manual | Choose `target` (`demo` / `production`) and `components` (`migrate,backend,ui`) for a selective rollout |

Production is never auto-deployed from a raw `main` push: it is released by `v*` tag or manual dispatch **after** the protected `production` environment's required reviewers approve. Demo auto-deploy triggers on CI success so the latest code is always live on the demo URL.

### 8.2 One-time GitHub configuration
1. **Settings → Secrets and variables → Actions**:
   - Secrets: `DEPLOY_SSH_KEY` (least-privilege key on demo/prod hosts), optional `DEMO_DEPLOY_SSH_KEY`.
   - Variables: `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PATH` (production host, e.g. `/opt/ei/infra`), and for auto demo rollout `DEMO_DEPLOY_HOST`, `DEMO_DEPLOY_USER`, `DEMO_DEPLOY_PATH`.
   - If pushing to ECR instead of GHCR, add an OIDC AWS role variable `AWS_DEPLOY_ROLE_ARN` and configure `aws-actions/configure-aws-credentials`; the workflow currently pushes to GHCR using the built-in `GITHUB_TOKEN` (`permissions: packages: write`).
2. **Settings → Environments → `production`**: add **required reviewers** (and optionally a deployment branch/tag policy `v*`). This is the human approval gate before production rollout.
3. Ensure the target host has `docker compose v2`, `curl`, and `infra/.env` (with secrets from Secrets Manager); `DEPLOY_PATH` must point at the `infra/` directory.
4. Install `npm` deps lockfiles: `ui/package-lock.json` is committed; `ide/vscode` uses `npm install`.

### 8.3 Triggering a deployment with the latest code
```bash
# 1. Push latest code to main -> CI runs -> on success: images + artifacts built and Demo auto-deployed
git push origin main

# 2. Cut a release tag -> versioned images + GitHub Release (.vsix, CLI wheel/sdist) -> Production deploy (requires approval)
git tag v1.3.0
git push origin v1.3.0

# 3. Manual / selective rollout: GitHub -> Actions -> Deploy -> Run workflow
#    target=demo or production, components=migrate,backend,ui
```
Monitor the `Deploy` workflow: it polls `http://127.0.0.1:8000/health` on the host 20 × 3s and automatically restores the previous `EI_IMAGE_TAG`, `EI_IMAGE`, and `ui/dist` on failure.

### 8.4 Which job deploys which component

| Component | CI job (`ci.yml`) | Deploy job (`deploy.yml`) |
| --- | --- | --- |
| Postgres / migrations | `compose-demo` (Compose migrate + seed) | `docker compose run --no-deps --rm migrate` before rollout (or `migrate-job.yaml` on EKS) |
| Backend (`api`, `worker`) | `lint`, `test`, `contract`, `docker-build`, `compose-demo` | `build-and-push` → GHCR image → `deploy-demo` / `deploy` SSH rollout + healthcheck + rollback |
| UI | `ui-build` (Angular typecheck + build) | `build-ui` artifact → streamed to `<DEPLOY_PATH>/ui/dist`, `api` serves `/ui` |
| Extension | `ui-build` (`npm test`) | `build-distributions` → `.vsix` artifact → GitHub Release on `v*`; developers install VSIX |
| CLI | `cli` (install, `ei --help`, `ei doctor`) | `build-distributions` → wheel + sdist artifacts → GitHub Release on `v*`; developers `pip install` |

### 8.5 Rollback
- **Automatic**: `deploy.yml` restores previous `EI_IMAGE`/`EI_IMAGE_TAG` and `ui/dist` and restarts `api`/`worker` if `/health` fails.
- **Manual**: re-run `Deploy` with `workflow_dispatch` on an older tag, or on the host set `EI_IMAGE_TAG=<previous>` and restore `ui/dist.prev`, then `docker compose pull api worker && docker compose up -d api worker`.
- **Database**: restore RDS snapshot; do not rely on destructive `alembic downgrade` for the single `0001` schema.

### 8.6 Safety boundary
`deploy.yml` deploys **only this platform's own containers and static artifacts**. It never runs `terraform apply`, never merges PRs, and never deploys customer infrastructure (ADR-55). Concurrency groups prevent overlapping deployments to the same ref.

---

## 9. End-to-end deployment order and verification

1. **Postgres/RDS** → create DB, TLS, secrets, security groups (§3).
2. **Private policy-docs S3 + IAM** → deploy `infra/aws/policy-docs-bucket.yaml` for the tier, configure `DOCUMENT_STORAGE_BACKEND=s3`, `POLICY_DOCS_BUCKET`, `S3_REGION`, CORS origin and IAM instance profile / IRSA (§2.2.3 step 7, §2.2.4 step 7).
3. **Migrations** → `alembic upgrade head` on a fresh DB via `migrate` service / `migrate-job.yaml`; verify RLS + triggers (§3.3).
4. **Backend** → build/push image, configure `infra/.env`, roll out `api` + `worker` (§4); or let GitHub Actions do 3–5 (§8).
5. **UI** → `npm ci && npm run typecheck && npm run build`, serve at `/ui` (§5); verify `GET /ui/` returns 200.
6. **Extension** → `npm test && npm run package`, distribute `.vsix` (§6).
7. **CLI** → `python -m build cli`, distribute wheel, `pip install` on developer machines (§7).
8. **Developer smoke**:
```bash
curl -fsS https://ei-demo.example.com/health
curl -fsS https://ei-demo.example.com/ready
ei init --email <user>@<verified-domain> --api https://ei-demo.example.com --path <terraform-root>
ei scan create --wait --api https://ei-demo.example.com --path <terraform-root>
ei anchors pull --format vscode --api https://ei-demo.example.com --path <terraform-root>
ei policy documents list --api https://ei-demo.example.com --path <terraform-root>
ei doctor --api https://ei-demo.example.com --path <terraform-root>
```
9. **IDE + console smoke**: open `<terraform-root>` in VS Code with the `.vsix` installed, confirm red/green inline review and buffer-only `Accept`/`Reject`; open `/ui`, upload a `.pdf`/`.docx` on the **Policy Documents** tab and verify parsed text, S3 reference, presigned preview/download, requirement publication and explicit approval; inspect **Decision Package**, approve a preferred option with reason, generate a PR patch / plan-only pipeline, and verify the append-only **Audit** log.

---

## 10. Troubleshooting

| Symptom | Check |
| --- | --- |
| `EI: offline` in extension | Hover status bar tooltip; verify endpoint, token, `/health`; run `ei doctor` |
| No inline suggestions | Workspace fingerprint mismatch (open the exact analysed root); `ei anchors pull --format vscode`; `Refresh Anchors` |
| `409 CLI_CONTEXT_REQUIRED` / CLI exit `5` | Run `ei init` first; check `INTERACTIVE_CONTEXT_REQUIRED`, session context, and `CLI_SESSION_TTL_MINUTES` |
| `403 Demo CLI login is disabled in production` | Expected with `RUNTIME_PROFILE=production`; use verified IdP JWT / OIDC device flow |
| `401`/`403` from JWT | Check `JWT_SECRET`, `JWT_ISSUER`, `JWT_AUDIENCE`, verified `user_identities`, scoped `memberships` |
| CORS error on separate UI host | Set exact console origin in `CORS_ORIGINS` (no wildcard) and `AllowedCorsOrigin` on the policy-docs S3 bucket |
| Presigned policy document download fails | Verify `POLICY_DOCS_BUCKET`, `S3_REGION`, instance profile / `ei-api` IRSA role, `AllowedCorsOrigin`, and `PRESIGNED_URL_TTL_SECONDS` (URLs expire) |
| `400 Only .pdf and .docx policy documents are supported` / encrypted or scanned PDF rejected | Upload a text-based PDF or DOCX ≤ `MAX_POLICY_DOC_BYTES` (10 MB default); OCR image-only PDFs first |
| `403` on policy document upload/publish/approve | Read is org-wide; mutations require scoped `ORG_ADMIN`/`BU_MANAGER`/`PROJECT_LEAD` or `SECURITY_APPROVER` capability |
| Deploy job healthcheck rollback | Check `/health`, `/ready`, `docker compose logs api worker`, `DATABASE_URL`/RDS SG, migration status |
| Artifacts missing across replicas | Replace `ARTIFACT_BACKEND=local` with EFS/S3 shared backend on EKS; policy-doc originals use `DOCUMENT_STORAGE_BACKEND=s3` |
