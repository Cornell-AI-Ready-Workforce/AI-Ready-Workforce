#!/usr/bin/env bash
set -euo pipefail

build_started_at="$(date +%s)"
api_log="$RUNNER_TEMP/api-image-build.log"
app_log="$RUNNER_TEMP/app-image-build.log"

docker buildx build \
  --platform linux/arm64 \
  --load \
  --cache-from type=gha,scope=aiw-api \
  --cache-to type=gha,scope=aiw-api,mode=max,ignore-error=true \
  --build-arg GIT_SHA="$RELEASE_SHA" \
  --build-arg BUILD_ID="$BUILD_ID" \
  --tag "$API_LOCAL_IMAGE" \
  --file apps/api/Dockerfile \
  . >"$api_log" 2>&1 &
api_pid=$!

docker buildx build \
  --platform linux/arm64 \
  --load \
  --cache-from type=gha,scope=aiw-app \
  --cache-to type=gha,scope=aiw-app,mode=max,ignore-error=true \
  --build-arg GIT_SHA="$RELEASE_SHA" \
  --build-arg BUILD_ID="$BUILD_ID" \
  --tag "$APP_LOCAL_IMAGE" \
  --file apps/app/Dockerfile \
  . >"$app_log" 2>&1 &
app_pid=$!

api_status=0
app_status=0
wait "$api_pid" || api_status=$?
wait "$app_pid" || app_status=$?

source deploy/aws/report_workflow_image_build.sh
