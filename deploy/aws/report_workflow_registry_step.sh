#!/usr/bin/env bash

phase="$1"
api_status=0
app_status=0
if [[ -n "$api_pid" ]]; then
  wait "$api_pid" || api_status=$?
  echo "::group::API image $phase log"
  sed "s/$AWS_ACCOUNT_ID/[redacted]/g" "$api_log"
  echo "::endgroup::"
fi
if [[ -n "$app_pid" ]]; then
  wait "$app_pid" || app_status=$?
  echo "::group::App image $phase log"
  sed "s/$AWS_ACCOUNT_ID/[redacted]/g" "$app_log"
  echo "::endgroup::"
fi
if [[ "$api_status" -ne 0 || "$app_status" -ne 0 ]]; then
  echo "image $phase failed: api=$api_status app=$app_status" >&2
  exit 1
fi
