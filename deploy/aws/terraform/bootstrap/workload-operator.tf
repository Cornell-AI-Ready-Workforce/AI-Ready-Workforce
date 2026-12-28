locals {
  workload_task_definition_families = toset([
    "aiw-dedicated-analytics-delivery",
    "aiw-dedicated-api",
    "aiw-dedicated-app",
    "aiw-dedicated-audit-verify",
    "aiw-dedicated-bootstrap",
    "aiw-dedicated-migration-head-check",
    "aiw-dedicated-migrations",
    "aiw-dedicated-runtime-role-check",
    "aiw-dedicated-runtime-role-provision",
    "aiw-dedicated-synthetic-staff-bootstrap",
    "aiw-dedicated-worker",
  ])
  workload_task_definition_arns = [
    for family in local.workload_task_definition_families :
    "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/${family}:*"
  ]
  workload_run_task_families = toset([
    "aiw-dedicated-audit-verify",
    "aiw-dedicated-bootstrap",
    "aiw-dedicated-migration-head-check",
    "aiw-dedicated-migrations",
    "aiw-dedicated-runtime-role-check",
    "aiw-dedicated-runtime-role-provision",
    "aiw-dedicated-synthetic-staff-bootstrap",
  ])
  workload_run_task_definition_arns = [
    for family in local.workload_run_task_families :
    "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/${family}:*"
  ]
  workload_service_arns = [
    "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-api",
    "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-app",
    "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-worker",
  ]
  workload_ecs_role_arns = [
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-first-boot-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-api-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-app-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-first-boot-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-synthetic-staff-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-synthetic-staff-task",
  ]
  workload_alarm_names = toset([
    "aiw-analytics-schedule-dlq-visible",
    "aiw-audit-schedule-dlq-visible",
    "aiw-billing-estimated-charges-warn",
    "aiw-billing-estimated-charges-watch",
    "aiw-job-queue-failed-permanent",
    "aiw-job-queue-stale-leases",
  ])
  workload_alarm_arns = [
    for name in local.workload_alarm_names :
    "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:${name}"
  ]
  workload_schedule_arns = [
    "arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule/default/aiw-dedicated-analytics-delivery-hourly",
    "arn:aws:scheduler:${var.aws_region}:${var.aws_account_id}:schedule/default/aiw-dedicated-audit-chain-nightly",
  ]
  workload_queue_arns = [
    "arn:aws:sqs:${var.aws_region}:${var.aws_account_id}:aiw-analytics-schedule-dlq",
    "arn:aws:sqs:${var.aws_region}:${var.aws_account_id}:aiw-audit-schedule-dlq",
  ]
  workload_resource_tags = {
    project     = "aiw"
    environment = "staging"
    owner       = var.owner
    managed-by  = "terraform"
  }
}

data "aws_iam_policy_document" "workload_operator_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "AWS"
      identifiers = [var.trusted_deployer_principal_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalAccount"
      values   = [var.aws_account_id]
    }
  }
}

resource "aws_iam_role" "workload_operator" {
  name               = "aiw-staging-workload-operator"
  description        = "Human-assumable least-privilege role for AIW staging live gates"
  assume_role_policy = data.aws_iam_policy_document.workload_operator_assume_role.json
  tags               = local.workload_resource_tags
}

data "aws_iam_policy_document" "workload_operator_registry" {
  statement {
    sid       = "AuthorizeEcrClient"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "PushAndVerifyStagingImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:DescribeImages",
      "ecr:DescribeImageScanFindings",
      "ecr:DescribeRepositories",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]
    resources = [
      "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-api",
      "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-app",
    ]
  }

  statement {
    sid = "ReadStagingImageFindings"
    actions = [
      "inspector2:ListCoverage",
      "inspector2:ListFindings",
    ]
    # Inspector list reads require "*" rather than the ECR repository ARNs.
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }
}

