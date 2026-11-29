#!/usr/bin/env bash
# Sourced only by ship; single-stage behavior stays in release_fast_lane.sh.
ship_command() { bash "$REPO/deploy/aws/release_fast_lane.sh" "$1" "$SHA"; }

ship_log() {
  local stage="$1" status tee_status
  shift
  echo "ship: starting $stage"
  printf '%s start %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$stage" | tee -a "$WORK/logs/$stage.log"
  set +e
  ( set -e; "$@" ) 2>&1 | tee -a "$WORK/logs/$stage.log"
  local -a statuses=("${PIPESTATUS[@]}")
  status="${statuses[0]}"; tee_status="${statuses[1]}"
  set -e
  (( tee_status == 0 )) || status="$tee_status"
  printf '%s end %s exit=%s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$stage" "$status" | tee -a "$WORK/logs/$stage.log"
  if (( status != 0 )); then
    echo "ship: $stage failed (exit $status)" >&2
    exit "$status"
  fi
}

ship_wait_gate() {
  local deadline=$((SECONDS + 1500)) gate_sha="$SHA (gate sha unavailable)" remaining gate_json status
  if gate_json="$(uv run python deploy/aws/release_gate_timeout.py "$((deadline - SECONDS))" \
      uv run python apps/api/scripts/release_gate_sha.py --release-sha "$SHA")"; then
    gate_sha="$(jq -er '.gate_sha' <<<"$gate_json")"
  else
    status=$?
    if (( status != 124 )); then return "$status"; fi
    ship_gate_expired "$gate_sha"; return 124
  fi
  while (( SECONDS < deadline )); do
    remaining=$((deadline - SECONDS))
    if uv run python deploy/aws/release_gate_timeout.py "$remaining" \
        bash "$REPO/deploy/aws/release_fast_lane.sh" gate "$SHA"; then
      if (( SECONDS < deadline )); then return 0; fi
      break
    else
      status=$?
      (( status != 124 )) || break
    fi
    remaining=$((deadline - SECONDS))
    (( remaining > 0 )) || break
    sleep "$((remaining < 10 ? remaining : 10))"
  done
  ship_gate_expired "$gate_sha"
  return 124
}

ship_gate_expired() {
  echo "CI gate timeout after 25 minutes for gate sha $1; api-ci and secret-scan need successful push runs" >&2
}

ship_schema_guard() {
  local deployed paths
  deployed="$(jq -er '.deployed_api_sha | select(test("^[0-9a-f]{40}$"))' "$WORK/plan.json")" || {
    echo "cannot check schema paths: deployed API sha is unknown; run the remaining stages by hand" >&2; return 3;
  }
  git merge-base --is-ancestor "$deployed" "$SHA" || {
    echo "cannot check schema paths: deployed API is not an ancestor; run the remaining stages by hand" >&2; return 3;
  }
  paths="$(git diff --name-only "$deployed" "$SHA" -- apps/api/alembic apps/api/app/models deploy/aws/one-shots)"
  if [[ -n "$paths" ]]; then
    printf 'schema stop: changed paths\n%s\n' "$paths" >&2
    echo "run the reviewed one-shots and remaining stages by hand; ship never runs a one-shot" >&2
    return 3
  fi
}

ship_read_services() {
  require_aws_login render
  aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" \
    --services aiw-dedicated-api aiw-dedicated-worker aiw-dedicated-app --output json >"$WORK/ship-live-services.json" || return 1
  jq -e '(.failures | length) == 0
    and ([.services[].serviceName] | sort) == ["aiw-dedicated-api", "aiw-dedicated-app", "aiw-dedicated-worker"]
    and all(.services[]; [.deployments[] | select(.status == "PRIMARY")] | length == 1)
  ' "$WORK/ship-live-services.json" >/dev/null
}

ship_matches_revisions() {
  local expected
  expected="$(jq -Rn '[inputs | split("\t") | {key: .[0], value: .[1]}] | from_entries' <"$1")" || return 1
  jq -e --argjson expected "$expected" 'all(.services[]; .taskDefinition == $expected[.serviceName])' \
    "$WORK/ship-live-services.json" >/dev/null
}

ship_assert_capture() {
  ship_read_services
  if ! ship_matches_revisions "$WORK/prior-task-definitions.tsv"; then
    if ship_expected_revisions && ship_matches_revisions "$WORK/ship-expected-revisions.tsv"; then
      echo "this release is at its registered revisions; rollout is incomplete or unconfirmed; finish rollout checks and run verify" >&2
    else
      echo "live service revisions changed after render; run render and plan again before retrying ship" >&2
    fi
    return 1
  fi
}

ship_services_complete() {
  # Match wait_for_rollout's completion rule; expected revisions are checked separately.
  jq -e 'all(.services[]; . as $s
    | .runningCount == .desiredCount
    and any(.deployments[]; .status == "PRIMARY" and .taskDefinition == $s.taskDefinition
      and .rolloutState == "COMPLETED" and .runningCount == .desiredCount))
  ' "$WORK/ship-live-services.json" >/dev/null
}

ship_expected_revisions() {
  local service prior action arn
  [[ -f "$WORK/new-task-definitions.tsv" ]] || return 1
  while IFS=$'\t' read -r service prior; do
    action="$(awk -F'\t' -v s="$service" '$1==s{print $2}' "$WORK/plan.tsv")"
    case "$action" in
      roll) arn="$(awk -F'\t' -v s="$service" '$1==s{print $2}' "$WORK/new-task-definitions.tsv")" ;;
      skip) arn="$prior" ;;
      *) return 1 ;;
    esac
    [[ -n "$arn" ]] || return 1
    printf '%s\t%s\n' "$service" "$arn"
  done <"$WORK/prior-task-definitions.tsv" >"$WORK/ship-expected-revisions.tsv"
}

