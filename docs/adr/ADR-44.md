# ADR-44: Terraform and scanner execution runs in isolated workers with bounded resources and no unnecessary host or cloud credentials

Status: Accepted

## Context
Provider code, scanner binaries and customer repository content can attempt host, metadata or cross-tenant access.
Design §20.2.4 and §20.2.6 make isolation and no host Docker socket non-negotiable.
Dependency fetching and state/plan handling carry supply-chain and secret-leak risks.

## Decision
Run init/validate/optional plan and scanners in disposable isolated workers with pinned images, CPU/memory/disk/time limits and restricted filesystem/network.
Never mount the host Docker socket or pass long-lived host credentials; deny network by default with a restricted egress allowlist where needed.
Pin provider/module versions, verify checksums where available, and classify/redact sensitive plan and state values.

## Consequences
Worker escape and cross-tenant access are bounded by container and egress controls.
No terraform apply permission is granted to analysis workers.
Provider/module resolution failures produce controlled partial coverage, not host fallback execution.
