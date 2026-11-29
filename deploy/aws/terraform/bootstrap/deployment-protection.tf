data "aws_iam_policy_document" "deployment_protection" {
  statement {
    sid = "ManageStagingWebAcl"
    actions = [
      "wafv2:CreateWebACL",               # Create the ALB ACL with managed rule groups.
      "wafv2:GetWebACL",                  # Refresh ACL state and its update lock token.
      "wafv2:UpdateWebACL",               # Reconcile rules and visibility settings.
      "wafv2:DeleteWebACL",               # Remove the ACL during teardown.
      "wafv2:TagResource",                # Apply provider default tags.
      "wafv2:UntagResource",              # Remove tags no longer configured.
      "wafv2:ListTagsForResource",        # Refresh ACL tags.
      "wafv2:AssociateWebACL",            # Attach the ACL to the ALB.
      "wafv2:DisassociateWebACL",         # Detach the ACL during teardown.
      "wafv2:PutLoggingConfiguration",    # Set the destination and BLOCK/COUNT filter.
      "wafv2:GetLoggingConfiguration",    # Refresh logging configuration.
      "wafv2:DeleteLoggingConfiguration", # Remove logging before deleting the ACL.
    ]
    resources = [
      "arn:aws:wafv2:${var.aws_region}:${var.aws_account_id}:regional/webacl/aiw-staging-*/*",
      # CreateWebACL and UpdateWebACL also authorize referenced managed groups.
      "arn:aws:wafv2:${var.aws_region}:${var.aws_account_id}:regional/managedruleset/*/*",
    ]
  }

  statement {
    sid = "ReadWebAclAssociation"
    # The call carries only the ALB ARN, so IAM authorizes it against the
    # regional ACL wildcard, not the ACL name.
    actions   = ["wafv2:GetWebACLForResource"]
    resources = ["arn:aws:wafv2:${var.aws_region}:${var.aws_account_id}:regional/webacl/*/*"]
  }

  statement {
    sid = "ReadWafCatalog"
    actions = [
      "wafv2:ListWebACLs",               # Discover regional ACLs for reconciliation.
      "wafv2:ListLoggingConfigurations", # Discover regional ACL log destinations.
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageProtectionLogDelivery"
    actions = [
      "logs:CreateLogDelivery",        # WAF CloudWatch Logs delivery setup.
      "logs:DeleteLogDelivery",        # WAF delivery teardown.
      "logs:GetLogDelivery",           # Read a delivery configuration.
      "logs:UpdateLogDelivery",        # Reconcile the delivery destination.
      "logs:ListLogDeliveries",        # Discover existing deliveries.
      "logs:PutResourcePolicy",        # Let the delivery service write WAF logs.
      "logs:DescribeResourcePolicies", # Inspect the delivery resource policy.
      "logs:DescribeLogGroups",        # Resolve the WAF destination log group.
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageRegistryScanning"
    actions = [
      "ecr:PutRegistryScanningConfiguration", # Enable enhanced scan-on-push for aiw-*.
      "ecr:GetRegistryScanningConfiguration", # Refresh registry scan settings.
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageInspectorScanning"
    actions = [
      "inspector2:Enable",                 # ECR enables Inspector enhanced scanning.
      "inspector2:Disable",                # ECR disables it when restoring basic scanning.
      "inspector2:ListAccountPermissions", # ECR checks account scanning permissions.
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "CreateAndListGuardDutyDetectors"
    actions = [
      "guardduty:CreateDetector", # Enable the regional detector.
      "guardduty:ListDetectors",  # Discover an existing detector before import.
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.aws_region]
    }
  }

  statement {
    sid = "ManageGuardDutyDetector"
    # Provider 6.64.0 manages detector features with GetDetector/UpdateDetector;
    # GuardDuty has no GetDetectorFeatures or UpdateDetectorFeature IAM action.
    actions = [
      "guardduty:GetDetector",         # Read detector configuration and features.
      "guardduty:UpdateDetector",      # Set publishing frequency and feature states.
      "guardduty:DeleteDetector",      # Remove the detector during teardown.
      "guardduty:TagResource",         # Apply detector tags.
      "guardduty:UntagResource",       # Remove obsolete detector tags.
      "guardduty:ListTagsForResource", # Refresh detector tags.
    ]
    resources = ["arn:aws:guardduty:${var.aws_region}:${var.aws_account_id}:detector/*"]
  }

  statement {
    sid = "ManageStagingEventRules"
    actions = [
      "events:PutRule",             # Create or update the finding severity filter.
      "events:DeleteRule",          # Remove the rule during teardown.
      "events:DescribeRule",        # Refresh the rule configuration.
      "events:EnableRule",          # Enable finding delivery.
      "events:DisableRule",         # Disable finding delivery.
      "events:PutTargets",          # Set the SNS target and input transformer.
      "events:RemoveTargets",       # Detach the target before rule deletion.
      "events:ListTargetsByRule",   # Refresh target configuration.
      "events:TagResource",         # Apply rule tags.
      "events:UntagResource",       # Remove obsolete rule tags.
      "events:ListTagsForResource", # Refresh rule tags.
    ]
    resources = ["arn:aws:events:${var.aws_region}:${var.aws_account_id}:rule/aiw-staging-*"]
  }
}

resource "aws_iam_policy" "deployment_protection" {
  name        = "aiw-staging-terraform-protection"
  description = "Restricted WAF, image-scanning, and GuardDuty permissions for AIW staging Terraform"
  policy      = data.aws_iam_policy_document.deployment_protection.json

  lifecycle {
    precondition {
      condition     = length(data.aws_iam_policy_document.deployment_protection.minified_json) <= 6144
      error_message = "AIW staging protection policy exceeds the AWS managed-policy size quota."
    }
  }
}

resource "aws_iam_role_policy_attachment" "deployment_protection" {
  role       = aws_iam_role.deployment.name
  policy_arn = aws_iam_policy.deployment_protection.arn
}
