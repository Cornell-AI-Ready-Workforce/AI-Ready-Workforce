#!/usr/bin/env bash
# Sourced by the image build step after both builds finish.
echo "::group::API image build log"
cat "$api_log"
echo "::endgroup::"
echo "::group::App image build log"
cat "$app_log"
echo "::endgroup::"

if [[ "$api_status" -ne 0 || "$app_status" -ne 0 ]]; then
  echo "image builds failed: api=$api_status app=$app_status" >&2
  exit 1
fi
echo "BUILD_DURATION_SECONDS=$(($(date +%s) - build_started_at))" \
  >>"$GITHUB_ENV"
