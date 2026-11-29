#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
API_DIR="$ROOT_DIR/apps/api"
APP_DIR="$ROOT_DIR/apps/app"
cd "$ROOT_DIR"

# Keep every child in the runner's group so its SIGKILL reaches all descendants.
STACK_PGID="$(ps -o pgid= -p "$$" | tr -d '[:space:]')"
STACK_PIDS=""
STEP_PID=""
STOP_REQUESTED=0
STOP_SIGNAL=TERM
LOG_DIR=""
descendants() {
  local child
  for child in $(pgrep -P "$1" || true); do
    descendants "$child"
  done
  echo "$1"
}
group_children() {
  # Include grandchildren reparented after group TERM, but never our waiting make ancestors.
  ps -axo pid=,ppid=,pgid= | awk -v group="$STACK_PGID" -v leader="$$" '
    { parents[$1] = $2; groups[$1] = $3 }
    END {
      for (pid = leader; pid > 1; pid = parents[pid]) protected[pid] = 1;
      for (pid in groups) if (groups[pid] == group && !(pid in protected)) print pid;
    }'
}
cleanup() {
  local status=$?
  trap - EXIT
  trap '' INT TERM
  local pid owned_pids=""
  # Snapshot descendants before signalling parents can reparent their children.
  for pid in $STACK_PIDS $STEP_PID; do
    owned_pids="$owned_pids $(descendants "$pid")"
  done
  if ((STOP_REQUESTED)); then
    # Forward INT unchanged so make reports interruption with status 130.
    if [[ "$STACK_PGID" == "$$" ]]; then
      owned_pids="$owned_pids $(group_children)"
      kill "-$STOP_SIGNAL" -- "-$STACK_PGID" >/dev/null 2>&1 || true
    elif [[ -n "$owned_pids" ]]; then
      # A background stack can share its group with a shell and unrelated jobs.
      kill "-$STOP_SIGNAL" $owned_pids >/dev/null 2>&1 || true
    fi
  fi
  if [[ -n "$owned_pids" ]]; then
    # A failed preflight must leave make alive to report the original error.
    kill -TERM $owned_pids >/dev/null 2>&1 || true
  fi
  local deadline=$((SECONDS + 5))
  for pid in $owned_pids; do
    while kill -0 "$pid" >/dev/null 2>&1 && ((SECONDS < deadline)); do
      sleep 0.1
    done
    kill -KILL "$pid" >/dev/null 2>&1 || true
  done
  for pid in $STACK_PIDS $STEP_PID; do
    wait "$pid" >/dev/null 2>&1 || true
  done
  if [[ -n "$LOG_DIR" ]]; then
    if ((status == 0 || STOP_REQUESTED)); then
      rm -rf "$LOG_DIR"
    else
      echo "[demo-stack] Failure logs retained: $LOG_DIR" >&2
      tail -n 40 "$LOG_DIR/api.log" "$LOG_DIR/worker.log" >&2
    fi
  fi
}
trap cleanup EXIT
trap 'STOP_REQUESTED=1; STOP_SIGNAL=INT; exit 130' INT
trap 'STOP_REQUESTED=1; exit 143' TERM

run_step() {
  "$@" &
  STEP_PID=$!
  local status=0
  wait "$STEP_PID" || status=$?
  if ((status == 0)); then
    STEP_PID=""
  fi
  return "$status"
}

