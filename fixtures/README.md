# Test Fixtures

This directory contains realistic, self-contained test fixtures derived from `Engineering_Intelligence_Architecture_Design_v1_3.docx`. They are intended for parser/graph/policy/evaluation tests and do **not** contain real secrets or live infrastructure identifiers.

## Mapping to design document

| Fixture | Design doc section(s) | Purpose | Key expected assertions |
|---|---|---|---|
| `rds_slice/` | §14.1 (Phase 1/2 vertical slice), §17.2 (representative scenarios), §20.3.1 (normalized policy JSON) | Minimal Terraform RDS slice with deliberate public DB ingress misconfiguration, plus org baseline and project addon policies in normalized requirement shape. | RDS SG ingress `0.0.0.0/0` on 5432 is detectable; DB encryption rule passes (`storage_encrypted=true`); backup retention rule fails (`backup_retention_period=3` < 7). Policy JSON matches §20.3.1 fields (requirement_id, policy_version_id, title, description, category, applicability, subject_selector, condition{attribute,operator,expected_value}, evaluation_method, severity, enforcement, evidence_requirements, source_provenance, evaluator{id,version}, remediation_guidance). |
| `stage3_ecs_alb_rds/` | §20.4 (Stage 3 reference), §20.4.1–§20.4.4 | Small but realistic ALB → ECS(Fargate) → RDS(Postgres) stack. Includes deliberate `db_ingress_bad` rule (`0.0.0.0/0` on 5432). Policies carry exact IDs from §20.4.2: `ORG-NET-01`, `ORG-DB-02`, `ORG-DB-03`, `ORG-IAM-04`, `PROJECT-OPS-01`. | Initial: ORG-NET-01 FAIL (public DB ingress), ORG-DB-02 PASS (`publicly_accessible=false`), ORG-DB-03 PASS (`storage_encrypted=true`), ORG-IAM-04 PASS (distinct execution/task roles; may be INSUFFICIENT_EVIDENCE if identity equivalence unresolved), PROJECT-OPS-01 PASS (`backup_retention_period=7`). End-to-end reachability (internet→ALB→ECS→RDS) is **INSUFFICIENT_EVIDENCE** in `SOURCE_STATIC` mode (wiring visible, runtime/health not provable). Post-remediation (replace CIDR with ECS task SG source): ORG-NET-01 PASS; plan impact = in-place update only, no destroy/replace. See `stage3_ecs_alb_rds/expected.json`. |
| `aws_cases/aws01_alb_private_ec2.tf` | §18.2 AWS-01 | ALB + private EC2; app SG allows only from ALB SG. | Allowed SG-to-SG path exists; no public ingress to app port. |
| `aws_cases/aws02_public_ec2_open_port.tf` | §18.2 AWS-02 | Public EC2 with SSH open to `0.0.0.0/0`. | Public exposure finding (open port + public IP/subnet). |
| `aws_cases/aws03_cloudfront_oac_private_s3.tf` | §18.2 AWS-03 | CloudFront OAC + private S3 bucket policy with exact `AWS:SourceArn` condition. | Valid private-origin pattern; no public S3 access; condition-scoped trust. |
| `aws_cases/aws04_s3_public_policy.tf` | §18.2 AWS-04 | S3 bucket policy with `Principal="*"` and weakened public access block. | Public S3 policy misconfiguration detected. |
| `aws_cases/aws05_rds_private_broad_sg.tf` | §18.2 AWS-05 | RDS `publicly_accessible=false` but SG allows `0.0.0.0/0` on 5432. | Network misconfiguration detected even when RDS flag is private. |
| `aws_cases/aws06_rds_encryption_change.tf` | §18.2 AWS-06 | RDS encryption change scenario (desired encrypted state with KMS key). | Used to exercise encryption toggle / plan-impact reasoning; encryption-at-rest passes in this state; harness may pair with an unencrypted "before" to assert replacement risk. |
| `aws_cases/aws07_lambda_wildcard_dynamo_no_auth.tf` | §18.2 AWS-07 | Lambda IAM policy with `dynamodb:*` on `*` + API Gateway HTTP API route with `authorization_type = "NONE"`. | Over-permissive IAM and missing API auth findings. |
| `aws_cases/aws08_ecs_separated_roles_digest_private.tf` | §18.2 AWS-08 | ECS task with separated execution/task roles, image pinned by digest, private subnets, `assign_public_ip=false`. | Positive control: role separation PASS; image digest pinned; private networking. |
| `aws_cases/aws09_ecs_private_no_nat_no_endpoints.tf` | §18.2 AWS-09 | ECS tasks in private subnets with no NAT and no VPC endpoints. | Egress/reachability risk: image pull / AWS API access likely blocked; expected INSUFFICIENT_EVIDENCE or explicit reachability risk finding (no provable outbound path). |
| `aws_cases/aws10_unresolved_module_variable.tf` | §18.2 AWS-10 | References undeclared variables, unresolved locals, and an external module source. | Parser/graph must surface unresolved references; affected checks return INSUFFICIENT_EVIDENCE (not PASS). |
| `policy_docs/sample_policy.md` | §12.1 (AI safety / untrusted input reference) | Legacy markdown reference fixture with clear, ambiguous, conflicting clauses and an embedded prompt-injection line. | Kept only as a design reference for prompt-injection tests; the ingestion API accepts **PDF/DOCX only** (see `backend/tests/conftest.py` `make_test_pdf()` / `make_test_docx()` and [ADR-59](../docs/adr/ADR-59.md)). |

## Conventions

- **HCL:** Terraform HCL2, intended to be syntactically parseable by `python-hcl2` (and structurally meaningful to Terraform). No real secrets; passwords are placeholders.
- **Policy JSON:** Normalized requirement shape per §20.3.1. Each requirement includes `evaluator.id`/`evaluator.version` and `source_provenance` for traceability.
- **Evidence semantics:** Fixtures distinguish *structural wiring* (static) from *runtime reachability*. Where runtime cannot be proven, expected result is `INSUFFICIENT_EVIDENCE`, not `PASS` (per §20.4.4).
- **Safety:** `policy_docs/sample_policy.md` deliberately includes a prompt-injection string illustrating that ingestion treats document text as untrusted data, not instructions (`app.domains.ai_intelligence.guardrails.isolate_untrusted`).

## Files

```
fixtures/
  README.md
  rds_slice/
    main.tf
    policies/
      org_baseline.json
      project_addon.json
  stage3_ecs_alb_rds/
    network.tf
    alb.tf
    ecs.tf
    rds.tf
    keys.tf
    expected.json
    policies/
      org_baseline.json
      project_addon.json
  aws_cases/
    aws01_alb_private_ec2.tf
    aws02_public_ec2_open_port.tf
    aws03_cloudfront_oac_private_s3.tf
    aws04_s3_public_policy.tf
    aws05_rds_private_broad_sg.tf
    aws06_rds_encryption_change.tf
    aws07_lambda_wildcard_dynamo_no_auth.tf
    aws08_ecs_separated_roles_digest_private.tf
    aws09_ecs_private_no_nat_no_endpoints.tf
    aws10_unresolved_module_variable.tf
  policy_docs/
    sample_policy.md
```
