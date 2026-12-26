#!/usr/bin/env bash
# Run four of the eight tenancy shards at once, each on its own Postgres container.
# Usage: run-tenancy-shards.sh JOB PYTEST_COMMAND...   (JOB is 1 or 2)
set -euo pipefail

case "$1" in
  1) first=1 ;;
  2) first=5 ;;
  *) echo "Unknown tenancy job: $1" >&2; exit 1 ;;
esac
shift
pids=()
for offset in 0 1 2 3; do
  AIW_TENANCY_TEST_ADMIN_URL="postgresql+psycopg://aiw:aiw@127.0.0.1:$((5432 + offset))/aiw_ci" \
    "$@" --ci-shard "$((first + offset))/8" > "$RUNNER_TEMP/tenancy-$offset.log" 2>&1 &
  pids+=("$!")
done
failed=0
for offset in 0 1 2 3; do
  code=0
  wait "${pids[$offset]}" || code=$?
  echo "Tenancy shard $((first + offset))/8: exit $code"
  cat "$RUNNER_TEMP/tenancy-$offset.log"
  if [ "$code" != 0 ]; then failed=1; fi
done
exit "$failed"