# Preserve caller-provided public URLs before sourcing app-local env files. The
# demo stack owns its local ports; stale .env.local URLs should not redirect it.
CALLER_AIW_API_BASE_URL="${AIW_API_BASE_URL:-}"
CALLER_AIW_APP_BASE_URL="${AIW_APP_BASE_URL:-}"
CALLER_NEXT_PUBLIC_AIW_APP_BASE_URL="${NEXT_PUBLIC_AIW_APP_BASE_URL:-}"
CALLER_AIW_DATABASE_URL="${AIW_DATABASE_URL:-}"
CALLER_AIW_DATABASE_OWNER_URL="${AIW_DATABASE_OWNER_URL:-}"
CALLER_AIW_MODEL_PROVIDER="${AIW_MODEL_PROVIDER:-}"
CALLER_AIW_JWT_SIGNING_KEYS="${AIW_JWT_SIGNING_KEYS:-}"
CALLER_AIW_JWT_SIGNING_KEYS_SECRET_ID="${AIW_JWT_SIGNING_KEYS_SECRET_ID:-}"
CALLER_AIW_SESSION_BINDING_SECRET="${AIW_SESSION_BINDING_SECRET:-}"
CALLER_AIW_DEV_ORGANIZATION_ID="${AIW_DEV_ORGANIZATION_ID:-}"
# Seeds import library bundles as the platform operator. The defaults repeat the qa_stack.sh defaults.
CALLER_AIW_PLATFORM_OPERATOR_EMAILS="${AIW_PLATFORM_OPERATOR_EMAILS:-[\"ops-qa@cornell.edu\"]}"
CALLER_AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN="${AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN:-}"
if [[ -z "${AIW_PLATFORM_OPERATOR_EMAILS:-}" ]]; then
  CALLER_AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN=cornell.edu
fi
CALLER_AIW_PLATFORM_OPERATOR_PASSWORD="${AIW_PLATFORM_OPERATOR_PASSWORD:-local-ops-qa-password}"
CALLER_AIW_GIT_SHA="${AIW_GIT_SHA:-}"
CALLER_AIW_BUILD_ID="${AIW_BUILD_ID:-}"
CALLER_AIW_RUNTIME_ROLE="${AIW_RUNTIME_ROLE:-}"
CALLER_AIW_RUNTIME_PASSWORD="${AIW_RUNTIME_PASSWORD:-}"
CALLER_AIW_OBJECT_STORAGE_BACKEND="${AIW_OBJECT_STORAGE_BACKEND:-}"
CALLER_AIW_OBJECT_STORAGE_LOCAL_ROOT="${AIW_OBJECT_STORAGE_LOCAL_ROOT:-}"
CALLER_AIW_DEV_SESSION_TOKEN_MINT="${AIW_DEV_SESSION_TOKEN_MINT:-}"

# Load local runtime env for API, worker, and frontend server actions.
if [[ -f "$API_DIR/.env.local" ]]; then
  set -a
  source "$API_DIR/.env.local"
  set +a
elif [[ -f "$API_DIR/.env" ]]; then
  set -a
  source "$API_DIR/.env"
  set +a
fi
if [[ -f "$APP_DIR/.env.local" ]]; then
  set -a
  source "$APP_DIR/.env.local"
  set +a
elif [[ -f "$APP_DIR/.env" ]]; then
  set -a
  source "$APP_DIR/.env"
  set +a
fi

API_BIND_HOST="${HOST:-127.0.0.1}"
API_PORT="${PORT:-8881}"
FRONTEND_BIND_HOST="${FRONTEND_HOST:-127.0.0.1}"
FRONTEND_PORT="${FRONTEND_PORT:-3024}"
FRONTEND_MODE="${FRONTEND_MODE:-production}"
FRONTEND_DIST_DIR="${AIW_NEXT_DIST_DIR:-next-prod-demo}"
FRONTEND_TSCONFIG_PATH="${AIW_NEXT_TSCONFIG_PATH:-}"
API_PUBLIC_HOST="${AIW_API_PUBLIC_HOST:-127.0.0.1}"
FRONTEND_PUBLIC_HOST="${AIW_FRONTEND_PUBLIC_HOST:-localhost}"

if [[ -z "$FRONTEND_TSCONFIG_PATH" ]]; then
  case "$FRONTEND_DIST_DIR" in
    .next)
      FRONTEND_TSCONFIG_PATH="tsconfig.json"
      ;;
    next-prod-demo)
      FRONTEND_TSCONFIG_PATH="tsconfig.next-prod-demo.json"
      ;;
    *)
      echo "AIW_NEXT_TSCONFIG_PATH is required when AIW_NEXT_DIST_DIR=${FRONTEND_DIST_DIR}" >&2
      exit 2
      ;;
  esac
fi