ship_confirm() {
  local stage="$1" img repo response service arn component manifest
  case "$stage" in
    build)
      for img in "$API_LOCAL" "$APP_LOCAL"; do
        [[ "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$img")" == "$SHA" ]] || return 1
        [[ "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' "$img")" == "$BUILD_ID" ]] || return 1
      done ;;
    push)
      require_aws_login push
      for repo in aiw-api aiw-app; do
        response="$(aws ecr describe-images --region "$AWS_REGION" --repository-name "$repo" --image-ids imageTag="$SHA" --output json)" || return 1
        jq -e --arg sha "$SHA" '.imageDetails | length == 1 and .[0].imageDigest != null
          and (.[0].imageTags | index($sha) != null)' <<<"$response" >/dev/null || return 1
      done ;;
    scan)
      # Reuse the full read-only scan gate so fresh findings cannot bypass it.
      ship_command scan ;;
    render|plan)
      [[ -f "$WORK/rendered/.complete" ]] || return 1
      manifest="$(ship_manifest "$stage")" || return 1
      [[ "$manifest" == "$(<"$WORK/done/$stage")" ]] || return 1
      if [[ "$stage" == render ]]; then
        for component in api worker app; do
          jq -e --arg c "$component" --arg suffix ":$SHA" '
            [.containerDefinitions[] | select(.name == $c)]
            | length == 1 and (.[0].image | endswith($suffix))
          ' "$WORK/rendered/ecs/task-definitions/$component.json" >/dev/null || return 1
        done
      fi ;;
    register)
      [[ -f "$WORK/new-task-definitions.tsv" ]] || return 1
      ship_expected_revisions || return 1
      ship_read_services || return 1
      ship_services_complete || return 1
      if ! ship_matches_revisions "$WORK/prior-task-definitions.tsv"; then
        ship_matches_revisions "$WORK/ship-expected-revisions.tsv" || return 1
      fi
      while IFS=$'\t' read -r service arn; do
        component="${service#aiw-dedicated-}"
        response="$(aws ecs describe-task-definition --region "$AWS_REGION" --task-definition "$arn" --output json)" || return 1
        # Task revisions are immutable; ECS adds defaults and returns tags separately.
        jq -e --arg arn "$arn" --slurpfile rendered "$WORK/rendered/ecs/task-definitions/$component.json" '
          .taskDefinition | .taskDefinitionArn == $arn and .status == "ACTIVE"
          and .family == $rendered[0].family
          and ([.containerDefinitions[] | {name, image}] | sort_by(.name))
            == ([$rendered[0].containerDefinitions[] | {name, image}] | sort_by(.name))
        ' <<<"$response" >/dev/null || return 1
      done <"$WORK/new-task-definitions.tsv" ;;
    roll)
      ship_expected_revisions && ship_read_services && ship_services_complete \
        && ship_matches_revisions "$WORK/ship-expected-revisions.tsv" ;;
    *) return 1 ;;
  esac
}

ship_manifest() {
  local declaration=none
  if [[ "$1" == render ]]; then
    if [[ -n "${AIW_FAST_LANE_ENV_DEVIATIONS:-}" ]]; then
      declaration="$(shasum "$AIW_FAST_LANE_ENV_DEVIATIONS" | awk '{print $1}')" || return 1
    fi
    printf 'release %s\ndeviations %s\n' "$SHA" "$declaration"
  fi
  # Recompute the fixed list inside WORK; never follow paths supplied by a marker.
  (
    cd "$WORK" || exit 1
    case "$1" in
      render) shasum rendered/ecs/task-definitions/{api,worker,app}.json \
        prior-task-definitions.tsv prior-{api,worker,app}-task-definition.json ;;
      plan) shasum plan.json plan.tsv ;;
    esac
  )
}

ship_stamp() {
  case "$1" in
    render|plan) ship_manifest "$1" >"$WORK/done/$1" ;;
    *) printf '%s\n' "$SHA" >"$WORK/done/$1" ;;
  esac
}

ship_stage() {
  local stage="$1"
  if [[ "$stage" == register ]] && ship_confirm roll && ship_confirm register; then
    ship_stamp register; ship_stamp roll
    echo "this release is already rolled; run verify"
    echo "ship: skipping register (confirmed)"
    return 0
  fi
  if [[ -f "$WORK/done/$stage" ]] && ship_confirm "$stage"; then
    echo "ship: skipping $stage (confirmed)"
    return 0
  fi
  # A failed recheck must never retain evidence of an earlier successful stage.
  rm -f "$WORK/done/$stage"
  case "$stage" in
    render) rm -f "$WORK/done/plan" "$WORK/done/register" "$WORK/done/roll" ;;
    plan) rm -f "$WORK/done/register" "$WORK/done/roll" ;;
    register|roll) ship_assert_capture ;;
  esac
  ship_command "$stage"
  ship_stamp "$stage"
}

ship_release() {
  mkdir -p "$WORK/logs" "$WORK/done"
  ship_log login require_aws_login login
  local stage
  for stage in build push scan render plan; do ship_log "$stage" ship_stage "$stage"; done
  ship_log schema ship_schema_guard
  ship_log gate ship_wait_gate
  for stage in register roll; do ship_log "$stage" ship_stage "$stage"; done
  ship_log verify ship_command verify
}
