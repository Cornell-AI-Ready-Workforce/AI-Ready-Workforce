resource "aws_cloudwatch_metric_alarm" "valkey_engine_cpu" {
  alarm_name          = "${local.name_prefix}-valkey-engine-cpu"
  alarm_description   = "Valkey engine CPU above 90 percent for five minutes"
  namespace           = "AWS/ElastiCache"
  metric_name         = "EngineCPUUtilization"
  statistic           = "Average"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 90
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    CacheClusterId = tolist(aws_elasticache_replication_group.main.member_clusters)[0]
  }
}

resource "aws_cloudwatch_metric_alarm" "valkey_memory" {
  alarm_name          = "${local.name_prefix}-valkey-memory"
  alarm_description   = "Valkey memory usage above 80 percent for five minutes"
  namespace           = "AWS/ElastiCache"
  metric_name         = "DatabaseMemoryUsagePercentage"
  statistic           = "Average"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    CacheClusterId = tolist(aws_elasticache_replication_group.main.member_clusters)[0]
  }
}

resource "aws_cloudwatch_metric_alarm" "valkey_evictions" {
  alarm_name          = "${local.name_prefix}-valkey-evictions"
  alarm_description   = "Valkey evicted keys; the node is out of memory for rate-limit and cache state"
  namespace           = "AWS/ElastiCache"
  metric_name         = "Evictions"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions

  dimensions = {
    CacheClusterId = tolist(aws_elasticache_replication_group.main.member_clusters)[0]
  }
}
