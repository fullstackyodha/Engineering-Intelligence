# ADR-47: Repository/root/environment/account/region mappings are explicit and verified before correlation

Status: Accepted

## Context
Matching Terraform addresses, names or tags does not establish resource ownership or environment.
Design §20.2.5 defines Organization, Project, Repository, TerraformRoot, Environment, CloudConnection and ResourceIdentity.
Provider aliases, multi-account environments and unmanaged cloud resources break name-based assumptions.

## Decision
Store explicit mappings from repository commit and Terraform root/workspace to project, environment, AWS account(s), region(s) and cloud connection.
Verify mappings before enabling CORRELATED analysis; keep Terraform address separate from physical resource identity.
Block correlated claims and mark coverage UNKNOWN or NOT_ASSESSED when mapping is missing or ambiguous.

## Consequences
Source-static analysis may still run on unmapped repositories.
Drift candidates are grounded in verified scope rather than name similarity.
Multi-account Organizations onboarding stays deferred until the control model is validated (§20.7).