resource "aws_iam_policy" "workload_operator_registry" {
  name        = "aiw-staging-workload-operator-registry"
  description = "Push and verify immutable AIW staging images"
  policy      = data.aws_iam_policy_document.workload_operator_registry.json
  tags        = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "workload_operator_registry" {
  role       = aws_iam_role.workload_operator.name
  policy_arn = aws_iam_policy.workload_operator_registry.arn
}

data "aws_iam_policy_document" "workload_operator_ecs" {
  statement {
    sid       = "RegisterTaggedTaskDefinitions"
    actions   = ["ecs:RegisterTaskDefinition"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/environment"
      values   = ["staging"]
    }

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "aws:TagKeys"
      values   = ["environment", "project"]
    }
  }

  statement {
    sid       = "DescribeTaskDefinitions"
    actions   = ["ecs:DescribeTaskDefinition"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageTaggedTaskDefinitionRevisions"
    actions = [
      "ecs:ListTagsForResource",
      "ecs:TagResource",
    ]
    resources = local.workload_task_definition_arns

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid       = "RunStagingGateTasks"
    actions   = ["ecs:RunTask"]
    resources = local.workload_run_task_definition_arns

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values = [
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
      ]
    }
  }

  statement {
    sid       = "ListStagingTasks"
    actions   = ["ecs:ListTasks"]
    resources = ["*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values = [
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
      ]
    }
  }

  statement {
    sid = "ReadStagingTasks"
    actions = [
      "ecs:DescribeTasks",
      "ecs:ListTagsForResource",
    ]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task/aiw-staging/*",
    ]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values = [
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
      ]
    }
  }

  statement {
    sid       = "CreateTaggedStagingServices"
    actions   = ["ecs:CreateService"]
    resources = local.workload_service_arns

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values = [
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
      ]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/environment"
      values   = ["staging"]
    }

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "aws:TagKeys"
      values   = ["environment", "project"]
    }
  }

  statement {
    sid       = "TagCreatedStagingServices"
    actions   = ["ecs:TagResource"]
    resources = local.workload_service_arns

    condition {
      test     = "StringEquals"
      variable = "ecs:CreateAction"
      values   = ["CreateService"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/environment"
      values   = ["staging"]
    }

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "aws:TagKeys"
      values   = ["environment", "project"]
    }
  }

  statement {
    sid = "OperateTaggedStagingServices"
    actions = [
      "ecs:DeleteService",
      "ecs:DescribeServices",
      "ecs:ListTagsForResource",
      "ecs:UpdateService",
    ]
    resources = local.workload_service_arns

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values = [
        "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
      ]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid       = "ReadStagingCluster"
    actions   = ["ecs:DescribeClusters"]
    resources = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
  }

  statement {
    sid       = "PassStagingTaskRoles"
    actions   = ["iam:PassRole"]
    resources = local.workload_ecs_role_arns

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid       = "CreateEcsServiceLinkedRole"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/aws-service-role/ecs.amazonaws.com/AWSServiceRoleForECS*"]

    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values   = ["ecs.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "workload_operator_ecs" {
  name        = "aiw-staging-workload-operator-ecs"
  description = "Register and run reviewed AIW staging ECS workloads"
  policy      = data.aws_iam_policy_document.workload_operator_ecs.json
  tags        = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "workload_operator_ecs" {
  role       = aws_iam_role.workload_operator.name
  policy_arn = aws_iam_policy.workload_operator_ecs.arn
}

data "aws_iam_policy_document" "workload_operator_secrets_logs" {
  statement {
    sid       = "ReadSyntheticStaffTokenHandoff"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = ["arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:aiw/staging/synthetic-staff-token-*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid = "WriteStagingSecretVersions"
    actions = [
      "secretsmanager:DescribeSecret",
      "secretsmanager:ListSecretVersionIds",
      "secretsmanager:PutSecretValue",
    ]
    resources = [
      "arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:aiw/staging/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid       = "ReadRdsManagedMasterSecret"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = ["arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:rds!db-*"]

    # The bootstrap root applies before the staging DB and its generated secret
    # exist, so an aws_db_instance data lookup would break first bootstrap.
    condition {
      test     = "StringEquals"
      variable = "secretsmanager:ResourceTag/aws:rds:primaryDBInstanceArn"
      values   = ["arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:aiw-staging-postgres"]
    }

    condition {
      test     = "StringEquals"
      variable = "secretsmanager:ResourceTag/aws:secretsmanager:owningService"
      values   = ["rds"]
    }
  }

  statement {
    sid = "UseTaggedStagingKeys"
    actions = [
      "kms:Decrypt",
      "kms:DescribeKey",
      "kms:Encrypt",
      "kms:GenerateDataKey",
    ]
    resources = ["arn:aws:kms:${var.aws_region}:${var.aws_account_id}:key/*"]

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid       = "ReadStagingDatabaseMetadata"
    actions   = ["rds:DescribeDBInstances"]
    resources = ["arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:aiw-staging-postgres"]
  }

  statement {
    sid = "ReadStagingLogs"
    actions = [
      "logs:DescribeLogStreams",
      "logs:FilterLogEvents",
      "logs:GetLogEvents",
    ]
    resources = [
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/api:*",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/app:*",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/operations:*",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/worker:*",
    ]
  }
}

resource "aws_iam_policy" "workload_operator_secrets_logs" {
  name        = "aiw-staging-workload-operator-secrets-logs"
  description = "Populate staging secret containers and read gate logs"
  policy      = data.aws_iam_policy_document.workload_operator_secrets_logs.json
  tags        = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "workload_operator_secrets_logs" {
  role       = aws_iam_role.workload_operator.name
  policy_arn = aws_iam_policy.workload_operator_secrets_logs.arn
}

data "aws_iam_policy_document" "workload_operator_operations" {
  statement {
    sid = "ManageNamedStagingAlarms"
    actions = [
      "cloudwatch:DeleteAlarms",
      "cloudwatch:PutMetricAlarm",
      "cloudwatch:TagResource",
      "cloudwatch:UntagResource",
    ]
    resources = local.workload_alarm_arns
  }

  statement {
    sid       = "DescribeStagingAlarms"
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = local.workload_alarm_arns
  }

  statement {
    sid = "OperateStagingScheduleDlqs"
    actions = [
      "sqs:DeleteMessage",
      "sqs:GetQueueAttributes",
      "sqs:GetQueueUrl",
      "sqs:ListQueueTags",
      "sqs:PurgeQueue",
      "sqs:ReceiveMessage",
    ]
    resources = local.workload_queue_arns
  }

  statement {
    sid = "OperateStagingSchedules"
    actions = [
      "scheduler:GetSchedule",
      "scheduler:UpdateSchedule",
    ]
    resources = local.workload_schedule_arns
  }

  statement {
    sid       = "PassSchedulerExecutionRole"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/aiw-staging-eventbridge-scheduler"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "workload_operator_operations" {
  name        = "aiw-staging-workload-operator-operations"
  description = "Operate named staging alarms, DLQs, and runtime-rendered schedules"
  policy      = data.aws_iam_policy_document.workload_operator_operations.json
  tags        = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "workload_operator_operations" {
  role       = aws_iam_role.workload_operator.name
  policy_arn = aws_iam_policy.workload_operator_operations.arn
}