export AIW_API_BASE_URL="${CALLER_AIW_API_BASE_URL:-http://${API_PUBLIC_HOST}:${API_PORT}}"
export AIW_APP_BASE_URL="${CALLER_AIW_APP_BASE_URL:-http://${FRONTEND_PUBLIC_HOST}:${FRONTEND_PORT}}"
export NEXT_PUBLIC_AIW_APP_BASE_URL="${CALLER_NEXT_PUBLIC_AIW_APP_BASE_URL:-${AIW_APP_BASE_URL}}"
for key in AIW_RUNTIME_ROLE AIW_RUNTIME_PASSWORD AIW_DEV_SESSION_TOKEN_MINT AIW_OBJECT_STORAGE_BACKEND AIW_OBJECT_STORAGE_LOCAL_ROOT; do
  caller_key="CALLER_${key}"
  if [[ -n "${!caller_key}" ]]; then
    export "${key}=${!caller_key}"
  fi
done
if [[ -n "$CALLER_AIW_SESSION_BINDING_SECRET" ]]; then
  export AIW_SESSION_BINDING_SECRET="$CALLER_AIW_SESSION_BINDING_SECRET"
fi
if [[ -n "$CALLER_AIW_DATABASE_URL" ]]; then
  export AIW_DATABASE_URL="$CALLER_AIW_DATABASE_URL"
fi
if [[ -n "$CALLER_AIW_DATABASE_OWNER_URL" ]]; then
  export AIW_DATABASE_OWNER_URL="$CALLER_AIW_DATABASE_OWNER_URL"
fi
if [[ -n "$CALLER_AIW_MODEL_PROVIDER" ]]; then
  export AIW_MODEL_PROVIDER="$CALLER_AIW_MODEL_PROVIDER"
fi
if [[ -n "$CALLER_AIW_PLATFORM_OPERATOR_EMAILS" ]]; then
  export AIW_PLATFORM_OPERATOR_EMAILS="$CALLER_AIW_PLATFORM_OPERATOR_EMAILS"
  export AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN="$CALLER_AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN"
fi
if [[ -n "$CALLER_AIW_PLATFORM_OPERATOR_PASSWORD" ]]; then
  export AIW_PLATFORM_OPERATOR_PASSWORD="$CALLER_AIW_PLATFORM_OPERATOR_PASSWORD"
fi
if [[ -n "$CALLER_AIW_JWT_SIGNING_KEYS" ]]; then
  export AIW_JWT_SIGNING_KEYS="$CALLER_AIW_JWT_SIGNING_KEYS"
elif [[ -n "$CALLER_AIW_JWT_SIGNING_KEYS_SECRET_ID" ]]; then
  export AIW_JWT_SIGNING_KEYS_SECRET_ID="$CALLER_AIW_JWT_SIGNING_KEYS_SECRET_ID"
elif [[ -z "${AIW_JWT_SIGNING_KEYS:-}" && -z "${AIW_JWT_SIGNING_KEYS_SECRET_ID:-}" ]]; then
  DEMO_JWT_SIGNING_KEY="$(openssl rand -hex 32)"
  export AIW_JWT_SIGNING_KEYS="{\"v1\":\"${DEMO_JWT_SIGNING_KEY}\"}"
fi
if [[ -z "${SSL_CERT_FILE:-}" && -x "$ROOT_DIR/.venv/bin/python" ]]; then
  CERTIFI_CA_BUNDLE="$("$ROOT_DIR/.venv/bin/python" -m certifi 2>/dev/null || true)"
  if [[ -n "$CERTIFI_CA_BUNDLE" && -f "$CERTIFI_CA_BUNDLE" ]]; then
    export SSL_CERT_FILE="$CERTIFI_CA_BUNDLE"
  fi
fi
if [[ -z "${REQUESTS_CA_BUNDLE:-}" && -n "${SSL_CERT_FILE:-}" ]]; then
  export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"
fi
if [[ -z "${AIW_BOOTSTRAP_TOKEN:-}" && -n "${AIW_AUTH_BOOTSTRAP_TOKEN:-}" ]]; then
  export AIW_BOOTSTRAP_TOKEN="${AIW_AUTH_BOOTSTRAP_TOKEN}"
