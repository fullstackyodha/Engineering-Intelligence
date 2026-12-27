# Architecture Decision Records

Accepted decisions from Engineering Intelligence Architecture Design v1.3 (§20 ADR list).

| ADR | Title | Status |
| --- | --- | --- |
| [ADR-26](ADR-26.md) | AI Intelligence is a shared domain capability, not a chatbot | Accepted |
| [ADR-27](ADR-27.md) | AI output is advisory and schema-validated; it is not authoritative infrastructure evidence | Accepted |
| [ADR-28](ADR-28.md) | Context Builder provides minimal, provenance-preserving task context | Accepted |
| [ADR-29](ADR-29.md) | Model provider access goes through a gateway abstraction | Accepted |
| [ADR-30](ADR-30.md) | Policy management and policy evaluation are separate logical capabilities | Accepted |
| [ADR-31](ADR-31.md) | Approved policy versions and analysis snapshots are immutable | Accepted |
| [ADR-32](ADR-32.md) | Effective Policy Resolver is deterministic | Accepted |
| [ADR-33](ADR-33.md) | Exceptions are scoped, approved, time-bound and auditable | Accepted |
| [ADR-34](ADR-34.md) | Mandatory policy checks precede recommendation ranking | Accepted |
| [ADR-35](ADR-35.md) | Recommendations retain evidence, assumptions, impact and trade-offs | Accepted |
| [ADR-36](ADR-36.md) | Infrastructure validation is an explicit remediation stage | Accepted |
| [ADR-37](ADR-37.md) | Assessments record the exact infrastructure, policy, evaluator and model versions | Accepted |
| [ADR-38](ADR-38.md) | AI and recommendation workflows treat repository and document content as untrusted | Accepted |
| [ADR-39](ADR-39.md) | Repository input is captured as an immutable snapshot and analysis is identified by a content/configuration fingerprint | Accepted |
| [ADR-40](ADR-40.md) | Infrastructure graph edges have typed meanings and preserve their source, derivation method and confidence | Accepted |
| [ADR-41](ADR-41.md) | Unknown values, unsupported constructs and partial analysis are explicit outputs; missing evidence is not treated as a pass | Accepted |
| [ADR-42](ADR-42.md) | Terraform-declared, plan-derived and live AWS-observed facts are stored and presented as distinct evidence classes | Accepted |
| [ADR-43](ADR-43.md) | Scanner results are normalized while retaining original tool/rule identifiers and the versions used | Accepted |
| [ADR-44](ADR-44.md) | Terraform and scanner execution runs in isolated workers with bounded resources and no unnecessary host or cloud credentials | Accepted |
| [ADR-45](ADR-45.md) | Every analysis declares a mode and may make only claims supported by that mode and its recorded evidence | Accepted |
| [ADR-46](ADR-46.md) | Evidence and coverage are first-class records; unknown, unsupported, stale and permission-denied states are never treated as PASS | Accepted |
| [ADR-47](ADR-47.md) | Repository/root/environment/account/region mappings are explicit and verified before correlation | Accepted |
| [ADR-48](ADR-48.md) | Analysis and stage execution state is durable; queues are not the sole source of workflow truth | Accepted |
| [ADR-49](ADR-49.md) | Policy requirements use a typed, controlled expression model; unsupported rules cannot be activated as deterministic checks | Accepted |
| [ADR-50](ADR-50.md) | Finding identity uses a versioned fingerprint and separate occurrences, status history and exception records | Accepted |
| [ADR-51](ADR-51.md) | Material AI claims are independently checked against scoped, fresh and supporting evidence | Accepted |
| [ADR-52](ADR-52.md) | A remediation is validated only after proposed-plan inspection and post-change policy evaluation; no terraform apply | Accepted |
| [ADR-53](ADR-53.md) | Finding severity, risk priority, confidence and assessment coverage remain separate, versioned outputs | Accepted |
| [ADR-54](ADR-54.md) | Public v1 API, Angular Console and IDE-Anchored Recommendations | Accepted |
| [ADR-55](ADR-55.md) | Human-Authorized Apply and Plan-Only Pipelines | Accepted |
| [ADR-56](ADR-56.md) | Complete Local Docker Compose Demo and Production Runbook | Accepted |
| [ADR-57](ADR-57.md) | Multi-Provider LLM Gateway, Optional Adapters and Runtime Service Separation | Accepted |
| [ADR-58](ADR-58.md) | Enterprise CLI, Git-Email Org Discovery and Scoped RBAC Context | Accepted |
| [ADR-59](ADR-59.md) | PDF/DOCX Policy Document Ingestion into Private S3 and Org-Wide Document Library | Accepted |
