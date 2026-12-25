data "aws_iam_policy_document" "deployment_data" {
  statement {
    sid = "ManageStagingDatabase"
    actions = [
      "rds:AddTagsToResource",
      "rds:CreateDBInstance",
      "rds:DeleteDBInstance",
      "rds:DescribeDBInstances",
      "rds:DescribeValidDBInstanceModifications",
      "rds:ListTagsForResource",
      "rds:ModifyDBInstance",
      "rds:RemoveTagsFromResource",
    ]
    resources = [
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:aiw-staging-postgres",
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:og:default*",
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:pg:default.postgres18",
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:pg:aiw-staging-postgres18",
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:subgrp:aiw-staging-data",
    ]
  }

  statement {
    sid     = "CreateStagingDatabaseFinalSnapshot"
    actions = ["rds:AddTagsToResource", "rds:CreateDBSnapshot"]
    resources = [
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:aiw-staging-postgres",
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:snapshot:aiw-staging-postgres-final",
    ]
  }

  statement {
    sid = "ManageStagingDatabaseParameterGroup"
    actions = [
      "rds:AddTagsToResource",
      "rds:CreateDBParameterGroup",
      "rds:DeleteDBParameterGroup",
      "rds:DescribeDBParameterGroups",
      "rds:DescribeDBParameters",
      "rds:ListTagsForResource",
      "rds:ModifyDBParameterGroup",
      "rds:RemoveTagsFromResource",
      "rds:ResetDBParameterGroup",
    ]
    resources = [
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:pg:aiw-staging-postgres18",
    ]
  }

  statement {
    sid = "ManageStagingDatabaseSubnetGroup"
    actions = [
      "rds:AddTagsToResource",
      "rds:CreateDBSubnetGroup",
      "rds:DeleteDBSubnetGroup",
      "rds:DescribeDBSubnetGroups",
      "rds:ListTagsForResource",
      "rds:ModifyDBSubnetGroup",
      "rds:RemoveTagsFromResource",
    ]
    resources = [
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:subgrp:aiw-staging-data",
    ]
  }

  statement {
    # The AWS provider reads instances via DescribeDBInstances with a filter,
    # which IAM evaluates against db:* rather than the named instance ARN.
    sid     = "DescribeAnyStagingRegionDatabase"
    actions = ["rds:DescribeDBInstances"]
    resources = [
      "arn:aws:rds:${var.aws_region}:${var.aws_account_id}:db:*",
    ]
  }

  statement {
    sid = "ReadRdsCatalog"
    actions = [
      "rds:DescribeEngineDefaultParameters",
      "rds:DescribeOrderableDBInstanceOptions",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageStagingValkey"
    actions = [
      "elasticache:AddTagsToResource",
      "elasticache:CreateCacheParameterGroup",
      "elasticache:CreateCacheSubnetGroup",
      "elasticache:CreateReplicationGroup",
      "elasticache:DeleteCacheParameterGroup",
      "elasticache:DeleteCacheSubnetGroup",
      "elasticache:DeleteReplicationGroup",
      "elasticache:DescribeCacheClusters",
      "elasticache:DescribeCacheParameterGroups",
      "elasticache:DescribeCacheParameters",
      "elasticache:DescribeCacheSubnetGroups",
      "elasticache:DescribeReplicationGroups",
      "elasticache:ListTagsForResource",
      "elasticache:ModifyCacheParameterGroup",
      "elasticache:ModifyCacheSubnetGroup",
      "elasticache:ModifyReplicationGroup",
      "elasticache:RemoveTagsFromResource",
    ]
    resources = [
      "arn:aws:elasticache:${var.aws_region}:${var.aws_account_id}:cluster:aiw-staging-valkey-*",
      "arn:aws:elasticache:${var.aws_region}:${var.aws_account_id}:parametergroup:aiw-staging-valkey9",
      "arn:aws:elasticache:${var.aws_region}:${var.aws_account_id}:replicationgroup:aiw-staging-valkey",
      "arn:aws:elasticache:${var.aws_region}:${var.aws_account_id}:subnetgroup:aiw-staging-data",
    ]
  }

  statement {
    sid = "ReadValkeyCatalog"
    actions = [
      "elasticache:DescribeCacheEngineVersions",
      "elasticache:DescribeEngineDefaultParameters",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid       = "CreateRdsMonitoringRole"
    actions   = ["iam:CreateRole"]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/aiw-staging-rds-monitoring"]
  }

  statement {
    sid = "ManageRdsMonitoringRole"
    actions = [
      "iam:AttachRolePolicy",
      "iam:DeleteRole",
      "iam:DetachRolePolicy",
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRolePolicies",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:UpdateAssumeRolePolicy",
    ]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/aiw-staging-rds-monitoring"]
  }

  statement {
    sid       = "PassRdsMonitoringRoleOnlyToRds"
    actions   = ["iam:PassRole"]
    resources = ["arn:aws:iam::${var.aws_account_id}:role/aiw-staging-rds-monitoring"]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["rds.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "deployment_data" {
  name        = "aiw-staging-terraform-data"
  description = "Restricted RDS and Valkey permissions for AIW staging Terraform"
  policy      = data.aws_iam_policy_document.deployment_data.json

  lifecycle {
    precondition {
      condition     = length(data.aws_iam_policy_document.deployment_data.minified_json) <= 6144
      error_message = "AIW staging data policy exceeds the AWS managed-policy size quota."
    }
  }
}

resource "aws_iam_role_policy_attachment" "deployment_data" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_data.arn
}
