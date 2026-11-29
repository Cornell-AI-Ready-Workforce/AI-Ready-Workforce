variable "performance_baseline_seconds" {
  description = "Measured successful p95 seconds by operation. Empty until a verified baseline is captured."
  type        = map(number)
  default     = {}

  validation {
    condition     = alltrue([for operation, seconds in var.performance_baseline_seconds : contains([for item in local.performance_operations : item.operation], operation) && seconds > 0 && seconds <= 3600])
    error_message = "Performance baselines must name a monitored operation with positive seconds no greater than one hour."
  }
}

locals {
  performance_alarm_operations = { for item in local.performance_operations : item.operation => item }
}

resource "aws_cloudwatch_metric_alarm" "performance_latency" {
  for_each = var.performance_baseline_seconds

  alarm_name          = "${local.name_prefix}-performance-${replace(each.key, ".", "-")}-latency"
  alarm_description   = "Successful p95 exceeds 1.5 times the measured baseline; at least 20 successful samples per minute."
  comparison_operator = "GreaterThanThreshold"
  threshold           = each.value * 1.5
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions

  metric_query {
    id = "eligible"
    # Explicit zeroes prevent CloudWatch from substituting older real points.
    expression  = "IF(FILL(samples,0)>=20,FILL(latency,0),0)"
    return_data = true
  }
  metric_query {
    id          = "latency"
    return_data = false
    metric {
      namespace   = "AIW/Service"
      metric_name = "aiw.operation.duration"
      period      = 60
      stat        = "p95"
      unit        = "Seconds"
      dimensions  = { "service.name" = local.performance_alarm_operations[each.key].service, operation = each.key, outcome = "ok" }
    }
  }
  metric_query {
    id          = "samples"
    return_data = false
    metric {
      namespace   = "AIW/Service"
      metric_name = "aiw.operation.duration"
      period      = 60
      stat        = "SampleCount"
      unit        = "Seconds"
      dimensions  = { "service.name" = local.performance_alarm_operations[each.key].service, operation = each.key, outcome = "ok" }
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "performance_errors" {
  for_each = local.performance_alarm_operations

  alarm_name          = "${local.name_prefix}-performance-${replace(each.key, ".", "-")}-errors"
  alarm_description   = "Errors exceed 2 percent of completed operations; at least 20 completed samples per minute."
  comparison_operator = "GreaterThanThreshold"
  threshold           = 2
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions

  metric_query {
    id          = "eligible"
    expression  = "IF(FILL(success,0)+FILL(errors,0)>=20,100*FILL(errors,0)/(FILL(success,0)+FILL(errors,0)),0)"
    return_data = true
  }
  dynamic "metric_query" {
    for_each = { success = "ok", errors = "error" }
    content {
      id          = metric_query.key
      return_data = false
      metric {
        namespace   = "AIW/Service"
        metric_name = "aiw.operation.duration"
        period      = 60
        stat        = "SampleCount"
        unit        = "Seconds"
        dimensions  = { "service.name" = each.value.service, operation = each.key, outcome = metric_query.value }
      }
    }
  }
}

output "performance_latency_baselines_pending" {
  value = setsubtract(toset(keys(local.performance_alarm_operations)), toset(keys(var.performance_baseline_seconds)))
}
