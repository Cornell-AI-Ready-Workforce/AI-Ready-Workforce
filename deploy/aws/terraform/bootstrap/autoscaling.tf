locals {
  # AWS assigns the last part of a scalable target ARN, so the policies cannot name one service.
  scalable_target_arns = "arn:aws:application-autoscaling:${var.aws_region}:${var.aws_account_id}:scalable-target/*"
}

data "aws_iam_policy_document" "deployment_autoscaling" {
  statement {
    sid = "ReadAutoscaling"
    actions = [
      "application-autoscaling:DescribeScalableTargets",
      "application-autoscaling:DescribeScalingActivities",
      "application-autoscaling:DescribeScalingPolicies",
    ]
    resources = ["*"]
  }

  # A new target has no tags yet, so its request must carry them.
  statement {
    sid       = "CreateServiceAutoscaling"
    actions   = ["application-autoscaling:RegisterScalableTarget"]
    resources = [local.scalable_target_arns]

    condition {
      test     = "StringEquals"
      variable = "application-autoscaling:service-namespace"
      values   = ["ecs"]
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
  }

  # The resource condition stops a tag from claiming the target of another project.
  statement {
    sid       = "TagNewServiceAutoscaling"
    actions   = ["application-autoscaling:TagResource"]
    resources = [local.scalable_target_arns]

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
      test     = "StringEqualsIfExists"
      variable = "aws:ResourceTag/project"
      values   = ["aiw"]
    }

    condition {
      test     = "StringEqualsIfExists"
      variable = "aws:ResourceTag/environment"
      values   = ["staging"]
    }
  }

  statement {
    sid = "ManageServiceAutoscaling"
    actions = [
      "application-autoscaling:DeleteScalingPolicy",
      "application-autoscaling:DeregisterScalableTarget",
      "application-autoscaling:PutScalingPolicy",
      "application-autoscaling:RegisterScalableTarget",
    ]
    resources = [local.scalable_target_arns]

    condition {
      test     = "StringEquals"
      variable = "application-autoscaling:service-namespace"
      values   = ["ecs"]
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
    sid = "MaintainServiceAutoscalingTags"
    actions = [
      "application-autoscaling:ListTagsForResource",
      "application-autoscaling:TagResource",
      "application-autoscaling:UntagResource",
    ]
    resources = [local.scalable_target_arns]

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
    sid = "ManageTargetTrackingAlarms"
    actions = [
      "cloudwatch:DeleteAlarms",
      "cloudwatch:PutMetricAlarm",
    ]
    resources = [
      "arn:aws:cloudwatch:${var.aws_region}:${var.aws_account_id}:alarm:TargetTracking-service/aiw-staging/*",
    ]
  }

  statement {
    sid     = "CreateAutoscalingServiceLinkedRole"
    actions = ["iam:CreateServiceLinkedRole"]
    resources = [
      "arn:aws:iam::${var.aws_account_id}:role/aws-service-role/ecs.application-autoscaling.amazonaws.com/AWSServiceRoleForApplicationAutoScaling_ECSService",
    ]

    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values   = ["ecs.application-autoscaling.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "deployment_autoscaling" {
  name        = "aiw-staging-terraform-autoscaling"
  description = "Autoscaling permissions for the AIW staging ECS services"
  policy      = data.aws_iam_policy_document.deployment_autoscaling.json
}

resource "aws_iam_role_policy_attachment" "deployment_autoscaling" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_autoscaling.arn
}

# The release scale stages read the limits and move them.
data "aws_iam_policy_document" "workload_operator_autoscaling" {
  statement {
    sid       = "ReadAutoscaling"
    actions   = ["application-autoscaling:DescribeScalableTargets"]
    resources = ["*"]
  }

  statement {
    sid       = "MoveServiceLimits"
    actions   = ["application-autoscaling:RegisterScalableTarget"]
    resources = [local.scalable_target_arns]

    condition {
      test     = "StringEquals"
      variable = "application-autoscaling:service-namespace"
      values   = ["ecs"]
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
}

resource "aws_iam_policy" "workload_operator_autoscaling" {
  name        = "aiw-staging-workload-operator-autoscaling"
  description = "Move the autoscaling limits of the AIW staging ECS services"
  policy      = data.aws_iam_policy_document.workload_operator_autoscaling.json
  tags        = local.workload_resource_tags
}

resource "aws_iam_role_policy_attachment" "workload_operator_autoscaling" {
  role       = aws_iam_role.workload_operator.name
  policy_arn = aws_iam_policy.workload_operator_autoscaling.arn
}
