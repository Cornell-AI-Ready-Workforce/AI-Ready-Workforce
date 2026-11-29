#!/usr/bin/env bash
# Explicit manual stages; ship never dispatches these.
case "$STAGE" in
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
