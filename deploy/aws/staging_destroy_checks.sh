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

# Without this, autoscaling can start tasks again while the services go to zero.
scale_service_to_zero() {
  local cluster="$1" service="$2" registered
  registered="$(assumed_aws application-autoscaling describe-scalable-targets --service-namespace ecs \
    --resource-ids "service/$cluster/$service" --query 'length(ScalableTargets)' --output text)" || return 2
  if [[ "$registered" != 0 ]]; then
    assumed_aws application-autoscaling deregister-scalable-target --service-namespace ecs \
      --scalable-dimension ecs:service:DesiredCount --resource-id "service/$cluster/$service" || return 2
  fi
  assumed_aws ecs update-service --cluster "$cluster" --service "$service" --desired-count 0 >/dev/null
}

check_database_deletion_protection() {
  local protected
  if protected="$(assumed_aws rds describe-db-instances --db-instance-identifier aiw-staging-postgres \
      --query 'DBInstances[0].DeletionProtection' --output text)" && [[ "$protected" == False ]]; then
    return 0
  fi
  echo "Cannot confirm that deletion protection is off for aiw-staging-postgres. Stopping before any changes." >&2
  echo "With approval, verify the final snapshot settings in Terraform state, turn off deletion protection," \
    "confirm aiw-staging-postgres-final is free, then run make staging-destroy." >&2
  echo "See deploy/aws/terraform/staging/README.md." >&2
  return 2
}

check_database_destroy() {
  check_database_deletion_protection || return 2
  # The S3 backend assumes the deployment role for both this read and the later destroy.
  staging_terraform init -backend-config="$1" -input=false || {
    echo "Cannot initialize Terraform to check final snapshot settings for aws_db_instance.main (aiw-staging-postgres-final)." >&2
    return 2
  }
  check_snapshot_settings
}

check_snapshot_settings() {
  # Applied state can still show protection enabled after the operator turns it off in RDS.
  # The refreshed plan must confirm the live value. Keep sensitive JSON in the pipe.
  if staging_terraform show -json "$@" | jq -e --argjson plan "$#" '
      (if $plan == 1 then .prior_state else . end)
      | [.values.root_module.resources[] | select(.address == "aws_db_instance.main") | .values]
      | length == 1 and .[0].skip_final_snapshot == false
        and .[0].final_snapshot_identifier == "aiw-staging-postgres-final"
        and ($plan == 0 or .[0].deletion_protection == false)
    ' >/dev/null; then
    return 0
  fi
  echo "Cannot confirm the final snapshot settings or deletion protection for aws_db_instance.main." >&2
  echo "Verify skip_final_snapshot=false and final_snapshot_identifier=aiw-staging-postgres-final." >&2
  echo "Restore deletion protection if teardown is deferred. See deploy/aws/terraform/staging/README.md." >&2
  return 2
}

apply_destroy_plan() (
  # Bash 3.2 drops function locals before the EXIT trap on failure. The subshell scopes plan.
  umask 077
  # Terraform runs in another directory, so the path must be absolute.
  temporary="$(cd "${TMPDIR:-/tmp}" && pwd)" || exit 2
  plan="$(mktemp "$temporary/aiw-destroy.XXXXXXXX")" || exit 2
  trap 'rm -f "$plan"' EXIT
  staging_terraform plan -destroy -input=false -out="$plan" "$@" || exit 2
  check_snapshot_settings "$plan" || exit 2
  printf 'Do you really want to destroy these resources?\n  Only "yes" will be accepted to approve.\n\n  Enter a value: ' >&2
  if ! IFS= read -r approval || [[ "$approval" != yes ]]; then
    echo "Destroy cancelled." >&2
    exit 2
  fi
  staging_terraform apply "$plan"
)
