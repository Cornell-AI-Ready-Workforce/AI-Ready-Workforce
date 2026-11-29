data "aws_iam_policy_document" "deployment_governance" {
  statement {
    sid = "ManageStagingBudget"
    actions = [
      "budgets:ListTagsForResource",
      "budgets:ModifyBudget",
      "budgets:TagResource",
      "budgets:UntagResource",
      "budgets:ViewBudget",
    ]
    resources = [
      "arn:aws:budgets::${var.aws_account_id}:budget/aiw-staging-monthly",
    ]
  }

  statement {
    sid = "CreateTaggedStagingCostAnomalyResources"
    actions = [
      "ce:CreateAnomalyMonitor",
      "ce:CreateAnomalySubscription",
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
  }

  statement {
    sid = "ManageTaggedStagingCostAnomalyResources"
    actions = [
      "ce:DeleteAnomalyMonitor",
      "ce:DeleteAnomalySubscription",
      "ce:GetAnomalyMonitors",
      "ce:GetAnomalySubscriptions",
      "ce:ListTagsForResource",
      "ce:TagResource",
      "ce:UntagResource",
      "ce:UpdateAnomalyMonitor",
      "ce:UpdateAnomalySubscription",
    ]
    resources = [
      "arn:aws:ce::${var.aws_account_id}:anomalymonitor/*",
      "arn:aws:ce::${var.aws_account_id}:anomalysubscription/*",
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
    sid = "ManageStagingDnsRecords"
    actions = [
      "route53:ChangeResourceRecordSets",
      "route53:GetHostedZone",
      "route53:ListResourceRecordSets",
      "route53:ListTagsForResource",
    ]
    resources = [
      "arn:aws:route53:::hostedzone/${var.route53_zone_id}",
    ]
  }

  statement {
    sid = "ReadRoute53CatalogAndChanges"
    actions = [
      "route53:GetChange",
      "route53:ListHostedZones",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "deployment_governance" {
  name        = "aiw-staging-terraform-governance"
  description = "Restricted budget, anomaly, and DNS permissions for AIW staging Terraform"
  policy      = data.aws_iam_policy_document.deployment_governance.json
}

resource "aws_iam_role_policy_attachment" "deployment_governance" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_governance.arn
}
