variable "agent_device_names" {
  type     = list(string)
  nullable = false

  validation {
    condition = length(var.agent_device_names) > 0 && alltrue([
      for name in var.agent_device_names : can(regex("^[a-z0-9-]{1,32}$", name))
    ])
    error_message = "agent_device_names must contain at least one name, each matching ^[a-z0-9-]{1,32}$."
  }
}

variable "agent_ca_certificate_path" {
  type     = string
  nullable = false

  validation {
    condition     = can(regex("-----BEGIN CERTIFICATE-----", file(pathexpand(var.agent_ca_certificate_path))))
    error_message = "agent_ca_certificate_path must point to the installation's public PEM CA certificate."
  }
}

locals {
  # Share reviewed statements without inheriting IAM or secret writes.
  agent_ecs_statements = {
    for statement in jsondecode(data.aws_iam_policy_document.workload_operator_ecs.json).Statement :
    statement.Sid => statement
  }
  agent_registry_statements = {
    for statement in jsondecode(data.aws_iam_policy_document.workload_operator_registry.json).Statement :
    statement.Sid => statement
  }
  agent_secret_log_statements = {
    for statement in jsondecode(data.aws_iam_policy_document.workload_operator_secrets_logs.json).Statement :
    statement.Sid => statement
  }
  agent_operations_statements = {
    for statement in jsondecode(data.aws_iam_policy_document.workload_operator_operations.json).Statement :
    statement.Sid => statement
  }
  agent_task_definition_arns = [
    for arn in local.workload_task_definition_arns : arn
    if can(regex("/aiw-dedicated-(api|app|worker|synthetic-staff-bootstrap):", arn))
  ]
  agent_run_task_definition_arns = [
    for arn in local.workload_run_task_definition_arns : arn
    if can(regex("/aiw-dedicated-synthetic-staff-bootstrap:", arn))
  ]
  agent_ecs_role_arns = [
    for arn in local.workload_ecs_role_arns : arn
    if !can(regex("/aiw-staging-first-boot-(execution|task)$", arn))
  ]
  agent_register_statement = merge(local.agent_ecs_statements.RegisterTaggedTaskDefinitions, {
    # Accepted A2 exception: registration requires "*"; mandatory creation tags scope it below.
    Resource = "*"
  })
}

resource "aws_rolesanywhere_trust_anchor" "agent" {
  name    = "aiw-agent"
  enabled = true
  source {
    source_type = "CERTIFICATE_BUNDLE"
    source_data {
      x509_certificate_data = file(pathexpand(var.agent_ca_certificate_path))
    }
  }
  tags = local.workload_resource_tags
}

data "aws_iam_policy_document" "agent_assume_role" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession", "sts:SetSourceIdentity"]
    principals {
      type        = "Service"
      identifiers = ["rolesanywhere.amazonaws.com"]
    }
    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [aws_rolesanywhere_trust_anchor.agent.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalTag/x509Subject/CN"
      values   = [for name in var.agent_device_names : "aiw-agent-${name}"]
    }
  }
}

resource "aws_iam_role" "agent_operator" {
  name                 = "aiw-agent-operator"
  assume_role_policy   = data.aws_iam_policy_document.agent_assume_role.json
  max_session_duration = 3600
  tags                 = local.workload_resource_tags
}

resource "aws_rolesanywhere_profile" "agent" {
  name             = "aiw-agent"
  enabled          = true
  role_arns        = [aws_iam_role.agent_operator.arn]
  duration_seconds = 3600
  tags             = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "agent_registry" {
  role       = aws_iam_role.agent_operator.name
  policy_arn = aws_iam_policy.workload_operator_registry.arn
}

data "aws_iam_policy_document" "agent_ecs" {
  source_policy_documents = [jsonencode({
    Version = "2012-10-17"
    Statement = [
      local.agent_ecs_statements.DescribeTaskDefinitions,
      local.agent_ecs_statements.ListStagingTasks,
      local.agent_ecs_statements.ReadStagingTasks,
      local.agent_ecs_statements.ReadStagingCluster,
      merge(local.agent_ecs_statements.PassStagingTaskRoles, {
        Resource = local.agent_ecs_role_arns
      }),
      merge(local.agent_ecs_statements.RunStagingGateTasks, {
        Resource = local.agent_run_task_definition_arns
      }),
      merge(local.agent_ecs_statements.OperateTaggedStagingServices, {
        Action = ["ecs:DescribeServices", "ecs:UpdateService"]
      }),
      local.agent_register_statement,
      merge(local.agent_register_statement, {
        Sid      = "TagRegisteredTaskDefinitions"
        Action   = ["ecs:TagResource"]
        Resource = local.agent_task_definition_arns
        Condition = merge(local.agent_register_statement.Condition, {
          StringEquals = merge(local.agent_register_statement.Condition.StringEquals, {
            "ecs:CreateAction" = "RegisterTaskDefinition"
          })
        })
      }),
    ]
  })]
}

data "aws_iam_policy_document" "agent_reads" {
  source_policy_documents = [jsonencode({
    Version = "2012-10-17"
    Statement = [
      local.agent_secret_log_statements.ReadSyntheticStaffTokenHandoff,
      local.agent_secret_log_statements.ReadStagingLogs,
      merge(local.agent_operations_statements.DescribeStagingAlarms, {
        Resource = concat(local.workload_alarm_arns, [
          "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:aiw-staging-*",
        ])
      }),
    ]
  })]

  statement {
    sid       = "PullStagingImageLayers"
    actions   = ["ecr:GetDownloadUrlForLayer"]
    resources = local.agent_registry_statements.PushAndVerifyStagingImages.Resource
  }
  statement {
    sid       = "DecryptStaffTokenHandoff"
    actions   = ["kms:Decrypt"]
    resources = flatten([local.agent_secret_log_statements.UseTaggedStagingKeys.Resource])
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["secretsmanager.${var.aws_region}.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "kms:EncryptionContext:SecretARN"
      values   = flatten([local.agent_secret_log_statements.ReadSyntheticStaffTokenHandoff.Resource])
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
    sid = "ReadRegionalMonitoring"
    actions = [
      "cloudwatch:GetMetricData",
      "cloudwatch:GetMetricStatistics",
      "cloudwatch:ListMetrics",
      "logs:DescribeLogGroups",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }
}

resource "aws_iam_policy" "agent" {
  for_each = {
    ecs   = data.aws_iam_policy_document.agent_ecs
    reads = data.aws_iam_policy_document.agent_reads
  }
  name   = "aiw-agent-operator-${each.key}"
  policy = each.value.json
  tags   = local.workload_resource_tags

  lifecycle {
    precondition {
      condition     = length(each.value.minified_json) <= 6144
      error_message = "Agent policy exceeds the 6,144-character managed-policy quota."
    }
  }
}

resource "aws_iam_role_policy_attachment" "agent" {
  for_each   = aws_iam_policy.agent
  role       = aws_iam_role.agent_operator.name
  policy_arn = each.value.arn
}

output "agent_trust_anchor_arn" {
  value = aws_rolesanywhere_trust_anchor.agent.arn
}

output "agent_profile_arn" {
  value = aws_rolesanywhere_profile.agent.arn
}

output "agent_operator_role_arn" {
  value = aws_iam_role.agent_operator.arn
}
