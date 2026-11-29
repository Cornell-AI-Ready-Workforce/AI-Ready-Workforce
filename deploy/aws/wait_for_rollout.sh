#!/usr/bin/env bash
# Shared by the workflow and local fast lane; callers supply aws authentication.
wait_for_rollout() {
  local region="$1" cluster="$2" revisions_file="$3"
  shift 3
  local deadline=$((SECONDS + 900)) read_failures=0
  local expected requested response states state failed previous_states=""
  expected="$(jq -Rn '[inputs | split("\t") | {key: .[0], value: .[1]}] | from_entries' <"$revisions_file")" || return 1
  requested="$(jq -cn --args '$ARGS.positional' "$@")" || return 1
  jq -en --argjson expected "$expected" --argjson requested "$requested" '
    $requested | length > 0 and all(.[]; $expected[.] | type == "string" and length > 0)
  ' >/dev/null || { echo "missing expected rollout revision" >&2; return 1; }

  while :; do
    if (( SECONDS >= deadline )); then
      echo "service rollout did not complete within 900 seconds" >&2
      return 1
    fi
    if ! response="$(aws ecs describe-services --region "$region" --cluster "$cluster" --services "$@" --output json)" \
      || ! jq -e --argjson requested "$requested" '
        (.failures | length) == 0
        and ([.services[].serviceName] | sort) == ($requested | sort)
        and all(.services[]; [.deployments[] | select(.status == "PRIMARY")] | length == 1)
      ' <<<"$response" >/dev/null; then
      read_failures=$((read_failures + 1))
      # Nine 5-second sleeps preserve the previous three 15-second retry waits.
      if (( read_failures > 9 )); then
        echo "failed to read rollout state after 10 consecutive attempts" >&2
        return 1
      fi
      sleep 5
      continue
    fi
    read_failures=0
    states="$(jq -r '
      .services | sort_by(.serviceName)[] | . as $service
      | .deployments[] | select(.status == "PRIMARY")
      | "\($service.serviceName) primary=\(.id) state=\(.rolloutState) running=\($service.runningCount)/\($service.desiredCount) pending=\($service.pendingCount) revision=\(.taskDefinition)"
    ' <<<"$response")" || return 1
    while IFS= read -r state; do
      if ! grep -Fxq -- "$state" <<<"$previous_states"; then
        printf '%s %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$state"
      fi
    done <<<"$states"
    previous_states="$states"
    failed="$(jq -r --argjson expected "$expected" '
      .services[] | . as $service
      | [.deployments[] | select(.rolloutState == "FAILED"
          and (.status == "PRIMARY" or .taskDefinition == $expected[$service.serviceName]))]
      | select(length > 0)
      | (.[] | "\($service.serviceName) rollout failed: \(.rolloutStateReason // "no reason reported")"),
        ($service.events[:10][] | "\(.createdAt) \(.message)")
    ' <<<"$response")" || return 1
    if [[ -n "$failed" ]]; then
      printf '%s\n' "$failed" >&2
      return 1
    fi
    if jq -e --argjson expected "$expected" '
      all(.services[]; . as $service
        | .taskDefinition == $expected[.serviceName]
        and .runningCount == .desiredCount
        and any(.deployments[]; .status == "PRIMARY"
          and .taskDefinition == $expected[$service.serviceName]
          and .rolloutState == "COMPLETED"
          and .runningCount == .desiredCount))
    ' <<<"$response" >/dev/null; then
      jq -r '.services[] | [.serviceName, .taskDefinition, .desiredCount, .runningCount, .pendingCount, (.deployments | length)] | @tsv' <<<"$response"
      return 0
    fi
    sleep 5
  done
}
