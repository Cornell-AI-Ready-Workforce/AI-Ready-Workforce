locals {
  staging_task_role_arns = [
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-first-boot-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-api-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-app-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-first-boot-task",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-synthetic-staff-execution",
    "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-synthetic-staff-task",
  ]
}

data "aws_kms_key" "default_secretsmanager" {
  key_id = "alias/aws/secretsmanager"
}

data "aws_iam_policy_document" "deployment_security" {
  statement {
    sid = "StagingSecrets"
    actions = [
      "secretsmanager:CreateSecret",
      "secretsmanager:DeleteSecret",
      "secretsmanager:DescribeSecret",
      "secretsmanager:GetResourcePolicy",
      "secretsmanager:GetSecretValue",
      "secretsmanager:ListSecretVersionIds",
      "secretsmanager:PutResourcePolicy",
      "secretsmanager:PutSecretValue",
      "secretsmanager:RemoveResourcePolicy",
      "secretsmanager:RestoreSecret",
      "secretsmanager:TagResource",
      "secretsmanager:UntagResource",
      "secretsmanager:UpdateSecret",
      "secretsmanager:UpdateSecretVersionStage",
    ]
    resources = [
      "arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:aiw/staging/*",
    ]
  }

  statement {
    sid = "AllowRdsManagedMasterSecretCreation"
    actions = [
      "secretsmanager:CreateSecret",
      "secretsmanager:TagResource",
    ]
    resources = [
      "arn:aws:secretsmanager:${var.aws_region}:${var.aws_account_id}:secret:rds!db-*",
    ]
  }

  statement {
    sid = "CreateTaggedStagingKeys"
    actions = [
      "kms:CreateKey",
      "kms:TagResource",
    ]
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
      values   = ["environment", "managed-by", "owner", "project"]
    }
  }

  statement {
    sid = "ManageTaggedStagingKeys"
    actions = [
      "kms:CreateGrant",
      "kms:Decrypt",
      "kms:DescribeKey",
      "kms:DisableKey",
      "kms:EnableKey",
      "kms:EnableKeyRotation",
      "kms:Encrypt",
      "kms:GenerateDataKey*",
      "kms:GetKeyPolicy",
      "kms:GetKeyRotationStatus",
      "kms:ListGrants",
      "kms:ListResourceTags",
      "kms:PutKeyPolicy",
      "kms:RetireGrant",
      "kms:RevokeGrant",
      "kms:ScheduleKeyDeletion",
      "kms:TagResource",
      "kms:UntagResource",
      "kms:UpdateKeyDescription",
    ]
    resources = [
      "arn:aws:kms:${var.aws_region}:${var.aws_account_id}:key/*",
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
    sid = "ManageStagingKeyAliases"
    actions = [
      "kms:CreateAlias",
      "kms:DeleteAlias",
      "kms:UpdateAlias",
    ]
    resources = [
      "arn:aws:kms:${var.aws_region}:${var.aws_account_id}:alias/aiw-staging-*",
    ]
  }

  statement {
    sid = "UseTaggedKeysForStagingAliases"
    actions = [
      "kms:CreateAlias",
      "kms:DeleteAlias",
      "kms:UpdateAlias",
    ]
    resources = [
      "arn:aws:kms:${var.aws_region}:${var.aws_account_id}:key/*",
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
    # RDS manage_master_user_password performs a DescribeKey on the account's
    # default Secrets Manager key even when master_user_secret_kms_key_id names
    # a CMK; the tag-conditioned statement above cannot match an untagged
    # AWS-managed key, and the denial surfaces as KMSKeyNotAccessibleFault.
    sid       = "ReadDefaultSecretsManagerKey"
    actions   = ["kms:DescribeKey"]
    resources = [data.aws_kms_key.default_secretsmanager.arn]
  }

  statement {
    sid = "ListStagingEncryptionResources"
    actions = [
      "kms:ListAliases",
      "kms:ListKeys",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "CreateBoundedStagingRoles"
    actions   = ["iam:CreateRole"]
    resources = local.staging_task_role_arns

    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [aws_iam_policy.staging_task_boundary.arn]
    }
  }

  statement {
    sid = "ManageBoundedStagingRoles"
    actions = [
      "iam:AttachRolePolicy",
      "iam:DeleteRole",
      "iam:DeleteRolePolicy",
      "iam:DetachRolePolicy",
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
    resources = local.staging_task_role_arns
  }

  statement {
    sid       = "EnforceStagingPermissionsBoundary"
    actions   = ["iam:PutRolePermissionsBoundary"]
    resources = local.staging_task_role_arns

    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [aws_iam_policy.staging_task_boundary.arn]
    }
  }

  statement {
    sid       = "PassStagingRolesOnlyToEcsTasks"
    actions   = ["iam:PassRole"]
    resources = local.staging_task_role_arns

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }

  statement {
    sid     = "CreateRequiredServiceLinkedRoles"
    actions = ["iam:CreateServiceLinkedRole"]
    resources = [
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/elasticloadbalancing.amazonaws.com/*",
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/rds.amazonaws.com/*",
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/elasticache.amazonaws.com/*",
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/inspector2.amazonaws.com/*",
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/guardduty.amazonaws.com/*",
    ]

    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values = [
        "elasticloadbalancing.amazonaws.com",
        "rds.amazonaws.com",
        "elasticache.amazonaws.com",
        "inspector2.amazonaws.com",
        "guardduty.amazonaws.com",
      ]
    }
  }
}

resource "aws_iam_policy" "deployment_security" {
  name        = "aiw-staging-terraform-security"
  description = "Restricted IAM, KMS, and secret permissions for AIW staging Terraform"
  policy      = data.aws_iam_policy_document.deployment_security.json

  lifecycle {
    precondition {
      condition     = length(data.aws_iam_policy_document.deployment_security.minified_json) <= 6144
      error_message = "AIW staging security policy exceeds the AWS managed-policy size quota."
    }
  }
}

resource "aws_iam_role_policy_attachment" "deployment_security" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_security.arn
}
