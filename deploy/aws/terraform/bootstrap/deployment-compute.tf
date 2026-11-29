data "aws_iam_policy_document" "deployment_compute" {
  statement {
    sid     = "ReadStagingCertificate"
    actions = ["acm:DescribeCertificate"]
    resources = [
      "arn:aws:acm:${var.aws_region}:${var.aws_account_id}:certificate/*",
    ]
  }

  statement {
    sid = "ManageStagingRepositories"
    actions = [
      "ecr:CreateRepository",
      "ecr:DeleteLifecyclePolicy",
      "ecr:DeleteRepository",
      "ecr:DescribeRepositories",
      "ecr:GetLifecyclePolicy",
      "ecr:ListImages",
      "ecr:ListTagsForResource",
      "ecr:PutImageScanningConfiguration",
      "ecr:PutImageTagMutability",
      "ecr:PutLifecyclePolicy",
      "ecr:TagResource",
      "ecr:UntagResource",
    ]
    resources = [
      "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-api",
      "arn:aws:ecr:${var.aws_region}:${var.aws_account_id}:repository/aiw-app",
    ]
  }

  statement {
    sid = "ManageStagingCluster"
    actions = [
      "ecs:CreateCluster",
      "ecs:DeleteCluster",
      "ecs:DescribeClusters",
      "ecs:ListTagsForResource",
      "ecs:PutClusterCapacityProviders",
      "ecs:TagResource",
      "ecs:UntagResource",
      "ecs:UpdateCluster",
      "ecs:UpdateClusterSettings",
    ]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging",
    ]
  }

  statement {
    sid = "ReadEcsAccount"
    actions = [
      "ecs:ListAccountSettings",
      "ecs:ListClusters",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ScaleStagingServicesToZero"
    actions = [
      "ecs:DescribeServices",
      "ecs:UpdateService",
    ]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-api",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-worker",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-app",
    ]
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
    sid = "StopStagingTasks"
    actions = [
      "ecs:DescribeTasks",
      "ecs:StopTask",
    ]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task/aiw-staging/*",
    ]
  }

  statement {
    sid = "ManageStagingLogGroups"
    actions = [
      "logs:AssociateKmsKey",
      "logs:CreateLogGroup",
      "logs:DeleteLogGroup",
      "logs:DeleteMetricFilter",
      "logs:DeleteRetentionPolicy",
      "logs:DescribeMetricFilters",
      "logs:DisassociateKmsKey",
      "logs:ListTagsForResource",
      "logs:PutMetricFilter",
      "logs:PutRetentionPolicy",
      "logs:TagResource",
      "logs:UntagResource",
    ]
    resources = [
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aiw/staging/*",
      # RDS fixes the PostgreSQL export log group name.
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aws/rds/instance/aiw-staging-postgres/postgresql",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:/aws/rds/instance/aiw-staging-postgres/postgresql:*",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:aws-waf-logs-aiw-staging",
      "arn:aws:logs:${var.aws_region}:${var.aws_account_id}:log-group:aws-waf-logs-aiw-staging:*",
    ]
  }

  statement {
    sid       = "ReadStagingLogGroups"
    actions   = ["logs:DescribeLogGroups"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }
}

resource "aws_iam_policy" "deployment_compute" {
  name        = "aiw-staging-terraform-compute"
  description = "Restricted compute and delivery permissions for AIW staging Terraform"
  policy      = data.aws_iam_policy_document.deployment_compute.json
}

resource "aws_iam_role_policy_attachment" "deployment_compute" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_compute.arn
}