fi
export AIW_DEV_ORGANIZATION_ID="${CALLER_AIW_DEV_ORGANIZATION_ID:-${AIW_DEV_ORGANIZATION_ID:-${AIW_DEDICATED_TENANT_ID:-org_aiw-demo}}}"
export AIW_DEV_ADMIN_USER_ID="${AIW_DEV_ADMIN_USER_ID:-aiw_demo_admin}"
export AIW_DEV_CANDIDATE_USER_ID="${AIW_DEV_CANDIDATE_USER_ID:-candidate_1}"
DEMO_RUNTIME_GIT_PATHS=(apps Makefile pyproject.toml uv.lock docker-compose.yml)
LOCAL_GIT_SHA="$(git log -1 --format=%h -- "${DEMO_RUNTIME_GIT_PATHS[@]}" 2>/dev/null || git rev-parse --short HEAD 2>/dev/null || true)"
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

run_step uv run python apps/api/scripts/validate_runtime_env.py

# Refuse occupied ports before migrations or development-data cleanup.
for PORT_TO_CLEAR in "${API_PORT}" "${FRONTEND_PORT}"; do
  STALE_LISTENERS="$(lsof -tiTCP:"${PORT_TO_CLEAR}" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "$STALE_LISTENERS" ]]; then
    echo "[demo-stack] port :${PORT_TO_CLEAR} is already in use: ${STALE_LISTENERS//$'\n'/ }" >&2
    exit 1
  fi
done

run_step uv run python apps/api/scripts/guard_postgres_migration_target.py
run_step uv run python apps/api/scripts/check_audit_prev_hash_uniqueness.py
run_step bash -c 'cd "$1" && exec uv run alembic -c alembic.ini upgrade head' _ "$API_DIR"
run_step uv run python apps/api/scripts/provision_runtime_role.py
run_step uv run python apps/api/scripts/check_runtime_role.py
run_step uv run python apps/api/scripts/cleanup_dev_organizations.py --apply

: "${AIW_ASSESSMENT_TOKEN_SECRET:?AIW_ASSESSMENT_TOKEN_SECRET (64 hex) is required for invite-token derivation}"

