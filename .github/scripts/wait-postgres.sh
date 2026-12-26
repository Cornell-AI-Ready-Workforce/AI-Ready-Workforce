#!/usr/bin/env bash
# Wait for the background start-postgres.sh and fail when it failed or did not finish.
set -euo pipefail

exit_code="$RUNNER_TEMP/postgres-exit-code"
for attempt in {1..180}; do
  if [ -s "$exit_code" ]; then
    cat "$RUNNER_TEMP/postgres.log"
    exit "$(cat "$exit_code")"
  fi
  sleep 1
done
cat "$RUNNER_TEMP/postgres.log"
echo 'Postgres did not start after 180 seconds' >&2
exit 1
