resource "aws_ecs_cluster" "main" {
  name = local.name_prefix

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

data "aws_iam_policy_document" "logs_kms" {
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
    sid = "AllowStagingLogGroupEncryption"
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
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values = [
        "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/*",
        "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:aws-waf-logs-aiw-staging",
        "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aws/rds/instance/${local.name_prefix}-postgres/postgresql",
      ]
    }
  }
}

# Dedicated key so the data key keeps its default policy; the governance
# CreateKey tag allowlist rejects extra tag keys, so no tags block here.
resource "aws_kms_key" "logs" {
  description             = "AIW staging CloudWatch Logs encryption"
  deletion_window_in_days = 7
  enable_key_rotation     = true
  policy                  = data.aws_iam_policy_document.logs_kms.json
}

resource "aws_kms_alias" "logs" {
  name          = "alias/${local.name_prefix}-logs"
  target_key_id = aws_kms_key.logs.key_id
}

resource "aws_cloudwatch_log_group" "task" {
  for_each = toset(["api", "app", "worker", "operations", "telemetry"])

  name              = "/aiw/staging/${each.value}"
  retention_in_days = 1096
  kms_key_id        = aws_kms_key.logs.arn
}
