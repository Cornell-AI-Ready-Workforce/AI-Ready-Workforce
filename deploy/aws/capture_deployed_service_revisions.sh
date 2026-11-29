#!/usr/bin/env bash
set -euo pipefail
prior_services="$RUNNER_TEMP/prior-services.json"
prior_revisions="$RUNNER_TEMP/prior-task-definitions.tsv"

aws ecs describe-services \
  --region "$AWS_REGION" \
  --cluster aiw-staging \
  --services \
    aiw-dedicated-api \
    aiw-dedicated-worker \
    aiw-dedicated-app \
  --output json >"$prior_services"
jq -e --arg region "$AWS_REGION" --arg account "$AWS_ACCOUNT_ID" '
  (.failures | length) == 0
  and (.services | length) == 3
  and (
    [.services[].serviceName] | sort
  ) == (
    [
      "aiw-dedicated-api",
      "aiw-dedicated-worker",
      "aiw-dedicated-app"
    ] | sort
  )
  and all(
    .services[];
    .taskDefinition
    | test(
        "^arn:aws:ecs:\($region):\($account):task-definition/"
        + "aiw-dedicated-(api|worker|app):[1-9][0-9]*$"
      )
  )
' "$prior_services" >/dev/null
jq -r '
  .services
  | sort_by(.serviceName)[]
  | [.serviceName, .taskDefinition]
  | @tsv
' "$prior_services" >"$prior_revisions"

capture_task_definition() {
  local component="$1"
  local service="$2"
  local family="$3"
  local task_definition_arn
  local output="$RUNNER_TEMP/prior-${component}-task-definition.json"

  task_definition_arn="$(
    awk -F '\t' -v service="$service" \
      '$1 == service { print $2 }' "$prior_revisions"
  )"
  if [[ -z "$task_definition_arn" ]]; then
    echo "missing deployed task definition for $service" >&2
    exit 1
  fi
  aws ecs describe-task-definition \
    --region "$AWS_REGION" \
    --task-definition "$task_definition_arn" \
    --output json >"$output"
  jq -e --arg arn "$task_definition_arn" --arg family "$family" '
    .taskDefinition.taskDefinitionArn == $arn
    and .taskDefinition.family == $family
  ' "$output" >/dev/null
}

capture_task_definition api aiw-dedicated-api aiw-dedicated-api
capture_task_definition worker aiw-dedicated-worker aiw-dedicated-worker
capture_task_definition app aiw-dedicated-app aiw-dedicated-app
