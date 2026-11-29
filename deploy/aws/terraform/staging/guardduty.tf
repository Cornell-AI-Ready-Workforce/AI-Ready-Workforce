resource "aws_guardduty_detector" "main" {
  enable                       = true
  finding_publishing_frequency = "FIFTEEN_MINUTES"

  tags = {
    Name = "${local.name_prefix}-guardduty"
  }
}

resource "aws_guardduty_detector_feature" "main" {
  # Foundational sources plus RDS login monitoring only; the rest has no target
  # here or costs more than it protects at pilot scale.
  # AWS reports RDS_DATA_RISK (DISABLED) on RDS_LOGIN_EVENTS; the provider
  # cannot declare it yet (hashicorp/terraform-provider-aws#50445), so plan
  # shows a harmless in-place update for that feature.
  for_each = {
    RDS_LOGIN_EVENTS       = "ENABLED"
    S3_DATA_EVENTS         = "DISABLED"
    EKS_AUDIT_LOGS         = "DISABLED"
    EBS_MALWARE_PROTECTION = "DISABLED"
    LAMBDA_NETWORK_LOGS    = "DISABLED"
    RUNTIME_MONITORING     = "DISABLED"
  }

  detector_id = aws_guardduty_detector.main.id
  name        = each.key
  status      = each.value

  # GuardDuty reports the agent-management sub-features on RUNTIME_MONITORING;
  # declaring them keeps the plan clean.
  dynamic "additional_configuration" {
    for_each = each.key == "RUNTIME_MONITORING" ? ["EC2_AGENT_MANAGEMENT", "ECS_FARGATE_AGENT_MANAGEMENT", "EKS_ADDON_MANAGEMENT"] : []
    content {
      name   = additional_configuration.value
      status = each.value
    }
  }
}

resource "aws_cloudwatch_event_rule" "guardduty_findings" {
  name = "aiw-staging-guardduty-findings"

  event_pattern = jsonencode({
    source      = ["aws.guardduty"]
    detail-type = ["GuardDuty Finding"]
    detail = {
      severity = [{ numeric = [">=", 4] }]
    }
  })
}

resource "aws_cloudwatch_event_target" "guardduty_findings" {
  rule      = aws_cloudwatch_event_rule.guardduty_findings.name
  target_id = "aiw-staging-guardduty-alerts"
  arn       = aws_sns_topic.staging_alerts.arn

  input_transformer {
    input_paths = {
      severity = "$.detail.severity"
      type     = "$.detail.type"
      title    = "$.detail.title"
      account  = "$.account"
      region   = "$.region"
    }
    input_template = "\"GuardDuty severity <severity>: <type> - <title>; account <account>; region <region>\""
  }

  depends_on = [aws_sns_topic_policy.staging_alerts]
}
