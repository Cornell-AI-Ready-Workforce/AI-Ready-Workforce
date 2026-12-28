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
    condition     = length(aws_iam_role_policy.api_task_sso) == 0 && aws_iam_role.api_task.name == "aiw-staging-api-task"
    error_message = "The API role must exist without the sign-on secret permission."
  }
}

run "enabled" {
  command = plan

  variables {
    sso_enabled = true
  }

  assert {
    condition     = length(aws_iam_role_policy.api_task_sso) == 1
    error_message = "The setting must add the sign-on secret permission."
  }
}
