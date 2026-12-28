locals {
  task_permissions_boundary_arn = "arn:aws:iam::${var.aws_account_id}:policy/aiw-staging-task-boundary"
  long_running_secret_names = setsubtract(
    local.runtime_secret_names,
    toset(["runtime-password"]),
  )
}

data "aws_iam_policy_document" "ecs_tasks_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.aws_account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:*"]
    }
  }
}

resource "aws_iam_role" "runtime_execution" {
  name                 = "${local.name_prefix}-runtime-execution"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

resource "aws_iam_role" "first_boot_execution" {
  name                 = "${local.name_prefix}-first-boot-execution"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

resource "aws_iam_role" "synthetic_staff_execution" {
  name                 = "${local.name_prefix}-synthetic-staff-execution"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

resource "aws_iam_role_policy_attachment" "runtime_execution" {
  role       = aws_iam_role.runtime_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy_attachment" "first_boot_execution" {
  role       = aws_iam_role.first_boot_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy_attachment" "synthetic_staff_execution" {
  role       = aws_iam_role.synthetic_staff_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "runtime_execution_secrets" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      for name in local.long_running_secret_names :
      aws_secretsmanager_secret.runtime[name].arn
    ]
  }

  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn]
  }
}

data "aws_iam_policy_document" "first_boot_execution_secrets" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      aws_secretsmanager_secret.runtime["database-url"].arn,
      aws_secretsmanager_secret.runtime["runtime-password"].arn,
      aws_db_instance.main.master_user_secret[0].secret_arn,
    ]
  }

  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn]
  }
}

data "aws_iam_policy_document" "synthetic_staff_execution_secrets" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.runtime["database-url"].arn]
  }

  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${var.aws_region}.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "kms:CallerAccount"
      values   = [var.aws_account_id]
    }

    condition {
      test     = "StringEquals"
      variable = "kms:EncryptionContext:SecretARN"
      values   = [aws_secretsmanager_secret.runtime["database-url"].arn]
    }
  }
}

resource "aws_iam_role_policy" "runtime_execution_secrets" {
  name   = "runtime-secret-injection"
  role   = aws_iam_role.runtime_execution.id
  policy = data.aws_iam_policy_document.runtime_execution_secrets.json
}

resource "aws_iam_role_policy" "first_boot_execution_secrets" {
  name   = "first-boot-secret-injection"
  role   = aws_iam_role.first_boot_execution.id
  policy = data.aws_iam_policy_document.first_boot_execution_secrets.json
}

resource "aws_iam_role_policy" "synthetic_staff_execution_secrets" {
  name   = "runtime-database-secret-injection"
  role   = aws_iam_role.synthetic_staff_execution.id
  policy = data.aws_iam_policy_document.synthetic_staff_execution_secrets.json
}

resource "aws_iam_role" "runtime_task" {
  name                 = "${local.name_prefix}-runtime-task"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

# The API has its own role so that only the API can read tenant sign-on secrets.
# A release moves the API to it when AIW_SSO_ENABLED is true.
resource "aws_iam_role" "api_task" {
  name                 = "${local.name_prefix}-api-task"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

resource "aws_iam_role" "app_task" {
  name                 = "${local.name_prefix}-app-task"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

data "aws_iam_policy_document" "app_traces" {
  statement {
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "app_traces" {
  name   = "operational-trace-export"
  role   = aws_iam_role.app_task.id
  policy = data.aws_iam_policy_document.app_traces.json
}

resource "aws_iam_role" "first_boot_task" {
  name                 = "${local.name_prefix}-first-boot-task"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

resource "aws_iam_role" "synthetic_staff_task" {
  name                 = "${local.name_prefix}-synthetic-staff-task"
  assume_role_policy   = data.aws_iam_policy_document.ecs_tasks_assume_role.json
  permissions_boundary = local.task_permissions_boundary_arn
}

data "aws_iam_policy_document" "synthetic_staff_task" {
  statement {
    actions   = ["secretsmanager:PutSecretValue"]
    resources = [aws_secretsmanager_secret.synthetic_staff_token.arn]
  }

  statement {
    actions = [
      "kms:Decrypt",
      "kms:GenerateDataKey",
    ]
    resources = [aws_kms_key.data.arn]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${var.aws_region}.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "kms:CallerAccount"
      values   = [var.aws_account_id]
    }

    condition {
      test     = "StringEquals"
      variable = "kms:EncryptionContext:SecretARN"
      values   = [aws_secretsmanager_secret.synthetic_staff_token.arn]
    }
  }
}

resource "aws_iam_role_policy" "synthetic_staff_task" {
  name   = "synthetic-staff-token-handoff"
  role   = aws_iam_role.synthetic_staff_task.id
  policy = data.aws_iam_policy_document.synthetic_staff_task.json
}

data "aws_iam_policy_document" "runtime_task" {
  statement {
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      aws_secretsmanager_secret.runtime["jwt-signing-keys"].arn,
    ]
  }

  statement {
    actions = [
      "s3:GetObject",
      "s3:ListBucket",
      "s3:PutObject",
      "s3:PutObjectTagging",
      "s3:AbortMultipartUpload",
      "s3:DeleteObject",
    ]
    resources = [
      aws_s3_bucket.operations.arn,
      "${aws_s3_bucket.operations.arn}/*",
    ]
  }

  statement {
    actions = [
      "kms:Decrypt",
      "kms:DescribeKey",
      "kms:Encrypt",
      "kms:GenerateDataKey",
    ]
    resources = [aws_kms_key.data.arn]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values = [
        "s3.${var.aws_region}.amazonaws.com",
        "secretsmanager.${var.aws_region}.amazonaws.com",
      ]
    }
  }

  statement {
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["AIW/JobQueue"]
    }
  }

  statement {
    sid       = "PublishOperationalTraces"
    actions   = ["xray:PutTraceSegments", "xray:PutTelemetryRecords"]
    resources = ["*"]
  }

  statement {
    sid       = "SendTransactionalEmailWithSes"
    actions   = ["ses:SendEmail"]
    resources = [var.ses_identity_arn]
  }
}

resource "aws_iam_role_policy" "runtime_task" {
  name   = "runtime-data-access"
  role   = aws_iam_role.runtime_task.id
  policy = data.aws_iam_policy_document.runtime_task.json
}

resource "aws_iam_role_policy" "api_task" {
  name   = "runtime-data-access"
  role   = aws_iam_role.api_task.id
  policy = data.aws_iam_policy_document.runtime_task.json
}

data "aws_iam_policy_document" "api_task_sso" {
  statement {
    sid       = "ReadTenantSsoSecrets"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = ["arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:aiw/sso/*"]
  }
}

resource "aws_iam_role_policy" "api_task_sso" {
  count = var.sso_enabled ? 1 : 0

  name   = "tenant-sso-secrets"
  role   = aws_iam_role.api_task.id
  policy = data.aws_iam_policy_document.api_task_sso.json
}
