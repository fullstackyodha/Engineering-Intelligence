# Threat Model

Derived strictly from Engineering Intelligence Architecture Design v1.3 §20.2.6 (Establish trust boundaries and threat model).

## Assets and trust boundaries

| Trust zone / asset | Threat example | Minimum control |
| --- | --- | --- |
| Customer repository and archives | Path traversal, archive bomb, hostile scripts, prompt-injection content | Safe extraction, file limits, immutable source snapshot, content treated as untrusted data; never execute repository scripts in the API |
| Dependency sources | Compromised provider/module, unreviewed remote dependency | Pinned versions, checksum verification where available, approved mirrors/registries, restricted egress, dependency provenance |
| Terraform worker | Provider code or tool process accesses host files, metadata or other tenants | Disposable isolated worker, CPU/memory/disk/time limits, restricted filesystem and network, no host credentials and no Docker socket |
| Terraform state and plan | Sensitive attributes appear in JSON, logs or artifacts | Classify as sensitive, redact, encrypt, strict tenant-scoped access, retention/deletion controls |
| AWS connection | Credential abuse or access outside customer-approved scope | Customer-approved cross-account role, external ID for third-party access, least privilege, short-lived credentials, account/region scoping, auditable role assumption |
| AI provider and tools | Prompt injection, sensitive-data disclosure, unintended tool action | Minimal context, no credentials, provider governance, constrained tools, output verification, no arbitrary shell/cloud action |
| Platform control plane | Cross-tenant access or unauthorized policy/remediation approval | Tenant-scoped authorization on every request/job/artifact/cache, separation of duties, audit log, adversarial isolation tests |
| Object storage and queues | Guessable artifact reference or job payload reused across tenants | Tenant-scoped keys and authorization, signed short-lived access where required, queue payload validation, encrypted storage |

## Attacker capabilities and abuse cases

Model at minimum: malicious repositories, malicious dependencies, prompt injection, secret leakage, cross-tenant access, credential misuse, worker escape, provider outage and unsafe generated changes.

- Supply a hostile commit/archive with traversal paths, symlink escapes, oversized files or injected instructions in Terraform comments/READMEs.
- Publish or reference an unpinned/compromised remote provider or module; trigger provider init failure or dependency confusion.
- Embed prompt injection in repository or policy documents to alter AI output or request arbitrary tool execution.
- Induce leakage of plan/state secrets, AWS credentials or other tenant data into logs, artifacts or model context.
- Reuse artifact references, queue payloads or job identifiers across tenants; attempt unauthorized policy or remediation approval.
- Abuse a customer-approved AWS role beyond scoped accounts/regions or propose a destructive Terraform change.

## Residual risks and tests

Residual risk remains in third-party provider code, external model behavior and customer-approved AWS permissions; controls are bounded isolation, least privilege, verification and auditability rather than their elimination. Required security tests: adversarial tenant isolation tests, malicious-archive intake tests, prompt-injection fixtures, redaction/secret-leak tests, worker resource/egress limit checks and no-apply/no-destructive-plan assertions. Failure of provider or analysis stages must return controlled partial/failure states, never an implicit PASS.
