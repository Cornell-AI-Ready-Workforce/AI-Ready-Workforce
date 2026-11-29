# Service-health alarms for the managed data plane and the ALB. All names carry
# the aiw-staging- prefix that the bootstrap deployment role is allowed to
# manage; the job-queue and schedule-DLQ alarms keep their own names in
# scheduled-operations.tf.

locals {
  ecs_service_names = {
    api    = "aiw-dedicated-api"
    app    = "aiw-dedicated-app"
    worker = "aiw-dedicated-worker"
  }
  alarm_actions = [aws_sns_topic.staging_alerts.arn]

  # db.t4g.medium: LEAST(DBInstanceClassMemory / 9531392, 5000) with 4 GiB of
  # memory is 450 connections.
  rds_max_connections = 450
}

resource "aws_cloudwatch_metric_alarm" "rds_free_storage" {
  alarm_name          = "${local.name_prefix}-rds-free-storage"
  alarm_description   = "PostgreSQL free storage below 3 GiB; storage autoscaling stops at 100 GiB"
  namespace           = "AWS/RDS"
  metric_name         = "FreeStorageSpace"
  statistic           = "Minimum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 3 * 1024 * 1024 * 1024
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.main.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_cpu" {
  alarm_name          = "${local.name_prefix}-rds-cpu"
  alarm_description   = "PostgreSQL CPU above 90 percent for five minutes"
  namespace           = "AWS/RDS"
  metric_name         = "CPUUtilization"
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
    DBInstanceIdentifier = aws_db_instance.main.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_connections" {
  alarm_name          = "${local.name_prefix}-rds-connections"
  alarm_description   = "PostgreSQL connections above 80 percent of the db.t4g.medium maximum"
  namespace           = "AWS/RDS"
  metric_name         = "DatabaseConnections"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = floor(local.rds_max_connections * 0.8)
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.main.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "rds_freeable_memory" {
  alarm_name          = "${local.name_prefix}-rds-freeable-memory"
  alarm_description   = "PostgreSQL freeable memory below 25 percent of 4 GiB"
  namespace           = "AWS/RDS"
  metric_name         = "FreeableMemory"
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 1024 * 1024 * 1024
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "missing"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.main.identifier
  }
}

resource "aws_cloudwatch_metric_alarm" "alb_unhealthy_hosts" {
  for_each = {
    app = aws_lb_target_group.app
    api = aws_lb_target_group.api
  }

  alarm_name          = "${local.name_prefix}-alb-${each.key}-unhealthy-hosts"
  alarm_description   = "At least one ${each.key} target failing ALB health checks"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "UnHealthyHostCount"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  datapoints_to_alarm = 2
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
    TargetGroup  = each.value.arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "alb_5xx_rate" {
  alarm_name          = "${local.name_prefix}-alb-5xx-rate"
  alarm_description   = "ALB plus target 5xx responses above 5 percent of requests over five minutes"
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  metric_query {
    id          = "error_rate"
    expression  = "IF(requests > 0, 100 * (elb_5xx + target_5xx) / requests, 0)"
    label       = "5xx percent"
    return_data = true
  }

  metric_query {
    id = "requests"

    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      stat        = "Sum"
      period      = 300

      dimensions = {
        LoadBalancer = aws_lb.main.arn_suffix
      }
    }
  }

  metric_query {
    id = "elb_5xx"

    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_ELB_5XX_Count"
      stat        = "Sum"
      period      = 300

      dimensions = {
        LoadBalancer = aws_lb.main.arn_suffix
      }
    }
  }

  metric_query {
    id = "target_5xx"

    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "HTTPCode_Target_5XX_Count"
      stat        = "Sum"
      period      = 300

      dimensions = {
        LoadBalancer = aws_lb.main.arn_suffix
      }
    }
  }
}

