#!/usr/bin/env bash
# Local fast-lane checks; the caller supplies the authenticated aws wrapper.
require_aws_login() {
  local identity
  case "$1" in
    schema-one-shot-*)
      identity="$(aws sts get-caller-identity --output json)" || {
        echo "Schema one-shots require --context aiw-admin (cu-aiw). Run authmux aws --context aiw-admin in a separate terminal." >&2; exit 1;
      } ;;
    login|push|scan|render|register|roll|roll-api-worker|roll-app|restore|reissue|scale-batch|scale-rest|scale-api-[1-9]|scale-app-[1-9]|scale-worker-[1-9])
      identity="$(aws sts get-caller-identity --output json)" || {
        echo "AWS authentication failed: the AWS browser login is missing or expired. Run authmux aws in a separate terminal, then run this stage again." >&2; exit 1;
      } ;;
  esac
  case "$1" in
    scale-*|schema-one-shot-open-work-read)
      if ! jq -e -s --arg expected "$AIW_AWS_ACCOUNT_ID" 'length == 1 and .[0].Account == $expected' \
          <<<"$identity" >/dev/null 2>&1; then
        echo "$1 blocked: cannot confirm the AWS account matches AIW_AWS_ACCOUNT_ID. Check the login context." >&2
        return 1
      fi ;;
  esac
}

require_release_ci() {
  local gate_json gate_sha gate_status=0 workflow runs
  gate_json="$(uv run python apps/api/scripts/release_gate_sha.py --release-sha "$1")"
  gate_sha="$(jq -er '.gate_sha' <<<"$gate_json")"
  echo "gate sha $gate_sha ($(jq -r '.reason' <<<"$gate_json"))"
  for workflow in api-ci.yml secret-scan.yml; do
    runs="$(gh run list --commit "$gate_sha" --workflow "$workflow" --event push --json conclusion,status)"
    echo "$workflow $runs"
    jq -e 'any(.[]; .status == "completed" and .conclusion == "success")' <<<"$runs" >/dev/null || gate_status=1
  done
  [[ "$gate_status" == 0 ]] || { echo "both workflows need a completed successful push run for $gate_sha" >&2; return 1; }
  echo "gate OK"
}

read_release_services() {
  local requested response
  requested="$(jq -cn --args '$ARGS.positional' "$@")" || return 1
  response="$(aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" \
    --services "$@" --output json)" || return 1
  jq -e --argjson requested "$requested" '(.failures | length) == 0
    and ([.services[].serviceName] | sort) == ($requested | sort)
    and all(.services[]; [.deployments[] | select(.status == "PRIMARY")] | length == 1)
  ' <<<"$response" >/dev/null || return 1
  printf '%s\n' "$response"
}

release_matches_revisions() {
  local expected alternate mismatches
  expected="$(jq -Rn '[inputs | split("\t") | {key: .[0], value: .[1]}] | from_entries' <"$2")" || return 1
  alternate="$(jq -Rn '[inputs | split("\t") | {key: .[0], value: .[1]}] | from_entries' <"${3:-/dev/null}")" || return 1
  mismatches="$(jq -r --argjson expected "$expected" --argjson alternate "$alternate" '
    .services[] | .taskDefinition as $revision
    | select((
        ($revision | type == "string" and length > 0)
        and ($revision == $expected[.serviceName] or $revision == $alternate[.serviceName])
      ) | not)
    | "\(.serviceName) is at \($revision // "unknown"), expected captured revision \($expected[.serviceName] // "missing")"
      + " or registered revision \($alternate[.serviceName] // "missing")"
  ' <<<"$1")" || return 1
  if [[ -n "$mismatches" ]]; then
    printf '%s\n' "$mismatches"
    return 1
  fi
}

assert_roll_capture() {
  local live registered=/dev/null
  live="$(read_release_services "$@")" || {
    echo "cannot read live service revisions; check the ECS service state before retrying" >&2; return 1;
  }
  if [[ -f "$WORK/new-task-definitions.tsv" ]]; then registered="$WORK/new-task-definitions.tsv"; fi
  if ! release_matches_revisions "$live" "$WORK/prior-task-definitions.tsv" "$registered" >&2; then
    echo "live service revisions changed after render; run render and plan again before retrying $STAGE" >&2
    return 1
  fi
}

release_schema_guard() {
  local deployed paths next_step="run the remaining stages by hand"
  if [[ "$1" == restore ]]; then next_step="restore by hand"; fi
  deployed="$(jq -er '.deployed_api_sha | select(test("^[0-9a-f]{40}$"))' "$WORK/plan.json")" || {
    echo "cannot check schema paths: deployed API sha is unknown; $next_step" >&2; return 3;
  }
  git merge-base --is-ancestor "$deployed" "$SHA" || {
    echo "cannot check schema paths: deployed API is not an ancestor; $next_step" >&2; return 3;
  }
  paths="$(git diff --name-only "$deployed" "$SHA" -- apps/api/alembic apps/api/app/models deploy/aws/one-shots)" || {
    echo "cannot read changed schema paths; $next_step" >&2; return 3;
  }
  if [[ -n "$paths" ]]; then
    printf 'schema stop: changed paths\n%s\n' "$paths" >&2
    if [[ "$1" == restore ]]; then
      echo "earlier code may not run on the new schema; restore by hand" >&2
    else
      echo "run the reviewed one-shots and remaining stages by hand; ship never runs a one-shot" >&2
    fi
    return 3
  fi
}

verify_release() {
  local plan="$2" sha version front status=0
  if [[ ! -f "${plan%/*}/rendered/.complete" || ! -f "${plan%/*}/plan.tsv" ]] \
    || ! sha="$(jq -er --arg release_sha "$1" '
    if .deploy_api_worker == true then $release_sha
    elif .deploy_api_worker == false then .deployed_api_sha
    else error("invalid API/worker selection") end
    | select(type == "string" and test("^[0-9a-f]{40}$"))
  ' "$plan")"; then
    echo "missing or invalid API release plan: run render, then plan before verify" >&2
    return 1
  fi
  if [[ -z "${AIW_API_BASE_URL:-}" ]]; then
    echo "Set AIW_API_BASE_URL in the deployment settings before verify" >&2
    return 1
  fi
  if [[ -z "${AIW_APP_BASE_URL:-}" ]]; then
    echo "Set AIW_APP_BASE_URL in the deployment settings before verify" >&2
    return 1
  fi
  if version="$(curl -fsS -- "${AIW_API_BASE_URL%/}/v1/meta/version")"; then
    printf '%s\n' "$version"
    if ! jq -e --arg sha "$sha" '.git_sha == $sha' <<<"$version" >/dev/null; then
      echo "API git_sha does not match planned sha $sha" >&2
      status=1
    fi
  else
    echo "API version endpoint could not be read" >&2
    status=1
  fi
  if ! front="$(curl -sS -o /dev/null -w '%{http_code}' -- "${AIW_APP_BASE_URL%/}/")"; then
    echo "front door request failed" >&2
    status=1
  fi
  printf 'front door %s\n' "$front"
  if [[ "$front" != 200 ]]; then
    echo "front door is not 200" >&2
    status=1
  fi
  return "$status"
}
