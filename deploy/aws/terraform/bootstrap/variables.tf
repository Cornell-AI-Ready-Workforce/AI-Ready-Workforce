variable "aws_account_id" {
  description = "Exact AWS account allowed for both provider calls and deployment-role trust."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be exactly 12 digits."
  }
}

variable "aws_region" {
  description = "AWS region holding the staging state and regional resources."
  type        = string
  default     = "us-east-1"
}

variable "aws_profile" {
  description = "Named AWS CLI profile for provider authentication; null uses the ambient environment."
  type        = string
  default     = null
}

variable "owner" {
  description = "Owner tag applied to bootstrap resources."
  type        = string
}

variable "github_repository_owner" {
  description = "GitHub owner login as it appears in the release workflow's OIDC subject."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]+$", var.github_repository_owner))
    error_message = "github_repository_owner must contain only letters, digits, underscores, or hyphens."
  }
}

variable "github_repository_name" {
  description = "GitHub repository name as it appears in the release workflow's OIDC subject."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+$", var.github_repository_name))
    error_message = "github_repository_name must contain only letters, digits, underscores, periods, or hyphens."
  }
}

variable "github_repository_id" {
  description = "Numeric GitHub repository ID required by the release workflow's OIDC trust policy."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.github_repository_id))
    error_message = "github_repository_id must contain only digits."
  }
}

variable "github_repository_owner_id" {
  description = "Numeric GitHub owner ID required by the release workflow's OIDC trust policy."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.github_repository_owner_id))
    error_message = "github_repository_owner_id must contain only digits."
  }
}

variable "state_bucket_name" {
  description = "Globally unique S3 bucket name for Terraform state."
  type        = string
}

variable "route53_zone_id" {
  description = "Existing hosted-zone ID that the staging deployment role may modify."
  type        = string

  validation {
    condition     = can(regex("^Z[A-Z0-9]+$", var.route53_zone_id))
    error_message = "route53_zone_id must be a Route 53 hosted-zone ID beginning with Z."
  }
}

variable "ses_identity_arn" {
  description = "Exact verified SES identity allowed to send staging transactional email."
  type        = string

  validation {
    condition = can(regex(
      "^arn:aws:ses:${var.aws_region}:${var.aws_account_id}:identity/[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$",
      var.ses_identity_arn,
    ))
    error_message = "ses_identity_arn must be an exact SES domain identity ARN in aws_account_id and aws_region."
  }
}

variable "trusted_deployer_principal_arn" {
  description = "Single IAM principal allowed to assume the staging deployment role."
  type        = string

  validation {
    condition = can(regex(
      "^arn:aws:iam::${var.aws_account_id}:(role|user)/[A-Za-z0-9+=,.@_/-]+$",
      var.trusted_deployer_principal_arn,
    ))
    error_message = "trusted_deployer_principal_arn must be an IAM role or user in aws_account_id."
  }
}

variable "sso_enabled" {
  description = "Let the staging task boundary permit tenant single sign-on secrets. Set the same value as the AIW_SSO_ENABLED release setting."
  type        = bool
  default     = false
}

variable "deployment_role_name" {
  description = "Name of the least-purpose deployment role used by staging Terraform."
  type        = string
  default     = "aiw-staging-terraform-deployer"
}