# Per-target counts catch a failed service even when healthy traffic dilutes
# the aggregate rate. The incident's first five-minute bin had 874 API 5xxs.
resource "aws_cloudwatch_metric_alarm" "alb_target_5xx" {
  for_each = {
    app = aws_lb_target_group.app
    api = aws_lb_target_group.api
  }

  alarm_name          = "${local.name_prefix}-alb-${each.key}-target-5xx"
  alarm_description   = "At least 20 ${each.key} target 5xx responses in one minute"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_Target_5XX_Count"
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 20
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions

  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
    TargetGroup  = each.value.arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "alb_target_p95_latency" {
  for_each = {
    app = aws_lb_target_group.app
    api = aws_lb_target_group.api
  }

  alarm_name          = "${local.name_prefix}-alb-${each.key}-target-p95-latency"
  alarm_description   = "${each.key} target response p95 exceeds five seconds with at least 100 requests per minute for three consecutive minutes"
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 5
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  metric_query {
    id          = "busy_latency"
    expression  = "IF(requests >= 100, latency, 0)"
    return_data = true
  }

  metric_query {
    id = "latency"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "TargetResponseTime"
      stat        = "p95"
      period      = 60
      dimensions = {
        LoadBalancer = aws_lb.main.arn_suffix
        TargetGroup  = each.value.arn_suffix
      }
    }
  }

  metric_query {
    id = "requests"
    metric {
      namespace   = "AWS/ApplicationELB"
      metric_name = "RequestCount"
      stat        = "Sum"
      period      = 60
      dimensions = {
        LoadBalancer = aws_lb.main.arn_suffix
        TargetGroup  = each.value.arn_suffix
      }
    }
  }
}

resource "aws_cloudwatch_log_metric_filter" "api_database_failure" {
  for_each = {
    query_canceled = { pattern = "{ $.event = \"database_query_canceled\" || $.event = \"database_lock_timeout\" }", metric = "QueryCanceled" }
    pool_timeout   = { pattern = "{ $.event = \"database_pool_timeout\" }", metric = "PoolTimeout" }
  }

  name           = "${local.name_prefix}-api-${each.key}"
  log_group_name = aws_cloudwatch_log_group.task["api"].name
  pattern        = each.value.pattern

  metric_transformation {
    name          = each.value.metric
    namespace     = "AIW/Api"
    value         = "1"
    default_value = 0
    unit          = "Count"
  }
}

