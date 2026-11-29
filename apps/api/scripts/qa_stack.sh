#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$ROOT_DIR"

# Defaults repeat Makefile for standalone runners; manual DB targets need them without starting the stack.
export QA_DATABASE_CONTAINER="${QA_DATABASE_CONTAINER:-aiw-qa-postgres}"
export QA_DATABASE_PORT="${QA_DATABASE_PORT:-55433}"
export AIW_RUNTIME_ROLE="${AIW_RUNTIME_ROLE:-aiw_app}"
export AIW_RUNTIME_PASSWORD="${AIW_RUNTIME_PASSWORD:-aiw_app}"
export AIW_DATABASE_URL="${QA_DATABASE_URL:-postgresql+psycopg://${AIW_RUNTIME_ROLE}:${AIW_RUNTIME_PASSWORD}@127.0.0.1:${QA_DATABASE_PORT}/aiw}"
export AIW_DATABASE_OWNER_URL="${QA_DATABASE_OWNER_URL:-postgresql+psycopg://aiw:aiw@127.0.0.1:${QA_DATABASE_PORT}/aiw}"
export AIW_DEV_ORGANIZATION_ID="${AIW_DEV_ORGANIZATION_ID:-org_aiw-demo}"
export AIW_DEV_SESSION_TOKEN_MINT=1
export FRONTEND_MODE="${FRONTEND_MODE:-dev}"
export AIW_MODEL_PROVIDER="${AIW_MODEL_PROVIDER:-smoke}"
export AIW_OBJECT_STORAGE_BACKEND="${AIW_OBJECT_STORAGE_BACKEND:-local}"
export AIW_OBJECT_STORAGE_LOCAL_ROOT="${AIW_OBJECT_STORAGE_LOCAL_ROOT:-$ROOT_DIR/.local/object-storage}"
if [[ -z "${AIW_PLATFORM_OPERATOR_EMAILS:-}" ]]; then
  # The built-in QA operator is a fixture with its own domain.
  export AIW_PLATFORM_OPERATOR_EMAILS='["ops-qa@cornell.edu"]'
  export AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN=cornell.edu
fi
export AIW_PLATFORM_OPERATOR_PASSWORD="${AIW_PLATFORM_OPERATOR_PASSWORD:-local-ops-qa-password}"
export AIW_SESSION_BINDING_SECRET="${AIW_SESSION_BINDING_SECRET:-0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef}"
DEFAULT_QA_FAMILY_MANIFEST="examples/assessments/mint-manifests/ai-fluency-recovery-day-v3/manifest.yaml"
export AIW_QA_FAMILY_MANIFEST="${AIW_QA_FAMILY_MANIFEST:-$DEFAULT_QA_FAMILY_MANIFEST}"
export AIW_STACK_BOOTSTRAP="uv run python apps/api/scripts/qa_fixtures.py"

if [[ ! -f "$AIW_QA_FAMILY_MANIFEST" ]]; then
  printf '%s %s %s\n' \
    "[qa-stack] Missing QA family manifest: $AIW_QA_FAMILY_MANIFEST. Other pilot packs are private." \
    "Set AIW_QA_FAMILY_MANIFEST to a local manifest (default: $DEFAULT_QA_FAMILY_MANIFEST)." \
    "Public example: examples/assessments/mint-manifests/generator-smoke/manifest.yaml." >&2
  exit 1
fi

make qa-db-up
for ((attempt = 0; attempt < 60; attempt++)); do
  if docker exec "$QA_DATABASE_CONTAINER" pg_isready -U aiw -d aiw >/dev/null 2>&1; then
    # Preserve the runner's PID so SIGTERM reaches the stack's cleanup trap.
    exec bash apps/api/scripts/demo_stack.sh
  fi
  sleep 1
done
echo "[qa-stack] PostgreSQL did not become ready within 60 seconds" >&2
docker logs --tail 30 "$QA_DATABASE_CONTAINER" >&2
exit 1
