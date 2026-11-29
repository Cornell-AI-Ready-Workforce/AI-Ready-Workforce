locals {
  staging_schedule_queue_arns = [
    "arn:aws:sqs:${var.aws_region}:${var.aws_account_id}:aiw-analytics-schedule-dlq",
    "arn:aws:sqs:${var.aws_region}:${var.aws_account_id}:aiw-audit-schedule-dlq",
  ]
  staging_schedule_alarm_arns = [
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-analytics-schedule-dlq-visible",
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-audit-schedule-dlq-visible",
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-job-queue-failed-permanent",
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-job-queue-stale-leases",
    # Service-health alarms declared in staging/alarms.tf share this prefix.
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-staging-*",
  ]
  staging_schedule_arns = [
    "arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule/default/aiw-dedicated-analytics-delivery-hourly",
    "arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule/default/aiw-dedicated-audit-chain-nightly",
  ]
  staging_scheduler_role_arn = "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-eventbridge-scheduler"
}

data "aws_iam_policy_document" "deployment_scheduled_operations" {
  statement {
    sid = "ManageNamedScheduleDlqs"
    actions = [
      "sqs:CreateQueue",
      "sqs:DeleteQueue",
      "sqs:GetQueueAttributes",
      "sqs:GetQueueUrl",
      "sqs:ListQueueTags",
      "sqs:SetQueueAttributes",
      "sqs:TagQueue",
      "sqs:UntagQueue",
    ]
    resources = local.staging_schedule_queue_arns
  }

  statement {
    sid = "ManageNamedOperationAlarms"
    actions = [
      "cloudwatch:DeleteAlarms",
      "cloudwatch:ListTagsForResource",
      "cloudwatch:PutMetricAlarm",
      "cloudwatch:TagResource",
      "cloudwatch:UntagResource",
    ]
    resources = local.staging_schedule_alarm_arns
  }

  statement {
    sid       = "ReadNamedAlarmState"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = local.staging_schedule_alarm_arns
  }

  statement {
    sid       = "ManagePerformanceDashboard"
    actions   = ["cloudwatch:PutDashboard", "cloudwatch:GetDashboard", "cloudwatch:DeleteDashboards"]
    resources = ["arn:aws:cloudwatch::${var.aws_account_id}:dashboard/aiw-staging-performance"]
  }

  statement {
    sid = "ManageNamedStagingSchedules"
    actions = [
      "scheduler:CreateSchedule",
      "scheduler:DeleteSchedule",
      "scheduler:GetSchedule",
      "scheduler:UpdateSchedule",
    ]
    resources = local.staging_schedule_arns
  }

  statement {
    sid       = "CreateSchedulerExecutionRole"
    actions   = ["iam:CreateRole"]
    resources = [local.staging_scheduler_role_arn]
  }

  statement {
    sid = "ManageSchedulerExecutionRole"
    actions = [
      "iam:DeleteRole",
      "iam:DeleteRolePolicy",
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRolePolicies",
      "iam:PutRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:UpdateAssumeRolePolicy",
    ]
    resources = [local.staging_scheduler_role_arn]
  }

  statement {
    sid       = "PassSchedulerExecutionRole"
    actions   = ["iam:PassRole"]
    resources = [local.staging_scheduler_role_arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "deployment_scheduled_operations" {
  name        = "aiw-staging-terraform-scheduled-operations"
  description = "Manage the named AIW staging schedules, DLQs, alarms, and scheduler role"
  policy      = data.aws_iam_policy_document.deployment_scheduled_operations.json
}

resource "aws_iam_role_policy_attachment" "deployment_scheduled_operations" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_scheduled_operations.arn
}