resource "aws_cloudwatch_metric_alarm" "api_database_failure" {
  for_each = aws_cloudwatch_log_metric_filter.api_database_failure

  alarm_name          = "${local.name_prefix}-api-${each.key}"
  alarm_description   = "At least five API ${each.value.metric_transformation[0].name} failures in one minute"
  namespace           = each.value.metric_transformation[0].namespace
  metric_name         = each.value.metric_transformation[0].name
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "job_queue_pending_age" {
  alarm_name          = "${local.name_prefix}-job-queue-pending-age"
  alarm_description   = "Oldest eligible pending or retrying job across dispatch tenants exceeds 180 seconds; workers publish every 60 seconds; missing data breaches"
  namespace           = "AIW/JobQueue"
  metric_name         = "OldestPendingAge"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 180
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_log_metric_filter" "api_request_latency" {
  name           = "${local.name_prefix}-api-request-latency"
  log_group_name = aws_cloudwatch_log_group.task["api"].name

  # Model calls, feedback chat, and synchronous CSV/ZIP/report exports are excluded.
  # Oral-response reads stay covered; only the POST waits for transcription.
  pattern = "{ $.event = \"request_completed\" && $.path != \"/v1/sessions/*/workspace/assistant/turn\" && $.path != \"/v1/sessions/*/assistant/message\" && $.path != \"/v1/sessions/*/workspace/dictation/transcribe\" && ($.method != \"POST\" || $.path != \"/v1/sessions/*/oral-responses\") && $.path != \"/v1/sessions/*/feedback-chat*\" && $.path != \"/v1/exports/*\" && $.path != \"/v1/assessment-runs/*/export.csv\" && $.path != \"/v1/assessment-runs/*/events.csv\" && $.path != \"/v1/*/research-export/jobs/*/download\" && $.path != \"/v1/operator/candidate-data.zip\" && $.path != \"/v1/operator/organizations/*/employee-uploads/*/links.csv\" && $.path != \"/v1/dry-run-metrics/sessions.csv\" }"

  metric_transformation {
    name      = "RequestLatency"
    namespace = "AIW/Api"
    value     = "$.latency_ms"
    unit      = "Milliseconds"
  }
}

resource "aws_cloudwatch_metric_alarm" "api_p99_latency" {
  alarm_name          = "${local.name_prefix}-api-p99-latency"
  alarm_description   = "API request p99 latency excluding model calls, feedback chat, and exports exceeds 5000 milliseconds for three consecutive minutes"
  namespace           = aws_cloudwatch_log_metric_filter.api_request_latency.metric_transformation[0].namespace
  metric_name         = aws_cloudwatch_log_metric_filter.api_request_latency.metric_transformation[0].name
  extended_statistic  = "p99"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 5000
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "alb_idle_timeout_504" {
  alarm_name          = "${local.name_prefix}-alb-idle-timeout-504"
  alarm_description   = "Requests that hit the 300 second ALB idle timeout"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_ELB_504_Count"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions

  dimensions = {
    LoadBalancer = aws_lb.main.arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "ecs_cpu" {
  for_each = local.ecs_service_names

  alarm_name          = "${local.name_prefix}-ecs-${each.key}-cpu"
  alarm_description   = "${each.value} CPU above 85 percent for five minutes"
  namespace           = "AWS/ECS"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    ClusterName = aws_ecs_cluster.main.name
    ServiceName = each.value
  }
}

resource "aws_cloudwatch_metric_alarm" "ecs_memory" {
  for_each = local.ecs_service_names

  alarm_name          = "${local.name_prefix}-ecs-${each.key}-memory"
  alarm_description   = "${each.value} memory above 85 percent for five minutes"
  namespace           = "AWS/ECS"
  metric_name         = "MemoryUtilization"
  statistic           = "Average"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 5
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  dimensions = {
    ClusterName = aws_ecs_cluster.main.name
    ServiceName = each.value
  }
}

# Pages when a service cannot keep its desired task count (a crash-looping or
# stopped worker included). Silent when the operator sets desired count to 0,
# because the shortfall is then 0.
resource "aws_cloudwatch_metric_alarm" "ecs_task_shortfall" {
  for_each = local.ecs_service_names

  alarm_name          = "${local.name_prefix}-ecs-${each.key}-task-shortfall"
  alarm_description   = "${each.value} running fewer tasks than desired for three consecutive minutes"
  evaluation_periods  = 3
  datapoints_to_alarm = 3
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
  ok_actions          = local.alarm_actions

  metric_query {
    id          = "shortfall"
    expression  = "desired - running"
    label       = "Desired minus running tasks"
    return_data = true
  }

  metric_query {
    id = "desired"

    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "DesiredTaskCount"
      stat        = "Maximum"
      period      = 60

      dimensions = {
        ClusterName = aws_ecs_cluster.main.name
        ServiceName = each.value
      }
    }
  }

  metric_query {
    id = "running"

    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "RunningTaskCount"
      stat        = "Minimum"
      period      = 60

      dimensions = {
        ClusterName = aws_ecs_cluster.main.name
        ServiceName = each.value
      }
    }
  }
}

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

# The worker's root logging format can prefix the JSON payload with INFO:aiw.*:.
resource "aws_cloudwatch_log_metric_filter" "worker_llm_call_failed" {
  name           = "${local.name_prefix}-worker-llm-call-failed"
  log_group_name = aws_cloudwatch_log_group.task["worker"].name
  pattern        = "\"llm_call_failed\""

  metric_transformation {
    name          = "LlmCallFailed"
    namespace     = "AIW/Worker"
    value         = "1"
    default_value = 0
  }
}

resource "aws_cloudwatch_metric_alarm" "worker_llm_call_failed" {
  alarm_name          = "${local.name_prefix}-worker-llm-call-failed"
  alarm_description   = "Worker logged at least five failed LLM calls in five minutes"
  namespace           = aws_cloudwatch_log_metric_filter.worker_llm_call_failed.metric_transformation[0].namespace
  metric_name         = aws_cloudwatch_log_metric_filter.worker_llm_call_failed.metric_transformation[0].name
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 5
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}

resource "aws_cloudwatch_log_metric_filter" "worker_session_timebox_sweep_session_failed" {
  name           = "${local.name_prefix}-worker-session-timebox-sweep-session-failed"
  log_group_name = aws_cloudwatch_log_group.task["worker"].name
  pattern        = "\"session_timebox_sweep_session_failed\""

  metric_transformation {
    name          = "SessionTimeboxSweepSessionFailed"
    namespace     = "AIW/Worker"
    value         = "1"
    default_value = 0
  }
}

resource "aws_cloudwatch_metric_alarm" "worker_session_timebox_sweep_session_failed" {
  alarm_name          = "${local.name_prefix}-worker-session-timebox-sweep-session-failed"
  alarm_description   = "Worker failed to finalize a session during the timebox sweep"
  namespace           = aws_cloudwatch_log_metric_filter.worker_session_timebox_sweep_session_failed.metric_transformation[0].namespace
  metric_name         = aws_cloudwatch_log_metric_filter.worker_session_timebox_sweep_session_failed.metric_transformation[0].name
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = local.alarm_actions
}
