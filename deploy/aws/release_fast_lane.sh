#!/usr/bin/env bash
# Manual ARM fast lane — local lane (build → push → scan → render → plan → gate → register → roll → verify).
# Usage: deploy/aws/release_fast_lane.sh <stage> [<full-sha>|<signed-annotated-v-tag>]   stages: ship build push scan render plan gate register roll roll-api-worker roll-app restore reissue verify
# The register, roll, and schema one-shot stages require green CI.
# Before a roll, selected live revisions must match the render capture or this release.
# Restore uses the first prior revision in the release ledger. It stops if the capture is missing or differs from the ledger.
# Restore does not run across schema changes.
# Without a revision, build uses HEAD and later stages use CURRENT. Tags require the operator's git signature-verification setup.
# Run from the repo root so the Claude Code allow rule `Bash(deploy/aws/release_fast_lane.sh:*)` matches. Work dir: ~/.cache/aiw-release/<sha>/; current release: ~/.cache/aiw-release/CURRENT.
set -euo pipefail
if [[ "$(uname)" == Darwin && -z "${AIW_FAST_LANE_CAFFEINATED:-}" ]]; then AIW_FAST_LANE_CAFFEINATED=1 exec caffeinate -i "${BASH_SOURCE[0]}" "$@"; fi
(( $# == 1 || $# == 2 )) || { echo "usage: deploy/aws/release_fast_lane.sh <stage> [<full-sha>|<signed-annotated-v-tag>] (ship build push scan render plan gate register roll roll-api-worker roll-app restore reissue verify)" >&2; exit 2; }
STAGE="$1"
[[ "$STAGE" != ship || ( $# == 2 && "$2" =~ ^[0-9a-f]{40}$ ) ]] || { echo "ship requires a full sha" >&2; exit 2; }
aws() {
  case "$STAGE" in
    schema-one-shot-*) authmux exec --context aiw-admin -- aws "$@" ;;
    *) authmux exec -- aws "$@" ;;
  esac
}
REPO="$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"; cd "$REPO"
fast_lane_env_file="${AIW_FAST_LANE_ENV_FILE:-deploy/aws/.env}"
[[ "$fast_lane_env_file" == */* ]] || fast_lane_env_file="./$fast_lane_env_file"
if [[ -f "$fast_lane_env_file" ]]; then
  set -a
  source "$fast_lane_env_file"
  set +a
fi
if [[ ! "${AIW_AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ ]]; then
  echo "Set AIW_AWS_ACCOUNT_ID in $fast_lane_env_file to a 12-digit account ID" >&2
  exit 1
fi
if [[ "$STAGE" == schema-one-shot-* ]]; then
  one_shot="deploy/aws/one-shots/${STAGE#schema-one-shot-}.sql"
  [[ -f "$one_shot" ]] || { echo "Missing $one_shot. Restore the reviewed file before running this stage." >&2; exit 1; }
fi
if [[ "$STAGE" != gate ]]; then
  source deploy/aws/release_checks.sh
  require_aws_login "$STAGE"
fi
CURRENT="$HOME/.cache/aiw-release/CURRENT"
if (( $# == 2 )); then
  SHA="$2"
  if [[ "$2" == v* ]]; then
    tag="$2"
    [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "release tag must match vMAJOR.MINOR.PATCH; use the version prepared by release-please" >&2; exit 1; }
    [[ "$(git cat-file -t "refs/tags/$tag")" == tag ]] || { echo "release tag must be annotated: $tag" >&2; exit 1; }
    tag_name="$(git cat-file tag "refs/tags/$tag" | sed -n '1,/^$/s/^tag //p')" || { echo "cannot read tag header for $tag; check the local tag before retrying" >&2; exit 1; }
    [[ "$tag_name" == "$tag" ]] || { echo "tag name $tag_name does not match $tag; sign the tag with the requested name" >&2; exit 1; }
    git verify-tag "refs/tags/$tag" || { echo "release tag signature verification failed: $tag; configure git signing verification and the required key" >&2; exit 1; }
    SHA="$(git rev-parse --verify "refs/tags/$tag^{commit}")"
    manifest_version="$(git show "$SHA:.release-please-manifest.json" | jq -er '.["."] | select(type == "string")')" || { echo "release manifest is missing or invalid at $SHA; merge the release-please PR and tag its commit" >&2; exit 1; }
    [[ "$tag" == "v$manifest_version" ]] || { echo "release tag $tag does not match manifest version $manifest_version at $SHA; sign the tag with the version prepared by release-please" >&2; exit 1; }
    echo "release tag $tag -> $SHA"
  fi
elif [[ "$STAGE" == build ]]; then
  SHA="$(git rev-parse HEAD)"
else
  [[ -f "$CURRENT" ]] || { echo "no current release: run build first" >&2; exit 1; }
  SHA="$(<"$CURRENT")"
  [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "no current release: run build first" >&2; exit 1; }
fi
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "bad sha: $SHA" >&2; exit 1; }
echo "release ${SHA:0:12} ($STAGE)"
[[ "${AIW_FAST_LANE_PLAN_ONLY:-}" != 1 || "$STAGE" == plan ]] || { echo "plan-only mode requires the plan stage" >&2; exit 1; }
WORK="${AIW_FAST_LANE_WORK:-$HOME/.cache/aiw-release/$SHA}"; mkdir -p "$WORK"
AWS_ACCOUNT_ID="$AIW_AWS_ACCOUNT_ID"; AWS_REGION=us-east-1; CLUSTER=aiw-staging
BUILD_ID="git-$SHA"; REGISTRY="$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
API_LOCAL="aiw-api:$SHA-preauth"; APP_LOCAL="aiw-app:$SHA-preauth"
source deploy/aws/wait_for_rollout.sh
study_render_matches() {
  jq -e '
    [.containerDefinitions[] | select(.name == "api") | .environment[]] as $entries
    | all("AIW_STUDY_ENTRY_TENANT_ID", "AIW_STUDY_ENTRY_RUN_ID", "AIW_STUDY_SCORING_UNIT_SHA256";
        . as $key | (env[$key] | length) > 0
        and ([$entries[] | select(.name == $key) | .value] == [env[$key]]))
  ' "$WORK/rendered/ecs/task-definitions/api.json" >/dev/null
}
require_render() {
  local rendered requested="${AIW_SSO_ENABLED:-false}"
  [[ -f "$WORK/rendered/.complete" ]] || { echo "run render successfully before plan or register" >&2; exit 1; }
  study_render_matches || { echo "study settings differ from render; check the live route and render again" >&2; exit 1; }
  rendered="$(jq -r '[.containerDefinitions[]? | select(.name=="api") | .environment[]? | select(.name=="AIW_SSO_ENABLED") | .value][0] // "false"' "$WORK/rendered/ecs/task-definitions/api.json")" || exit 1
  [[ "$rendered" == "$requested" ]] || { echo "the render has AIW_SSO_ENABLED=$rendered but the setting is $requested; run render and plan again" >&2; exit 1; }
}
require_plan() { require_render; [[ -f "$WORK/plan.tsv" ]] || { echo "run plan first" >&2; exit 1; }; }
deployed_sha_for_report() {
  local c="$1" value resolved
  value="$(jq -r --arg c "$c" '
    [.taskDefinition.containerDefinitions[]? | select(.name==$c)] | if length==1 then .[0] else {} end
    | ([.environment[]? | select(.name=="AIW_GIT_SHA") | .value] | if length==1 then .[0] else empty end)
      // (.image | split("/")[-1] | split(":") | if length==2 then .[1] else empty end)
  ' "$WORK/prior-$c-task-definition.json" 2>/dev/null || true)"
  if [[ "$value" =~ ^[0-9a-f]{12}$|^[0-9a-f]{40}$ ]]; then
    resolved="$(git rev-parse --verify "$value^{commit}" 2>/dev/null || true)"
    [[ "$resolved" =~ ^[0-9a-f]{40}$ ]] && { printf '%s\n' "$resolved"; return; }
  fi
  printf 'unknown\n'
}
plan_release() {
  local plan_json="$WORK/plan.json" plan_err="$WORK/plan.err" status deployed_worker=""
  if python apps/api/scripts/plan_aws_release_components.py \
    --api-task-definition "$WORK/prior-api-task-definition.json" \
    --worker-task-definition "$WORK/prior-worker-task-definition.json" \
    --app-task-definition "$WORK/prior-app-task-definition.json" \
    --release-sha "$SHA" >"$plan_json" 2>"$plan_err"; then
    jq -e '
      (.deploy_api_worker | type)=="boolean"
      and (.deploy_app | type)=="boolean"
      and (.roll_app_after_api | type)=="boolean"
      and (.deployed_api_sha | test("^[0-9a-f]{40}$"))
      and (.deployed_app_sha | test("^[0-9a-f]{40}$"))
    ' "$plan_json" >/dev/null
    jq -r '.reasons[] | "plan: " + .' "$plan_json" >&2
  else
    status=$?
    if ! grep -Eq 'unable to read captured|captured (api|worker|app) |deployed API and worker|unable to resolve deployed (API/worker|app)|deployed (API/worker|app) commit .* is not an ancestor|unable to verify deployed (API/worker|app) ancestry' "$plan_err"; then
      cat "$plan_err" >&2; return "$status"
    fi
    echo "PLAN WARNING: deployed component provenance is unsafe; rolling all units" >&2
    cat "$plan_err" >&2
    deployed_worker="$(deployed_sha_for_report worker)"
    jq -n --arg api "$(deployed_sha_for_report api)" --arg app "$(deployed_sha_for_report app)" '{
      deploy_api_worker: true, deploy_app: true, roll_app_after_api: true,
      deployed_api_sha: $api, deployed_app_sha: $app,
      reasons: ["roll_app_after_api=true: unsafe deployed provenance; fail-safe full deploy"]
    }' >"$plan_json"
    jq -r '.reasons[] | "plan: " + .' "$plan_json" >&2
  fi
  if [[ -s "$WORK/env-deviations.tsv" ]]; then
    jq --rawfile deviations "$WORK/env-deviations.tsv" '
      ($deviations | split("\n") | map(split("\t")) | map(select(.[2] == "drop") | .[1])) as $drops
      | .deploy_api_worker = (.deploy_api_worker or any($drops[]; . == "api" or . == "worker"))
      | .deploy_app = (.deploy_app or any($drops[]; . == "app"))
    ' "$plan_json" >"$WORK/plan-with-deviations.json"
    mv "$WORK/plan-with-deviations.json" "$plan_json"
  fi
  jq -r --arg worker "$deployed_worker" '
    ["aiw-dedicated-api", (if .deploy_api_worker then "roll" else "skip" end), .deployed_api_sha],
    ["aiw-dedicated-worker", (if .deploy_api_worker then "roll" else "skip" end), (if $worker != "" then $worker else .deployed_api_sha end)],
    ["aiw-dedicated-app", (if .deploy_app then "roll" else "skip" end), .deployed_app_sha]
    | @tsv
  ' "$plan_json" >"$WORK/plan.tsv"
  if [[ -f "$WORK/env-deviations.tsv" ]]; then cat "$WORK/env-deviations.tsv" >>"$WORK/plan.tsv"; fi
  cat "$WORK/plan.tsv"
}

register_services() {
  local c action resp arn
  : >"$WORK/new-task-definitions.tsv"
  for c in api worker app; do
    action="$(awk -F'\t' -v s="aiw-dedicated-$c" '$1==s{print $2}' "$WORK/plan.tsv")"
    [[ "$action" == roll || "$action" == skip ]] || { echo "invalid plan for aiw-dedicated-$c" >&2; exit 1; }
    [[ "$action" == roll ]] || continue
    resp="$(aws ecs register-task-definition --region "$AWS_REGION" \
      --cli-input-json "file://$WORK/rendered/ecs/task-definitions/$c.json" --output json)"
    arn="$(jq -er --arg f "aiw-dedicated-$c" '.taskDefinition | select(.family==$f) | .taskDefinitionArn' <<<"$resp")"
    [[ "$arn" =~ ^arn:aws:ecs:${AWS_REGION}:${AWS_ACCOUNT_ID}:task-definition/aiw-dedicated-$c:[1-9][0-9]*$ ]] || {
      echo "bad arn $arn" >&2; exit 1;
    }
    printf '%s\t%s\n' "aiw-dedicated-$c" "$arn" >>"$WORK/new-task-definitions.tsv"
  done
  cat "$WORK/new-task-definitions.tsv"
  echo "register OK"
}

roll_services() {
  local s action deployed arn prior
  local -a rolled=()
  for s in "$@"; do
    action="$(awk -F'\t' -v s="$s" '$1==s{print $2}' "$WORK/plan.tsv")"
    deployed="$(awk -F'\t' -v s="$s" '$1==s{print $3}' "$WORK/plan.tsv")"
    [[ "$action" == roll || "$action" == skip ]] || { echo "invalid plan for $s" >&2; exit 1; }
    if [[ "$action" == skip ]]; then echo "$s unchanged (deployed $deployed), skipping"; continue; fi
    [[ -f "$WORK/new-task-definitions.tsv" ]] || { echo "run register first" >&2; exit 1; }
    arn="$(awk -F'\t' -v s="$s" '$1==s{print $2}' "$WORK/new-task-definitions.tsv")"
    [[ -n "$arn" ]] || { echo "missing registered task definition for $s" >&2; exit 1; }
    prior="$(awk -F'\t' -v s="$s" '$1==s{print $2}' "$WORK/prior-task-definitions.tsv")"
    # Record the attempt before ECS replies so a lost reply does not lose the prior revision.
    printf '%s\t%s\n' "$s" "$prior" >>"$WORK/mutation-ledger.tsv"
    aws ecs update-service --region "$AWS_REGION" --cluster "$CLUSTER" --service "$s" --task-definition "$arn" --output json >/dev/null
    echo "updated $s -> $arn"
    rolled+=("$s")
  done
  if ((${#rolled[@]})); then
    wait_for_rollout "$AWS_REGION" "$CLUSTER" "$WORK/new-task-definitions.tsv" "${rolled[@]}"
  fi
}

roll_release() {
  local roll_app_after_api
  roll_app_after_api="$(jq -er '.roll_app_after_api | if type == "boolean" then tostring else error("invalid roll_app_after_api") end' "$WORK/plan.json")"
  if [[ "$roll_app_after_api" == true ]]; then
    roll_services aiw-dedicated-api aiw-dedicated-worker
    roll_services aiw-dedicated-app
  else
    roll_services aiw-dedicated-api aiw-dedicated-worker aiw-dedicated-app
  fi
  echo "roll OK"
}

# One roll, restore or scale stage at a time on this machine. The kernel frees the lock when the calling shell ends.
take_rollout_lock() {
  mkdir -p "${CURRENT%/*}"
  exec 9>>"${CURRENT%/*}/rollout.lock"
  perl -e 'use Fcntl ":flock"; open(my $lock, ">>&=", 9) or die "cannot open the lock: $!\n"; flock($lock, LOCK_EX | LOCK_NB) or exit 1' || {
    echo "$STAGE blocked: cannot take the rollout lock. Wait until the other roll, restore or scale stage ends" >&2
    exit 1
  }
}
# ship takes the lock in its roll stage, so a long build or CI wait does not hold it.
case "$STAGE" in
roll|roll-*|restore|scale-*) take_rollout_lock;;
esac

case "$STAGE" in
ship)
  source deploy/aws/release_ship.sh
  ship_release;;
gate)
  source deploy/aws/release_checks.sh
  require_release_ci "$SHA";;
build)
  [[ "$(git rev-parse HEAD)" == "$SHA" ]] || { echo "HEAD != $SHA" >&2; exit 1; }
  [[ -z "$(git status --porcelain)" ]] || { echo "dirty tree" >&2; exit 1; }
  mkdir -p "${CURRENT%/*}"; printf '%s\n' "$SHA" >"$CURRENT"
  docker buildx build --platform linux/arm64 --load --build-arg GIT_SHA="$SHA" --build-arg BUILD_ID="$BUILD_ID" --tag "$API_LOCAL" --file apps/api/Dockerfile . >"$WORK/api-build.log" 2>&1 &
  a=$!
  docker buildx build --platform linux/arm64 --load --build-arg GIT_SHA="$SHA" --build-arg BUILD_ID="$BUILD_ID" --tag "$APP_LOCAL" --file apps/app/Dockerfile . >"$WORK/app-build.log" 2>&1 &
  b=$!
  wait $a; wait $b
  for img in "$API_LOCAL" "$APP_LOCAL"; do
    [[ "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$img")" == "$SHA" ]] || { echo "$img revision label mismatch" >&2; exit 1; }
    [[ "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' "$img")" == "$BUILD_ID" ]] || { echo "$img build label mismatch" >&2; exit 1; }
  done; echo "build OK";;
push)
  aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$REGISTRY"
  for pair in "$API_LOCAL:aiw-api" "$APP_LOCAL:aiw-app"; do
    local_img="${pair%:*}"; repo="${pair##*:}"; remote="$REGISTRY/$repo:$SHA"
    if aws ecr describe-images --region "$AWS_REGION" --repository-name "$repo" --image-ids imageTag="$SHA" --output json >/dev/null 2>"$WORK/$repo-describe.err"; then echo "$repo:$SHA already published"; else
      grep -q ImageNotFoundException "$WORK/$repo-describe.err" || { cat "$WORK/$repo-describe.err" >&2; exit 1; }
      docker tag "$local_img" "$remote"; docker push "$remote"; fi
    docker pull --platform linux/arm64 "$remote" >/dev/null
    [[ "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$remote")" == "$SHA" ]] || { echo "$remote revision mismatch" >&2; exit 1; }
  done; echo "push OK";;
scan)
  source deploy/aws/require_settled_scan.sh
  for repo in aiw-api aiw-app; do
    # scan-on-push scans the arm64 child of the OCI index; resolve it like the workflow does
    manifest="$(aws ecr batch-get-image --region "$AWS_REGION" --repository-name "$repo" --image-ids imageTag="$SHA" --accepted-media-types application/vnd.oci.image.index.v1+json application/vnd.docker.distribution.manifest.list.v2+json application/vnd.oci.image.manifest.v1+json --output json)"
    digest="$(jq -r '.images[0].imageManifest' <<<"$manifest" | jq -r '(.manifests // [] | map(select(.platform.architecture=="arm64")) | .[0].digest) // empty')"
    [[ -n "$digest" ]] || digest="$(jq -r '.images[0].imageId.imageDigest' <<<"$manifest")"
    echo "$repo scan digest $digest"
    require_settled_scan "$AWS_REGION" "$AWS_ACCOUNT_ID" "$repo" "$digest" "$WORK"
  done; echo "scan OK";;
render)
  rm -f "$WORK/plan.tsv" "$WORK/plan.json" "$WORK/env-deviations.tsv" "$WORK/new-task-definitions.tsv"
  rm -rf "$WORK/rendered"
  RELEASE_TAG="$(
    git tag --points-at "$SHA" | { grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' || [[ $? == 1 ]]; } |
      while IFS= read -r tag; do
        tag_type="$(git cat-file -t "refs/tags/$tag")" || exit 1
        if [[ "$tag_type" == tag ]]; then
          printf '%s\n' "$tag"
        fi
      done
  )"
  aws ecs describe-services --region "$AWS_REGION" --cluster "$CLUSTER" --services aiw-dedicated-api aiw-dedicated-worker aiw-dedicated-app --output json >"$WORK/prior-services.json"
  jq -e '(.failures|length)==0 and (.services|length)==3' "$WORK/prior-services.json" >/dev/null
  jq -r '.services | sort_by(.serviceName)[] | [.serviceName, .taskDefinition] | @tsv' "$WORK/prior-services.json" >"$WORK/prior-task-definitions.tsv"; cat "$WORK/prior-task-definitions.tsv"
  for c in api worker app; do arn="$(awk -F'\t' -v s="aiw-dedicated-$c" '$1==s{print $2}' "$WORK/prior-task-definitions.tsv")"; aws ecs describe-task-definition --region "$AWS_REGION" --task-definition "$arn" --output json >"$WORK/prior-$c-task-definition.json"; done
  uv run --extra dev python apps/api/scripts/derive_aws_service_release_env.py --api-task-definition "$WORK/prior-api-task-definition.json" --worker-task-definition "$WORK/prior-worker-task-definition.json" --app-task-definition "$WORK/prior-app-task-definition.json" --aws-account-id "$AWS_ACCOUNT_ID" --aws-region "$AWS_REGION" --api-image "$REGISTRY/aiw-api:$SHA" --app-image "$REGISTRY/aiw-app:$SHA" --git-sha "$SHA" --build-id "$BUILD_ID" --release-tag "$RELEASE_TAG" --output "$WORK/aws-service-release.env" ${AIW_FAST_LANE_ENV_DEVIATIONS:+--env-deviations "$AIW_FAST_LANE_ENV_DEVIATIONS"} --env-deviations-report "$WORK/env-deviations.tsv"
  uv run --extra dev python apps/api/scripts/render_aws_deploy_templates.py --env-file "$WORK/aws-service-release.env" --output-dir "$WORK/rendered" --service-task-definitions-only --service-component api --service-component worker --service-component app
  for c in api worker app; do test -s "$WORK/rendered/ecs/task-definitions/$c.json"; echo "$c image: $(jq -r '.containerDefinitions[0].image' "$WORK/rendered/ecs/task-definitions/$c.json")"; done
  touch "$WORK/rendered/.complete"; echo "render OK";;
plan)
  require_render; plan_release; echo "plan OK";;
register)
  require_plan
  require_release_ci "$SHA"
  register_services;;
roll)
  require_plan
  require_release_ci "$SHA"
  assert_roll_capture aiw-dedicated-api aiw-dedicated-worker aiw-dedicated-app
  roll_release;;
roll-api-worker|roll-app)
  require_plan
  require_release_ci "$SHA"
  if [[ "$STAGE" == roll-api-worker ]]; then
    assert_roll_capture aiw-dedicated-api aiw-dedicated-worker
    roll_services aiw-dedicated-api aiw-dedicated-worker
  else
    assert_roll_capture aiw-dedicated-app
    roll_services aiw-dedicated-app
  fi
  echo "$STAGE OK";;
restore|reissue|schema-one-shot-*|scale-batch|scale-rest|scale-api-[1-9]|scale-app-[1-9]|scale-worker-[1-9])
  source deploy/aws/release_manual_stages.sh;;
verify)
  verify_release "$SHA" "$WORK/plan.json";;
*) echo "unknown stage" >&2; exit 1;;
esac
