#!/usr/bin/env bash
# Local fast-lane checks; the caller supplies the authenticated aws wrapper.
require_aws_login() {
  case "$1" in
    schema-one-shot-*)
      aws sts get-caller-identity >/dev/null || {
        echo "Schema one-shots require --context aiw-admin (cu-aiw). Run authmux aws --context aiw-admin in a separate terminal." >&2; exit 1;
      } ;;
    login|push|scan|render|register|roll|roll-api-worker|roll-app|reissue|scale-worker-[1-9])
      aws sts get-caller-identity >/dev/null || {
        echo "AWS authentication failed: aiw-agent requires an unlocked Roles Anywhere Keychain and a valid device certificate. For the cu-aiw admin profile, run authmux aws --context aiw-admin in a separate terminal." >&2; exit 1;
      } ;;
  esac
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
