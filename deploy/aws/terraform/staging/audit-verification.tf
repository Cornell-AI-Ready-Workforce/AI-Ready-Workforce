resource "aws_cloudwatch_log_metric_filter" "audit_verify_success" {
  count = var.scheduled_operations_enabled ? 1 : 0

  name           = "${local.name_prefix}-audit-verify-success"
  log_group_name = aws_cloudwatch_log_group.task["operations"].name
  pattern        = "\"AIW_AUDIT_CHAIN_NIGHTLY_OK\""

  metric_transformation {
    name      = "AuditVerifySuccess"
    namespace = "AIW/Operations"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "audit_verify_missing" {
  count = var.scheduled_operations_enabled ? 1 : 0

  alarm_name          = "${local.name_prefix}-audit-verify-missing"
  alarm_description   = "Nightly audit verification did not succeed in the last 26 hours"
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  treat_missing_data  = "breaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  # Fill quiet hours so older successes outside the window cannot mask a miss.
  metric_query {
    id          = "heartbeat"
    expression  = "FILL(success, 0)"
    return_data = true
  }

  metric_query {
    id = "success"

    metric {
      namespace   = aws_cloudwatch_log_metric_filter.audit_verify_success[0].metric_transformation[0].namespace
      metric_name = aws_cloudwatch_log_metric_filter.audit_verify_success[0].metric_transformation[0].name
      period      = 3600
      stat        = "Sum"
    }
  }
}
