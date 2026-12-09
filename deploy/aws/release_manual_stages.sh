#!/usr/bin/env bash
# Explicit manual stages; ship never dispatches these.
restore_services() {
  local revisions="$1" service prior
  shift
  for service in "$@"; do
    prior="$(awk -F'\t' -v s="$service" '$1==s{print $2}' "$revisions")"
    aws ecs update-service --region "$AWS_REGION" --cluster "$CLUSTER" \
      --service "$service" --task-definition "$prior" --output json >/dev/null
    echo "restoring $service -> $prior"
  done
  wait_for_rollout "$AWS_REGION" "$CLUSTER" "$revisions" "$@"
}

restore_release() {
  local ledger="$WORK/mutation-ledger.tsv" revisions="$WORK/restore-task-definitions.tsv"
  local capture="$WORK/prior-task-definitions.tsv" captured
  local registrations="$WORK/new-task-definitions.tsv" after_api live service prior registered current
  local restore_app=false
  local -a services=() pending=()
  [[ -s "$ledger" && -s "$registrations" && -s "$WORK/plan.json" ]] || {
    echo "restore needs the original mutation ledger, registrations, and plan; use the original work directory or restore by hand" >&2
    return 1
  }
  awk -F'\t' '!seen[$1]++' "$ledger" >"$revisions"
  while IFS=$'\t' read -r service prior; do
    if [[ ! "$service" =~ ^aiw-dedicated-(api|worker|app)$ ||
          ! "$prior" =~ ^arn:aws:ecs:${AWS_REGION}:${AWS_ACCOUNT_ID}:task-definition/$service:[1-9][0-9]*$ ]]; then
      echo "invalid prior revision in the mutation ledger; use the original ledger or restore by hand" >&2
      return 1
    fi
    captured=""
    if [[ -f "$capture" ]]; then
      captured="$(awk -F'\t' -v s="$service" '$1==s{print $2}' "$capture")"
    fi
    if [[ "$prior" != "$captured" ]]; then
      printf '%s ledger prior revision %s does not match captured prior revision %s; restore by hand\n' \
        "$service" "$prior" "${captured:-missing}" >&2
      return 1
    fi
    services+=("$service")
  done <"$revisions"
  release_schema_guard restore
  after_api="$(jq -er '.roll_app_after_api | if type == "boolean" then tostring else error("invalid roll_app_after_api") end' "$WORK/plan.json")" || {
    echo "cannot read rollout order; use the original plan or restore by hand" >&2; return 1;
  }

  live="$(read_release_services "${services[@]}")" || {
    echo "cannot read live service revisions; check the ECS service state before retrying restore" >&2; return 1;
  }
  while IFS=$'\t' read -r service prior; do
    registered="$(awk -F'\t' -v s="$service" '$1==s{print $2}' "$registrations")"
    [[ "$registered" =~ ^arn:aws:ecs:${AWS_REGION}:${AWS_ACCOUNT_ID}:task-definition/$service:[1-9][0-9]*$ ]] || {
      echo "missing or invalid registered revision for $service; use the original registrations or restore by hand" >&2
      return 1
    }
    current="$(jq -r --arg service "$service" '.services[] | select(.serviceName == $service) | .taskDefinition' <<<"$live")"
    if [[ "$current" == "$prior" ]]; then
      echo "$service already at prior revision $prior; skipping"
    elif [[ "$current" != "$registered" ]]; then
      echo "$service is at $current, not release revision $registered or prior revision $prior; restore by hand" >&2
      return 1
    elif [[ "$after_api" == true && "$service" == aiw-dedicated-app ]]; then
      restore_app=true
    else
      pending+=("$service")
    fi
  done <"$revisions"

  if [[ "$restore_app" == true ]]; then restore_services "$revisions" aiw-dedicated-app; fi
  if (( ${#pending[@]} )); then restore_services "$revisions" "${pending[@]}"; fi
  echo "restore OK"
}

case "$STAGE" in
restore)
  restore_release;;
reissue)
  # Register a synthetic-staff-bootstrap taskdef on the new api image and run --action reissue (token lands in Secrets Manager; never printed).
  set -a; source "${fast_lane_env_file:-deploy/aws/.env}"; set +a
  cur="$(aws ecs describe-task-definition --region "$AWS_REGION" --task-definition aiw-dedicated-synthetic-staff-bootstrap --output json)"
  jq --arg img "$REGISTRY/aiw-api:$SHA" '.taskDefinition | del(.taskDefinitionArn,.revision,.status,.requiresAttributes,.compatibilities,.registeredAt,.registeredBy,.deregisteredAt) | .tags=[{"key":"project","value":"aiw"},{"key":"environment","value":"staging"}] | .containerDefinitions[0].image=$img' <<<"$cur" >"$WORK/synthetic-staff-bootstrap.json"
  echo "prior: $(jq -r '.taskDefinition.taskDefinitionArn' <<<"$cur")  image -> $(jq -r '.containerDefinitions[0].image' "$WORK/synthetic-staff-bootstrap.json")"
  arn="$(aws ecs register-task-definition --region "$AWS_REGION" --cli-input-json "file://$WORK/synthetic-staff-bootstrap.json" --output json | jq -r '.taskDefinition.taskDefinitionArn')"; echo "registered $arn"
  cname="$(jq -r '.containerDefinitions[0].name' "$WORK/synthetic-staff-bootstrap.json")"
  task="$(aws ecs run-task --region "$AWS_REGION" --cluster "$CLUSTER" --launch-type FARGATE --task-definition "$arn" --network-configuration "awsvpcConfiguration={subnets=[$AIW_PRIVATE_SUBNET_ID_1,$AIW_PRIVATE_SUBNET_ID_2],securityGroups=[$AIW_API_SECURITY_GROUP_ID],assignPublicIp=DISABLED}" --overrides "{\"containerOverrides\":[{\"name\":\"$cname\",\"command\":[\"python\",\"apps/api/scripts/bootstrap_synthetic_staff.py\",\"--action\",\"reissue\"]}]}" --output json | jq -r '.tasks[0].taskArn')"; echo "task $task"
  aws ecs wait tasks-stopped --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$task"
  aws ecs describe-tasks --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$task" --output json | jq -r '.tasks[0] | [.lastStatus, .stopCode, (.containers[0].exitCode|tostring), (.stoppedReason // "")] | @tsv'
  aws secretsmanager get-secret-value --region "$AWS_REGION" --secret-id "$AIW_SYNTHETIC_STAFF_TOKEN_SECRET_ARN" --query SecretString --output text >"$WORK/staff.token" && chmod 600 "$WORK/staff.token" && echo "token saved to $WORK/staff.token ($(wc -c <"$WORK/staff.token") bytes)";;
schema-one-shot-*)
  require_release_ci "$SHA"
  # Reviewed one-shot: a migrations taskdef on the new api image runs apply_schema_one_shot.py <name>.sql (owner: RDS master secret). Run after register, before roll-api-worker; some run after a roll (see README).
  name="${STAGE##schema-one-shot-}"; [[ -f "deploy/aws/one-shots/$name.sql" ]] || { echo "no deploy/aws/one-shots/$name.sql" >&2; exit 1; }
  set -a; source "${fast_lane_env_file:-deploy/aws/.env}"; set +a
  cur="$(aws ecs describe-task-definition --region "$AWS_REGION" --task-definition aiw-dedicated-migrations --output json)"
  jq --arg img "$REGISTRY/aiw-api:$SHA" '.taskDefinition | del(.taskDefinitionArn,.revision,.status,.requiresAttributes,.compatibilities,.registeredAt,.registeredBy,.deregisteredAt) | .tags=[{"key":"project","value":"aiw"},{"key":"environment","value":"staging"}] | (.containerDefinitions[] | select(.name=="migrations") | .image)=$img' <<<"$cur" >"$WORK/migrations-one-shot.json"
  echo "prior: $(jq -r '.taskDefinition.taskDefinitionArn' <<<"$cur")  image -> $(jq -r '.containerDefinitions[] | select(.name=="migrations") | .image' "$WORK/migrations-one-shot.json")"
  arn="$(aws ecs register-task-definition --region "$AWS_REGION" --cli-input-json "file://$WORK/migrations-one-shot.json" --output json | jq -r '.taskDefinition.taskDefinitionArn')"; echo "registered $arn"
  task="$(aws ecs run-task --region "$AWS_REGION" --cluster "$CLUSTER" --launch-type FARGATE --task-definition "$arn" --network-configuration "awsvpcConfiguration={subnets=[$AIW_PRIVATE_SUBNET_ID_1,$AIW_PRIVATE_SUBNET_ID_2],securityGroups=[$AIW_API_SECURITY_GROUP_ID],assignPublicIp=DISABLED}" --overrides "{\"containerOverrides\":[{\"name\":\"migrations\",\"command\":[\"python\",\"apps/api/scripts/apply_schema_one_shot.py\",\"$name.sql\"]}]}" --output json | jq -r '.tasks[0].taskArn')"; echo "task $task"
  aws ecs wait tasks-stopped --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$task"
  result="$(aws ecs describe-tasks --region "$AWS_REGION" --cluster "$CLUSTER" --tasks "$task" --output json | jq -r '.tasks[0] | [.lastStatus, .stopCode, ((.containers[] | select(.name=="migrations") | .exitCode)|tostring), (.stoppedReason // "")] | @tsv')"; echo "$result"
  [[ "$(cut -f3 <<<"$result")" == 0 ]] || { echo "one-shot $name failed" >&2; exit 1; }
  echo "$STAGE OK";;
scale-worker-[1-9])
  # Manual worker capacity for a Connect batch: 4 while a batch is open, 1 between batches. Survives later rolls (roll-api-worker only swaps the task definition).
  n="${STAGE##scale-worker-}"
  aws ecs update-service --region "$AWS_REGION" --cluster "$CLUSTER" --service aiw-dedicated-worker --desired-count "$n" --output json >/dev/null
  aws ecs wait services-stable --region "$AWS_REGION" --cluster "$CLUSTER" --services aiw-dedicated-worker
  aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" --services aiw-dedicated-worker --output json | jq -r '.services[0] | "aiw-dedicated-worker desired=\(.desiredCount) running=\(.runningCount)"'
  echo "$STAGE OK";;
esac
