variable "enable_codebuild_ci_runner" {
  type     = bool
  default  = false
  nullable = false
}

moved {
  from = aws_codebuild_project.ci_runner
  to   = aws_codebuild_project.ci_runner[0]
}

moved {
  from = aws_codebuild_webhook.ci_runner
  to   = aws_codebuild_webhook.ci_runner[0]
}

resource "aws_codeconnections_connection" "ci_github" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name          = "aiw-staging-ci-github"
  provider_type = "GitHub"
}

data "aws_iam_policy_document" "ci_logs_kms" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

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

  statement {
    sid = "AllowCiLogGroupEncryption"
    actions = [
      "kms:Encrypt*",
      "kms:Decrypt*",
      "kms:ReEncrypt*",
      "kms:GenerateDataKey*",
      "kms:Describe*",
    ]
    resources = ["*"]

    principals {
      type        = "Service"
      identifiers = ["logs.${var.aws_region}.amazonaws.com"]
    }

    condition {
      test     = "ArnEquals"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = ["arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/ci/runner"]
    }
  }
}

resource "aws_kms_key" "ci_logs" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  description             = "AIW CI CloudWatch Logs encryption"
  deletion_window_in_days = 7
  enable_key_rotation     = true
  policy                  = data.aws_iam_policy_document.ci_logs_kms[count.index].json
}

resource "aws_kms_alias" "ci_logs" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name          = "alias/aiw-ci-logs"
  target_key_id = aws_kms_key.ci_logs[count.index].key_id
}

resource "aws_cloudwatch_log_group" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name              = "/aiw/ci/runner"
  retention_in_days = 14
  kms_key_id        = aws_kms_key.ci_logs[count.index].arn
}

data "aws_iam_policy_document" "ci_runner_assume_role" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["codebuild.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.aws_account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = ["arn:aws:codebuild:${var.aws_region}:${var.aws_account_id}:project/aiw-staging-ci"]
    }
  }
}

resource "aws_iam_role" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name               = "aiw-staging-ci-runner"
  description        = "Ephemeral GitHub Actions CI runners without workload access"
  assume_role_policy = data.aws_iam_policy_document.ci_runner_assume_role[count.index].json
}

data "aws_iam_policy_document" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  statement {
    sid       = "WriteRunnerLogs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.ci_runner[count.index].arn}:*"]
  }

  statement {
    sid = "UseGitHubConnection"
    actions = [
      "codeconnections:GetConnection",
      "codeconnections:GetConnectionToken",
    ]
    resources = [aws_codeconnections_connection.ci_github[count.index].arn]
  }
}

resource "aws_iam_role_policy" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name   = "aiw-staging-ci-runner"
  role   = aws_iam_role.ci_runner[count.index].id
  policy = data.aws_iam_policy_document.ci_runner[count.index].json
}

resource "aws_codebuild_project" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  name          = "aiw-staging-ci"
  description   = "GitHub Actions CI runners for ${var.github_repository_owner}/${var.github_repository_name}"
  service_role  = aws_iam_role.ci_runner[count.index].arn
  build_timeout = 90

  artifacts {
    type = "NO_ARTIFACTS"
  }

  environment {
    compute_type                = "BUILD_GENERAL1_MEDIUM"
    image                       = "aws/codebuild/standard:7.0"
    type                        = "LINUX_CONTAINER"
    image_pull_credentials_type = "CODEBUILD"
    privileged_mode             = true
  }

  source {
    type     = "GITHUB"
    location = "https://github.com/${var.github_repository_owner}/${var.github_repository_name}"

    auth {
      type     = "CODECONNECTIONS"
      resource = aws_codeconnections_connection.ci_github[count.index].arn
    }
  }

  logs_config {
    cloudwatch_logs {
      group_name = aws_cloudwatch_log_group.ci_runner[count.index].name
    }
  }

  depends_on = [aws_iam_role_policy.ci_runner]
}

# Repository-scoped source above: do not configure an organization webhook.
# Apply this only after the owner approves the PENDING connection in AWS.
resource "aws_codebuild_webhook" "ci_runner" {
  count = var.enable_codebuild_ci_runner ? 1 : 0

  project_name = aws_codebuild_project.ci_runner[count.index].name
  build_type   = "BUILD"

  # Comment approval is off: a pull request from a fork would run on this privileged runner.
  # Keep enable_codebuild_ci_runner false for a public source repository, or turn approval on first.
  pull_request_build_policy {
    requires_comment_approval = "DISABLED"
  }

  filter_group {
    filter {
      type    = "EVENT"
      pattern = "WORKFLOW_JOB_QUEUED"
    }
  }
}
