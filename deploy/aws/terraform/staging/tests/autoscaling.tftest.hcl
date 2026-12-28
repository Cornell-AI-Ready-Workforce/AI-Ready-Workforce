# Offline: every provider is mocked, so no AWS call and no state is possible.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
}

mock_provider "http" {}

variables {
  aws_account_id           = "123456789012"
  deployment_role_arn      = "arn:aws:iam::123456789012:role/aiw-staging-terraform-deployer"
  owner                    = "test"
  valkey_auth_token        = "synthetic-token-for-tests-only"
  dedicated_tenant_id      = "org_test"
  route53_zone_id          = "Z0123456789ABCDE"
  app_domain_name          = "staging.example.com"
  api_domain_name          = "api.staging.example.com"
  acm_certificate_arn      = "arn:aws:acm:us-east-1:123456789012:certificate/test"
  ses_identity_arn         = "arn:aws:ses:us-east-1:123456789012:identity/mail.example.com"
  alert_notification_email = "test@example.com"
  alb_ingress_cidrs        = ["203.0.113.10/32"]
}

run "off_by_default" {
  command = plan

  assert {
    condition     = length(aws_appautoscaling_target.service) == 0 && length(aws_cloudwatch_metric_alarm.worker_queue_wait_long) == 0
    error_message = "Autoscaling must stay off until it is enabled."
  }
}

run "limits_and_signals" {
  command = plan

  variables {
    service_autoscaling_enabled = true
  }

  assert {
    condition = { for name, target in aws_appautoscaling_target.service : target.resource_id => [target.min_capacity, target.max_capacity] } == {
      "service/aiw-staging/aiw-dedicated-api"    = [1, 6]
      "service/aiw-staging/aiw-dedicated-app"    = [1, 4]
      "service/aiw-staging/aiw-dedicated-worker" = [2, 4]
    }
    error_message = "The limits must match the approved table."
  }

  assert {
    condition = {
      for name, policy in aws_appautoscaling_policy.cpu :
      name => policy.target_tracking_scaling_policy_configuration[0].target_value
    } == { api = 50, app = 60 }
    error_message = "The CPU targets must match the approved table."
  }

  assert {
    condition = alltrue([
      for policy in aws_appautoscaling_policy.cpu :
      policy.target_tracking_scaling_policy_configuration[0].scale_out_cooldown < policy.target_tracking_scaling_policy_configuration[0].scale_in_cooldown
    ])
    error_message = "A service must add copies faster than it removes them."
  }

  # A rolling deploy can run each service twice. An API copy holds up to 11 connections and a worker 22.
  assert {
    condition     = 2 * (11 * local.capacity.max.api + 22 * local.capacity.max.worker) <= floor(local.rds_max_connections * 0.8)
    error_message = "The maximum counts must fit the database connection budget during a rolling deploy."
  }
}
