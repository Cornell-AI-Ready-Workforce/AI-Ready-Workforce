#!/usr/bin/env bash
set -euo pipefail

expected_count="$1"
if [[ "$DEPLOY_API_WORKER" == "true" ]]; then
  test -s "$RUNNER_TEMP/rendered/ecs/task-definitions/api.json"
  test -s "$RUNNER_TEMP/rendered/ecs/task-definitions/worker.json"
fi
if [[ "$DEPLOY_APP" == "true" ]]; then
  test -s "$RUNNER_TEMP/rendered/ecs/task-definitions/app.json"
fi
test "$(
  find "$RUNNER_TEMP/rendered/ecs/task-definitions" \
    -type f -name '*.json' | wc -l | tr -d ' '
)" -eq "$expected_count"
