#!/usr/bin/env bash
set -euo pipefail
caller_account="$(aws sts get-caller-identity --query Account --output text)"
if [[ "$caller_account" != "$AWS_ACCOUNT_ID" ]]; then
  echo "OIDC session resolved to an unexpected AWS account" >&2
  exit 1
fi
aws ecr get-login-password --region "$AWS_REGION" \
  | docker login --username AWS --password-stdin \
      "${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
