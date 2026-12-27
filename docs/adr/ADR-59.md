# ADR-59: PDF/DOCX Policy Document Ingestion into Private S3 and Org-Wide Document Library

- Status: Accepted
- Date: 2026-12-26

## Context
Policy source documents must be authentic, auditable and readable across the organization, while normalized authoritative policy requirements remain human-reviewed, versioned and immutable. Accepting arbitrary markdown/text files and keeping only extracted sections loses provenance and makes it difficult to verify what humans actually approved.

## Decision
- Accept **only `.pdf` and `.docx`** uploads (default `MAX_POLICY_DOC_BYTES=10485760`). Validate extension, magic bytes and container structure; reject empty, encrypted/password-protected or OCR-less image-only PDFs and DOCX files with no extractable text.
- Store original bytes in a **private, versioned, AES-256 S3 bucket** with public access blocked and TLS-only bucket policy, under tenant-prefixed keys `orgs/<organization_id>/policies/<policy_key>/<version_id>_<filename>`. EC2 demo uses an instance profile; EKS production uses IRSA (`infra/aws/policy-docs-bucket.yaml`, `infra/k8s/api.yaml`). A filesystem adapter (`DOCUMENT_STORAGE_BACKEND=local`) preserves Compose/demo operation without AWS credentials.
- Persist `s3_url`, `s3_bucket`, `s3_key`, `content_type`, `file_size_bytes`, `page_count`, SHA-256 `content_hash`, `parsed_text` and exact-location `parsed_sections` on the append-only `policy_documents` table. Duplicate content for the same policy is rejected (`409 DUPLICATE_POLICY_DOCUMENT`).
- Parse PDFs with `pypdf` and DOCX paragraphs/tables with `python-docx`. Untrusted section text is isolated with `isolate_untrusted()` and `assert_no_credentials()` before any advisory AI extraction call. AI drafts are never authoritative evidence.
- Every upload creates a new immutable `DRAFT` `PolicyVersion` bound to its `PolicyDocument`. Human-reviewed normalized `PolicyRequirement` objects (`PUT /v1/policies/{version_id}/requirements`) are validated with `validate_requirements()` and bound to `source_provenance.document_id`. Only an explicit human `POST /v1/policies/{version_id}/approve` performs the one-way `DRAFT → APPROVED` transition; approval is impossible before validated requirements exist.
- **Read/view access is org-wide**: any authenticated user in the tenant may list documents, read parsed text/sections and obtain a short-lived presigned GET URL (`PRESIGNED_URL_TTL_SECONDS`, default 900 s) or authenticated local `/content` bytes. Upload, requirement publication and approval stay scoped by capability (`ORG_ADMIN` > `BU_MANAGER` > `PROJECT_LEAD`, plus `SECURITY_APPROVER`).
- The CLI exposes read-only `ei policy documents list`; upload, review, publication and approval are console-only at `/ui` → **Policy Documents**.
- The schema is maintained as a **single fresh-database migration** (`backend/alembic/versions/0001_initial_schema.py`) that creates all tables, tenant RLS policies, immutability/append-only triggers and indexes; chained migrations were removed because the database is restarted fresh.

## Consequences
- Original PDF/DOCX bytes and their parsed text remain jointly auditable with a SHA-256 digest and S3 object reference, without exposing the bucket publicly.
- Tenant isolation is enforced by both PostgreSQL FORCE RLS and tenant-prefixed S3 keys with least-privilege IAM; presigned URLs expire quickly.
- Human approval, immutability, claim-verified advisory AI and no-autonomous-apply invariants are preserved; unknown/partial coverage still never becomes PASS.
- Fresh DB initialization is required whenever the model set changes; no incremental migration path is provided in this demo/preview build.
