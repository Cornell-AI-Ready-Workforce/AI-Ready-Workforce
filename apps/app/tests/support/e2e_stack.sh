#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
cd "$ROOT_DIR"
COLLECTOR_PID=""
STACK_PID=""

cleanup() {
  local status=$? pid
  trap - EXIT
  trap '' INT TERM
  for pid in "$STACK_PID" "$COLLECTOR_PID"; do
    if [[ -n "$pid" ]]; then
      kill -TERM "$pid" >/dev/null 2>&1 || true
    fi
  done
  for pid in "$STACK_PID" "$COLLECTOR_PID"; do
    if [[ -n "$pid" ]]; then
      wait "$pid" >/dev/null 2>&1 || true
    fi
  done
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for port in 4319 "${PORT:-8881}" "${FRONTEND_PORT:-3024}"; do
  if lsof -tiTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "[e2e-stack] Required port :${port} is already in use; stop that service before E2E" >&2
    exit 1
  fi
done
# Reused development output can leave Next's client/server HMR hashes apart.
# Preserve development output while its lock owner is still active.
node - "$ROOT_DIR/apps/app/.next/dev/lock" <<'NODE'
const fs = require("node:fs")
function fail(message) {
  console.error(`[e2e-stack] ${message}`)
  process.exit(1)
}
let owner
try {
  if (fs.lstatSync(process.argv[2], { throwIfNoEntry: false }) === undefined) process.exit(0)
  owner = JSON.parse(fs.readFileSync(process.argv[2], "utf8"))
} catch (error) {
  fail("Cannot read a valid Next development lock; cache preserved")
}
const { pid, port } = owner ?? {}
if (!Number.isSafeInteger(pid) || pid < 1 || !Number.isInteger(port) || port < 1 || port > 65535) {
  fail("Invalid Next development lock owner; cache preserved")
}
try {
  process.kill(pid, 0)
} catch (error) {
  if (error.code === "ESRCH") process.exit(0)
  fail("Cannot verify the Next development lock owner; cache preserved")
}
fail(`Next development server PID ${pid} is active on port ${port}; stop it before E2E`)
NODE
rm -rf "$ROOT_DIR/apps/app/.next/dev"
uv run python apps/app/tests/support/otlp_collector.py --port 4319 &
COLLECTOR_PID=$!
for ((attempt = 0; attempt < 50; attempt++)); do
  if ! kill -0 "$COLLECTOR_PID" >/dev/null 2>&1; then
    wait "$COLLECTOR_PID"
    exit 1
  fi
  if curl --fail --silent --max-time 1 http://127.0.0.1:4319/health >/dev/null; then
    bash apps/api/scripts/qa_stack.sh &
    STACK_PID=$!
    wait "$STACK_PID"
    exit 0
  fi
  sleep 0.1
done
echo "[e2e-stack] OTLP collector did not become ready" >&2
exit 1
