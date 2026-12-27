#!/usr/bin/env bash
# Preflight checks for the Engineering Intelligence local demo stack.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/infra"

fail() { echo "PREFLIGHT FAIL: $*" >&2; exit 1; }
pass() { echo "OK: $*"; }

command -v docker >/dev/null || fail "Docker CLI not found"
docker info >/dev/null 2>&1 || fail "Docker daemon is not running; start Docker Desktop / dockerd"
docker compose version >/dev/null 2>&1 || fail "docker compose v2 not found"

[ -f "$ROOT/ui/dist/console/browser/index.html" ] || \
  echo "NOTE: Angular bundle not built yet; run 'cd ui && npm ci && npm run build' for /ui (API + /v1/anchors still work)."

if [ "${AUTH_MODE:-trusted_headers}" = "jwt" ]; then
  [ -n "${JWT_SECRET:-}" ] || fail "JWT_SECRET is required when AUTH_MODE=jwt"
  [ -n "${JWT_ISSUER:-}" ] || fail "JWT_ISSUER is required when AUTH_MODE=jwt"
  [ -n "${JWT_AUDIENCE:-}" ] || fail "JWT_AUDIENCE is required when AUTH_MODE=jwt"
fi

if [ "${APPLY_ENABLED:-false}" != "false" ] && [ "${TERRAFORM_RUNNER:-none}" != "local" ]; then
  fail "APPLY_ENABLED=true requires explicit TERRAFORM_RUNNER=local and human approval"
fi

if [ "${RUNTIME_PROFILE:-local}" = "production" ]; then
  [ "${ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP:-false}" = "false" ] || \
    fail "ALLOW_UNVERIFIED_EMAIL_BOOTSTRAP=true is forbidden in production"
  if [ "${ENTERPRISE_RBAC_ENABLED:-false}" = "true" ]; then
    [ "${INTERACTIVE_CONTEXT_REQUIRED:-true}" = "true" ] || \
      fail "INTERACTIVE_CONTEXT_REQUIRED=true is required with ENTERPRISE_RBAC_ENABLED in production"
  fi
fi

pass "Docker daemon and Compose available"
pass "No-apply guardrail intact"
echo "Start the demo with: docker compose --profile demo up --build"