case "$FRONTEND_MODE" in
  dev)
    FRONTEND_COMMAND=(npm run dev -- --hostname "${FRONTEND_BIND_HOST}" --port "${FRONTEND_PORT}")
    ;;
  production|prod|start)
    : "${AIW_SESSION_BINDING_SECRET:?AIW_SESSION_BINDING_SECRET is required for production frontend session bootstrap}"
    export AIW_NEXT_DIST_DIR="${FRONTEND_DIST_DIR}"
    export AIW_NEXT_TSCONFIG_PATH="${FRONTEND_TSCONFIG_PATH}"
    run_step bash -c 'cd "$1" && exec npm run build' _ "$APP_DIR"
    FRONTEND_STANDALONE_DIR="$APP_DIR/${FRONTEND_DIST_DIR}/standalone"
    FRONTEND_STANDALONE_DIST_DIR="$FRONTEND_STANDALONE_DIR/${FRONTEND_DIST_DIR}"
    rm -rf "$FRONTEND_STANDALONE_DIST_DIR/static" "$FRONTEND_STANDALONE_DIST_DIR/server" "$FRONTEND_STANDALONE_DIR/public"
    mkdir -p "$FRONTEND_STANDALONE_DIST_DIR/static" "$FRONTEND_STANDALONE_DIST_DIR/server" "$FRONTEND_STANDALONE_DIR/public"
    cp -R "$APP_DIR/${FRONTEND_DIST_DIR}/static/." "$FRONTEND_STANDALONE_DIST_DIR/static/"
    cp -R "$APP_DIR/${FRONTEND_DIST_DIR}/server/." "$FRONTEND_STANDALONE_DIST_DIR/server/"
    cp -R "$APP_DIR/public/." "$FRONTEND_STANDALONE_DIR/public/"
    test -d "$FRONTEND_STANDALONE_DIST_DIR/static/chunks"
    test -d "$FRONTEND_STANDALONE_DIST_DIR/server/chunks"
    test -f "$FRONTEND_STANDALONE_DIST_DIR/server/middleware-manifest.json"
    # Next 16 standalone tracing can omit cli files required by config-schema at runtime.
    mkdir -p "$FRONTEND_STANDALONE_DIR/node_modules/next/dist"
    rm -rf "$FRONTEND_STANDALONE_DIR/node_modules/next/dist/cli"
    cp -R "$APP_DIR/node_modules/next/dist/cli" "$FRONTEND_STANDALONE_DIR/node_modules/next/dist/cli"
    FRONTEND_COMMAND=(
      env
      NODE_ENV=production
      HOSTNAME="${FRONTEND_BIND_HOST}"
      PORT="${FRONTEND_PORT}"
      AIW_NEXT_DIST_DIR="${AIW_NEXT_DIST_DIR}"
      AIW_NEXT_TSCONFIG_PATH="${AIW_NEXT_TSCONFIG_PATH}"
      AIW_API_BASE_URL="${AIW_API_BASE_URL}"
      AIW_APP_BASE_URL="${AIW_APP_BASE_URL}"
      AIW_GIT_SHA="${AIW_GIT_SHA:-}"
      AIW_BUILD_ID="${AIW_BUILD_ID:-}"
      AIW_SESSION_BINDING_SECRET="${AIW_SESSION_BINDING_SECRET}"
      NEXT_PUBLIC_AIW_APP_BASE_URL="${NEXT_PUBLIC_AIW_APP_BASE_URL}"
      AIW_BOOTSTRAP_TOKEN="${AIW_BOOTSTRAP_TOKEN}"
      AIW_DEV_ORGANIZATION_ID="${AIW_DEV_ORGANIZATION_ID}"
      AIW_DEV_ADMIN_USER_ID="${AIW_DEV_ADMIN_USER_ID}"
      AIW_DEV_CANDIDATE_USER_ID="${AIW_DEV_CANDIDATE_USER_ID}"
      node "${FRONTEND_DIST_DIR}/standalone/server.js"
    )
    ;;
  *)
    echo "Unsupported FRONTEND_MODE=${FRONTEND_MODE}. Use dev or production." >&2
    exit 2
    ;;
esac

LOG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/aiw-demo-stack.XXXXXX")"
echo "[demo-stack] API and worker logs: ${LOG_DIR}"
STACK_STARTED_AT="$(uv run python -c 'from datetime import datetime, timezone; print(datetime.now(timezone.utc).isoformat())')"
uv run python -m uvicorn app.main:app --app-dir apps/api --host "${API_BIND_HOST}" --port "${API_PORT}" >"$LOG_DIR/api.log" 2>&1 &
API_PID=$!
STACK_PIDS="$API_PID"
(cd "$API_DIR" && exec uv run python -m app.workers.main) >"$LOG_DIR/worker.log" 2>&1 &
WORKER_PID=$!
STACK_PIDS="$STACK_PIDS $WORKER_PID"

if ! run_step uv run python apps/api/scripts/wait_worker_ready.py --started-at "$STACK_STARTED_AT"; then
  exit 1
fi
if [[ -n "${AIW_STACK_BOOTSTRAP:-}" ]]; then
  if ! run_step bash -c "$AIW_STACK_BOOTSTRAP"; then
    echo "[demo-stack] Fixture bootstrap failed; frontend was not started" >&2
    exit 1
  fi
fi
(cd "$APP_DIR" && exec "${FRONTEND_COMMAND[@]}") &
FRONTEND_PID=$!
STACK_PIDS="$STACK_PIDS $FRONTEND_PID"

# Bash 3 on macOS lacks wait -n. End the stack if any service exits.
while true; do
  for pid in $STACK_PIDS; do
    if ! kill -0 "$pid" >/dev/null 2>&1; then
      echo "[demo-stack] A service exited; stopping the stack" >&2
      exit 1
    fi
  done
  run_step sleep 1
done
