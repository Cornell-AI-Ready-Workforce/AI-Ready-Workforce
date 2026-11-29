#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
API_DIR="$ROOT_DIR/apps/api"
cd "$ROOT_DIR"

CALLER_AIW_GIT_SHA="${AIW_GIT_SHA:-}"
CALLER_AIW_BUILD_ID="${AIW_BUILD_ID:-}"

# Load local runtime env when launching worker directly.
if [[ -f "$API_DIR/.env.local" ]]; then
  set -a
  source "$API_DIR/.env.local"
  set +a
elif [[ -f "$API_DIR/.env" ]]; then
  set -a
  source "$API_DIR/.env"
  set +a
fi

LOCAL_GIT_SHA="$(git rev-parse --short HEAD 2>/dev/null || true)"
if [[ -n "$CALLER_AIW_GIT_SHA" ]]; then
  export AIW_GIT_SHA="$CALLER_AIW_GIT_SHA"
elif [[ -n "$LOCAL_GIT_SHA" ]]; then
  export AIW_GIT_SHA="${LOCAL_GIT_SHA}"
fi
if [[ -n "$CALLER_AIW_BUILD_ID" ]]; then
  export AIW_BUILD_ID="$CALLER_AIW_BUILD_ID"
elif [[ -n "$CALLER_AIW_GIT_SHA" ]]; then
  export AIW_BUILD_ID="$CALLER_AIW_GIT_SHA"
elif [[ -n "$LOCAL_GIT_SHA" ]]; then
  export AIW_BUILD_ID="${LOCAL_GIT_SHA}"
fi

uv run python apps/api/scripts/validate_runtime_env.py
uv run python apps/api/scripts/guard_postgres_migration_target.py
uv run python apps/api/scripts/check_runtime_role.py
exec /bin/zsh -lc "cd \"$API_DIR\" && uv run python -m app.workers.main"
