resource "aws_iam_openid_connect_provider" "github_actions" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  lifecycle {
    ignore_changes = [tags, tags_all]
  }
}

data "aws_iam_policy_document" "github_release_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github_actions.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:${var.github_repository_owner}/${var.github_repository_name}:environment:staging"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:repository_id"
      values   = [var.github_repository_id]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:repository_owner_id"
      values   = [var.github_repository_owner_id]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:ref"
      values   = ["refs/heads/main"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:workflow"
      values   = ["deploy-staging"]
    }
  }
}

resource "aws_iam_role" "github_release" {
  name                 = "aiw-staging-github-release"
  description          = "GitHub Actions role for immutable AIW staging service releases"
  assume_role_policy   = data.aws_iam_policy_document.github_release_assume_role.json
  max_session_duration = 3600

  lifecycle {
    precondition {
      condition     = length(data.aws_iam_policy_document.github_release_assume_role.minified_json) <= 2048
      error_message = "GitHub release trust policy exceeds the default 2,048-character IAM role trust-policy quota."
    }
  }
}

data "aws_iam_policy_document" "github_release_permissions" {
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
    sid = "PublishAndScanStagingImages"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:DescribeImageScanFindings",
      "ecr:DescribeImages",
      "ecr:GetDownloadUrlForLayer",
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

  statement {
    sid     = "RegisterTaggedTaskDefinitions"
    actions = ["ecs:RegisterTaskDefinition"]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-api:*",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-app:*",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-worker:*",
    ]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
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
    sid     = "TagRegisteredTaskDefinitions"
    actions = ["ecs:TagResource"]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-api:*",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-app:*",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-worker:*",
    ]

    condition {
      test     = "StringEquals"
      variable = "ecs:CreateAction"
      values   = ["RegisterTaskDefinition"]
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
    sid     = "ReadStagingServices"
    actions = ["ecs:DescribeServices"]
    resources = [
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-api",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-app",
      "arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-worker",
    ]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }
  }

  statement {
    sid       = "DeployApiService"
    actions   = ["ecs:UpdateService"]
    resources = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-api"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }

    condition {
      test     = "ArnLike"
      variable = "ecs:task-definition"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-api:*"]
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
    sid       = "DeployWorkerService"
    actions   = ["ecs:UpdateService"]
    resources = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-worker"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }

    condition {
      test     = "ArnLike"
      variable = "ecs:task-definition"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-worker:*"]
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
    sid       = "DeployAppService"
    actions   = ["ecs:UpdateService"]
    resources = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:service/aiw-staging/aiw-dedicated-app"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }

    condition {
      test     = "ArnLike"
      variable = "ecs:task-definition"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-app:*"]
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
    sid       = "ListStagingTasks"
    actions   = ["ecs:ListTasks"]
    resources = ["*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }
  }

  statement {
    sid       = "DescribeStagingTasks"
    actions   = ["ecs:DescribeTasks"]
    resources = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task/aiw-staging/*"]

    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = ["arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:cluster/aiw-staging"]
    }
  }

  statement {
    sid     = "PassStagingServiceRoles"
    actions = ["iam:PassRole"]
    resources = [
      "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-execution",
      "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-runtime-task",
      "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-api-task",
      "arn:aws:iam::${var.aws_account_id}:role/aiw-staging-app-task",
    ]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "github_release" {
  name        = "aiw-staging-github-release"
  description = "Publish immutable AIW images and roll out three staging services"
  policy      = data.aws_iam_policy_document.github_release_permissions.json

  lifecycle {
    precondition {
      condition     = length(data.aws_iam_policy_document.github_release_permissions.minified_json) <= 6144
      error_message = "GitHub release permissions exceed the 6,144-character managed-policy limit."
    }
  }
}

resource "aws_iam_role_policy_attachment" "github_release" {
  role       = aws_iam_role.github_release.name
  policy_arn = aws_iam_policy.github_release.arn
}
