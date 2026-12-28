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

# Autoscaling owns the count of a registered service. A stage moves only the limits, and autoscaling moves
# the count inside them, so a scaling activity and a stage cannot overwrite each other.
read_scaling_limits() {
  local service
  local -a resources=()
  for service in "$@"; do resources+=("service/$CLUSTER/$service"); done
  if ! scaling_limits="$(aws application-autoscaling describe-scalable-targets --region "$AWS_REGION" \
      --service-namespace ecs --scalable-dimension ecs:service:DesiredCount \
      --resource-ids "${resources[@]}" --output json)" ||
    ! jq -e '.ScalableTargets | type == "array" and all(.[]; .ResourceId | startswith("service/"))' \
      <<<"$scaling_limits" >/dev/null; then
    echo "$STAGE blocked: cannot read the autoscaling limits" >&2
    return 1
  fi
}

set_service_count() {
  local service="$1" count="$2" maximum live deadline
  if ! jq -e --arg id "service/$CLUSTER/$service" 'any(.ScalableTargets[]; .ResourceId == $id)' \
      <<<"$scaling_limits" >/dev/null; then
    aws ecs update-service --region "$AWS_REGION" --cluster "$CLUSTER" \
      --service "$service" --desired-count "$count" --output json >/dev/null
    return
  fi
  # A count below rest is a hold for maintenance, so nothing may add a copy.
  maximum="$(jq -er --arg name "${service#aiw-dedicated-}" --argjson count "$count" '
    if $count < .rest[$name] then $count else [$count, .max[$name]] | max end
  ' deploy/aws/capacity.json)" || { echo "invalid limits for $service in capacity.json" >&2; return 1; }
  aws application-autoscaling register-scalable-target --region "$AWS_REGION" --service-namespace ecs \
    --scalable-dimension ecs:service:DesiredCount --resource-id "service/$CLUSTER/$service" \
    --min-capacity "$count" --max-capacity "$maximum" --output json >/dev/null || return 1
  echo "$service autoscaling limits: $count to $maximum"
  deadline=$((SECONDS + 300))
  until live="$(aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" --services "$service" --output json)" &&
    jq -e --argjson minimum "$count" --argjson maximum "$maximum" \
      '.services[0].desiredCount | . >= $minimum and . <= $maximum' <<<"$live" >/dev/null; do
    if (( SECONDS >= deadline )); then
      echo "autoscaling did not move $service inside $count to $maximum in 5 minutes. The new limits stay set" >&2
      return 1
    fi
    sleep 5
  done
}

scale_one_service() {
  read_scaling_limits "$1"
  set_service_count "$1" "$2"
  aws ecs wait services-stable --region "$AWS_REGION" --cluster "$CLUSTER" --services "$1"
  aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" --services "$1" --output json |
    jq -r '.services[0] | "\(.serviceName) desired=\(.desiredCount) running=\(.runningCount)"'
  echo "$STAGE OK"
}

# The caller reads the checked service data from stable_services.
require_stable_services() {
  local live
  live="$(read_release_services "$@")" || { echo "cannot check ECS service stability" >&2; return 1; }
  jq -e 'all(.services[];
    (.deployments | length) == 1 and .pendingCount == 0
    and (.desiredCount | type) == "number" and .runningCount == .desiredCount
    and (.taskDefinition | type == "string" and length > 0)
  )' <<<"$live" >/dev/null || {
    echo "$STAGE blocked: ECS services are not stable. Wait for the deployment or scaling activity to finish." >&2
    return 1
  }
  stable_services="$live"
}

