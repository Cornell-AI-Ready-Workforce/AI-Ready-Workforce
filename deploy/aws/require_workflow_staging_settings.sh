#!/usr/bin/env bash
set -euo pipefail

if [[ ! "${AWS_ACCOUNT_ID:-}" =~ ^[0-9]{12}$ ]]; then
  echo "Set the staging secret AWS_ACCOUNT_ID to a 12-digit account ID" >&2
  exit 1
fi

for setting in \
  AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN \
  AIW_OPEN_ENTRY_ORG_SLUG \
  AIW_LEGACY_DOCUMENT_ACCENT \
  AIW_STUDY_ENTRY_RUN_ID \
  AIW_STUDY_SCORING_UNIT_SHA256 \
  AIW_STUDY_ENTRY_TENANT_ID \
  AIW_STUDY_COMPLETION_REDIRECT_URL \
  AIW_STUDY_COMPLETION_CODE; do
  value="${!setting-}"
  if [[ -z "${value//[[:space:]]/}" ]]; then
    echo "Set the staging setting $setting" >&2
    exit 1
  fi
done
