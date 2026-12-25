#!/usr/bin/env bash
# Sourced by staging-destroy. The caller verifies the account before the RDS read.
check_destroy_inputs() {
  local confirmation="$1" account="$2" role="$3" backend="$4" variables="$5"
  [[ "$confirmation" == "aiw-staging" ]] || {
    echo "Set CONFIRM_STAGING_DESTROY=aiw-staging to continue." >&2
    return 2
  }
  [[ -n "$account" ]] || { echo "Set AWS_STAGING_ACCOUNT_ID to the exact 12-digit staging account." >&2; return 2; }
  [[ -n "$role" ]] || { echo "Set AWS_STAGING_DEPLOYMENT_ROLE_ARN to the bootstrap deployment role." >&2; return 2; }
  [[ -f "$backend" ]] || { echo "Missing $backend." >&2; return 2; }
  [[ -f "$variables" ]] || { echo "Missing $variables." >&2; return 2; }
}

check_database_deletion_protection() {
  local protected
  if protected="$(assumed_aws rds describe-db-instances --db-instance-identifier aiw-staging-postgres \
      --query 'DBInstances[0].DeletionProtection' --output text)" && [[ "$protected" == False ]]; then
    return 0
  fi
  echo "Cannot confirm that deletion protection is off for aiw-staging-postgres. Stopping before any changes." >&2
  echo "With approval, turn off deletion protection, confirm aiw-staging-postgres-final is free," \
    "then run make staging-destroy." >&2
  echo "See deploy/aws/terraform/staging/README.md." >&2
  return 2
}
