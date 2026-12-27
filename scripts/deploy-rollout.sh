#!/usr/bin/env bash
# Rolls out this platform's own backend image and UI bundle on a deploy host.
# Invoked by .github/workflows/deploy.yml. Never runs terraform apply or
# autonomous customer deployment (ADR-55).
set -euo pipefail

: "${DEPLOY_PATH:?DEPLOY_PATH is required}"
: "${EI_IMAGE:?EI_IMAGE is required}"
: "${EI_IMAGE_TAG:?EI_IMAGE_TAG is required}"
COMPONENTS="${COMPONENTS:-migrate,backend,ui}"

cd "$DEPLOY_PATH"

has_component() {
  local want="$1" item
  IFS=',' read -ra parts <<< "$COMPONENTS"
  for item in "${parts[@]}"; do
    if [ "$(printf '%s' "$item" | tr -d '[:space:]')" = "$want" ]; then
      return 0
    fi
  done
  return 1
}

write_image_env() {
  local image="$1" tag="$2"
  grep -v -E '^(EI_IMAGE|EI_IMAGE_TAG)=' .env > .env.next 2>/dev/null || true
  printf 'EI_IMAGE=%s\nEI_IMAGE_TAG=%s\n' "$image" "$tag" >> .env.next
  mv .env.next .env
}

PREVIOUS_TAG="$(grep '^EI_IMAGE_TAG=' .env 2>/dev/null | cut -d= -f2- || true)"
PREVIOUS_IMAGE="$(grep '^EI_IMAGE=' .env 2>/dev/null | cut -d= -f2- || true)"
UI_SWAPPED=0
ENV_UPDATED=0
CHECK_UI=0
if has_component ui; then CHECK_UI=1; fi

restore() {
  echo "Rollout failed; restoring previous artifacts" >&2
  if [ "$ENV_UPDATED" -eq 1 ] && [ -n "$PREVIOUS_TAG" ]; then
    write_image_env "${PREVIOUS_IMAGE:-$EI_IMAGE}" "$PREVIOUS_TAG"
  fi
  if [ "$UI_SWAPPED" -eq 1 ] && [ -d ui/dist.prev ]; then
    rm -rf ui/dist
    mv ui/dist.prev ui/dist
  fi
  if has_component backend || [ -n "$PREVIOUS_TAG" ]; then
    docker compose pull api worker
    docker compose up -d api worker
  fi
}

verify() {
  local attempt
  for attempt in $(seq 1 20); do
    if ! curl -fsS http://127.0.0.1:8000/health >/dev/null; then
      sleep 3
      continue
    fi
    if [ "$CHECK_UI" -eq 1 ] && ! curl -fsS -o /dev/null http://127.0.0.1:8000/ui/; then
      sleep 3
      continue
    fi
    return 0
  done
  return 1
}

if has_component ui; then
  [ -f ui-dist.tar.gz ] || { echo "ui-dist.tar.gz is missing" >&2; exit 1; }
  mkdir -p ui
  rm -rf ui/dist.next
  mkdir -p ui/dist.next
  tar -xzf ui-dist.tar.gz -C ui/dist.next
  if [ -d ui/dist ]; then
    rm -rf ui/dist.prev
    mv ui/dist ui/dist.prev
  fi
  mv ui/dist.next ui/dist
  UI_SWAPPED=1
fi

if has_component backend || has_component migrate; then
  write_image_env "$EI_IMAGE" "$EI_IMAGE_TAG"
  ENV_UPDATED=1
fi

if has_component migrate; then
  if ! docker compose run --no-deps --rm migrate; then
    restore
    exit 1
  fi
fi

if has_component backend; then
  if ! docker compose pull api worker || ! docker compose up -d api worker; then
    restore
    exit 1
  fi
fi

if ! verify; then
  restore
  exit 1
fi

echo "Rollout succeeded: $EI_IMAGE:$EI_IMAGE_TAG (components: $COMPONENTS)"