scale_services() {
  local sizes database_class maximum connections component count live
  local updated="" status stable_services before
  local -a services=(aiw-dedicated-worker aiw-dedicated-api aiw-dedicated-app)
  sizes="$(jq -ce --arg size "${STAGE#scale-}" '
    .[$size] | select(all(.worker, .api, .app; type == "number" and . > 0 and . == floor))
  ' deploy/aws/capacity.json)" || { echo "invalid $STAGE counts in capacity.json" >&2; return 1; }

  require_stable_services "${services[@]}" || return 1
  before="$stable_services"
  read_scaling_limits "${services[@]}" || return 1

  if [[ "$STAGE" == scale-batch ]]; then
    database_class="$(aws rds describe-db-instances --region "$AWS_REGION" \
      --db-instance-identifier aiw-staging-postgres --query 'DBInstances[0].DBInstanceClass' --output text)" || {
      echo "cannot read the staging database class" >&2
      return 1
    }
    # Nominal PostgreSQL limit = floor(listed memory in bytes / 9531392). RDS reserves some memory.
    case "$database_class" in
      db.t4g.medium) maximum=450 ;;
      db.t4g.large) maximum=901 ;;
      *) echo "no nominal connection limit for $database_class" >&2; return 1 ;;
    esac
    connections="$(jq -r '11 * .api + 22 * .worker' <<<"$sizes")"
    if (( connections * 100 > maximum * 80 )); then
      echo "$database_class: $connections possible connections exceed 80% of $maximum nominal connections" >&2
      return 1
    fi
  else
    # The reviewed migrations task uses the admin context and the release CI gate.
    deploy/aws/release_fast_lane.sh schema-one-shot-open-work-read "$SHA" || {
      echo "scale-rest blocked: the open-work check did not pass or did not run." \
        "Inspect the migrations task and its logs." >&2
      return 1
    }
    require_stable_services "${services[@]}" || return 1
  fi

  for component in "${services[@]}"; do
    count="$(jq -r --arg name "${component#aiw-dedicated-}" '.[$name]' <<<"$sizes")"
    require_stable_services "$component" && set_service_count "$component" "$count" || {
      status=$?
      echo "$STAGE failed to update $component. Services already updated: ${updated:-none}" >&2
      return "$status"
    }
    updated="${updated}${updated:+ }$component"
  done
  aws ecs wait services-stable --region "$AWS_REGION" --cluster "$CLUSTER" --services "${services[@]}" || {
    echo "ECS stability wait failed. Services already updated: $updated" >&2
    return 1
  }
  live="$(read_release_services "${services[@]}")" || { echo "cannot verify ECS service counts" >&2; return 1; }
  jq -r '.services[] | "\(.serviceName) desired=\(.desiredCount) running=\(.runningCount)"' <<<"$live"
  # The lock covers this machine only. A roll from elsewhere shows here as a new revision.
  jq -e --argjson before "$before" 'all(.services[]; . as $now
    | (.taskDefinition | type == "string" and length > 0) and any($before.services[]; .serviceName == $now.serviceName and .taskDefinition == $now.taskDefinition))
  ' <<<"$live" >/dev/null || {
    echo "$STAGE failed: a service revision changed during the stage. Check the rollout, then run the stage again" >&2
    return 1
  }
  # An autoscaled service can rest anywhere inside its limits.
  jq -e --argjson sizes "$sizes" --argjson limits "$scaling_limits" --slurpfile capacity deploy/aws/capacity.json \
    --arg cluster "$CLUSTER" 'all(.services[];
    (.serviceName | ltrimstr("aiw-dedicated-")) as $name
    | "service/\($cluster)/\(.serviceName)" as $id
    | (if any($limits.ScalableTargets[]; .ResourceId == $id)
       then .desiredCount >= $sizes[$name] and .desiredCount <= ([$sizes[$name], $capacity[0].max[$name]] | max)
       else .desiredCount == $sizes[$name] end)
    and .runningCount == .desiredCount
  )' <<<"$live" >/dev/null || { echo "ECS counts differ from $STAGE" >&2; return 1; }
  echo "$STAGE OK"
}

case "$STAGE" in
scale-batch|scale-rest)
  scale_services;;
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
scale-api-[1-9]|scale-app-[1-9]|scale-worker-[1-9])
  # Raise the minimum before a study, or lower one service for a one-shot. Later rolls keep the count.
  component="${STAGE#scale-}"
  scale_one_service "aiw-dedicated-${component%-*}" "${component##*-}";;
esac
