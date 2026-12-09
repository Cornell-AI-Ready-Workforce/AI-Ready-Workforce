locals {
  audit_schedule_input = <<-JSON
    {"containerOverrides":[{"name":"audit-verify","environment":[
      {"name":"AIW_AUDIT_SCHEDULED_TIME","value":"<aws.scheduler.scheduled-time>"}
    ]}]}
  JSON

  schedule_dlqs = {
    audit = {
      name       = "aiw-audit-schedule-dlq"
      alarm_name = "aiw-audit-schedule-dlq-visible"
      schedule   = "audit-chain-nightly"
    }
    analytics = {
      name       = "aiw-analytics-schedule-dlq"
      alarm_name = "aiw-analytics-schedule-dlq-visible"
      schedule   = "analytics-delivery-hourly"
    }
  }

  scheduled_operations = {
    audit = {
      name                  = "aiw-dedicated-audit-chain-nightly"
      description           = "Nightly AI-Ready Workforce dedicated-tenant audit-chain verification."
      expression            = "cron(0 7 * * ? *)"
      task_definition_arn   = var.audit_task_definition_arn
      security_group_ids    = [aws_security_group.worker.id]
      dead_letter_queue_arn = aws_sqs_queue.schedule_dlq["audit"].arn
    }
    analytics = {
      name                  = "aiw-dedicated-analytics-delivery-hourly"
      description           = "Hourly AI-Ready Workforce de-identified analytics delivery shipper."
      expression            = "rate(1 hour)"
      task_definition_arn   = var.analytics_delivery_task_definition_arn
      security_group_ids    = [aws_security_group.worker.id]
      dead_letter_queue_arn = aws_sqs_queue.schedule_dlq["analytics"].arn
    }
  }

  job_queue_alarms = {
    failed_permanent = {
      name        = "aiw-job-queue-failed-permanent"
      description = "Postgres job-queue jobs have failed permanently and not recovered (dead-lettered work)."
      metric_name = "FailedPermanentUnrecoveredRecent"
    }
    stale_leases = {
      name        = "aiw-job-queue-stale-leases"
      description = "Postgres job-queue leases are stale: jobs whose worker vanished are not being reclaimed."
      metric_name = "StaleLeases"
    }
  }

  schedule_dlq_alarms = {
    for key, queue in local.schedule_dlqs : key => {
      name        = queue.alarm_name
      description = key == "audit" ? "Audit verification schedule failures are waiting in the DLQ." : "Analytics delivery schedule failures are waiting in the DLQ."
      queue_name  = queue.name
    }
  }
}

data "aws_iam_policy_document" "schedule_dlq_kms" {
  statement {
    sid       = "EnableAccountAdministration"
    effect    = "Allow"
    actions   = ["kms:*"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${var.aws_account_id}:root"]
    }
  }
}

resource "aws_kms_key" "schedule_dlq" {
  description             = "AIW staging EventBridge Scheduler dead-letter queues"
  deletion_window_in_days = 7
  enable_key_rotation     = true
  policy                  = data.aws_iam_policy_document.schedule_dlq_kms.json
}

resource "aws_kms_alias" "schedule_dlq" {
  name          = "alias/${local.name_prefix}-schedule-dlq"
  target_key_id = aws_kms_key.schedule_dlq.key_id
}

resource "aws_sqs_queue" "schedule_dlq" {
  for_each = local.schedule_dlqs

  name                              = each.value.name
  message_retention_seconds         = 1209600
  kms_master_key_id                 = aws_kms_key.schedule_dlq.arn
  kms_data_key_reuse_period_seconds = 300

  tags = {
    project     = "aiw"
    environment = "staging"
    service     = "aiw"
    purpose     = "eventbridge-scheduler-dlq"
    schedule    = each.value.schedule
  }
}

data "aws_iam_policy_document" "eventbridge_scheduler_assume_role" {
  statement {
    sid     = "AllowEventBridgeSchedulerAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.aws_account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = ["arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule-group/default"]
    }
  }
}

resource "aws_iam_role" "eventbridge_scheduler" {
  name               = "${local.name_prefix}-eventbridge-scheduler"
  description        = "Run the two reviewed AIW staging scheduled tasks"
  assume_role_policy = data.aws_iam_policy_document.eventbridge_scheduler_assume_role.json
}

data "aws_iam_policy_document" "eventbridge_scheduler" {
  statement {
    sid     = "RunScheduledEcsTasks"
    actions = ["ecs:RunTask"]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-audit-verify:*",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-analytics-delivery:*",
    ]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [aws_ecs_cluster.main.arn]
    }
  }

  statement {
    sid       = "PassEcsTaskRoles"
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.runtime_execution.arn, aws_iam_role.runtime_task.arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid = "SendScheduleFailuresToDlqs"
    actions = [
      "sqs:SendMessage",
    ]
    resources = [for queue in aws_sqs_queue.schedule_dlq : queue.arn]
  }

  statement {
    sid = "UseScheduleDlqKmsKey"
    actions = [
      "kms:Decrypt",
      "kms:GenerateDataKey",
    ]
    resources = [aws_kms_key.schedule_dlq.arn]
  }
}

resource "aws_iam_role_policy" "eventbridge_scheduler" {
  name   = "scheduled-operations"
  role   = aws_iam_role.eventbridge_scheduler.id
  policy = data.aws_iam_policy_document.eventbridge_scheduler.json
}

resource "aws_scheduler_schedule" "operation" {
  for_each = var.scheduled_operations_enabled ? local.scheduled_operations : {}

  name                         = each.value.name
  group_name                   = "default"
  description                  = each.value.description
  schedule_expression          = each.value.expression
  schedule_expression_timezone = "UTC"
  state                        = "ENABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_ecs_cluster.main.arn
    role_arn = aws_iam_role.eventbridge_scheduler.arn
    input    = each.key == "audit" ? local.audit_schedule_input : null

    ecs_parameters {
      task_definition_arn     = each.value.task_definition_arn
      launch_type             = "FARGATE"
      platform_version        = "LATEST"
      enable_ecs_managed_tags = true
      propagate_tags          = "TASK_DEFINITION"

      network_configuration {
        assign_public_ip = false
        security_groups  = each.value.security_group_ids
        subnets          = [for subnet in aws_subnet.private : subnet.id]
      }
    }

    retry_policy {
      maximum_retry_attempts       = 2
      maximum_event_age_in_seconds = 3600
    }

    dead_letter_config {
      arn = each.value.dead_letter_queue_arn
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "job_queue" {
  for_each = local.job_queue_alarms

  alarm_name          = each.value.name
  alarm_description   = each.value.description
  namespace           = "AIW/JobQueue"
  metric_name         = each.value.metric_name
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.staging_alerts.arn]

  dimensions = {
    TenantId = var.dedicated_tenant_id
  }
}

resource "aws_cloudwatch_metric_alarm" "schedule_dlq" {
  for_each = local.schedule_dlq_alarms

  alarm_name          = each.value.name
  alarm_description   = each.value.description
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  datapoints_to_alarm = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.staging_alerts.arn]

  dimensions = {
    QueueName = each.value.queue_name
  }
}
