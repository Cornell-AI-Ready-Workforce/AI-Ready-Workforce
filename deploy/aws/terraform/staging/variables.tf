variable "aws_account_id" {
  description = "Exact AWS account allowed for staging provider operations."
  type        = string

  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be exactly 12 digits."
  }
}

variable "aws_region" {
  description = "AWS region for staging resources."
  type        = string
  default     = "us-east-1"
}

variable "aws_profile" {
  description = "Named AWS CLI profile for provider source credentials; null uses the ambient environment."
  type        = string
  default     = null
}

variable "deployment_role_arn" {
  description = "Bootstrap-created deployment role assumed for all staging resource API calls."
  type        = string

  validation {
    condition = can(regex(
      "^arn:aws:iam::${var.aws_account_id}:role/aiw-staging-[A-Za-z0-9+=,.@_/-]+$",
      var.deployment_role_arn,
    ))
    error_message = "deployment_role_arn must be an aiw-staging role in aws_account_id."
  }
}

variable "owner" {
  description = "Owner tag applied to staging resources."
  type        = string
}

variable "vpc_cidr" {
  description = "CIDR for the synthetic staging VPC."
  type        = string
  default     = "10.42.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.vpc_cidr))
    error_message = "vpc_cidr must be a valid IPv4 CIDR."
  }
}

variable "alb_ingress_cidrs" {
  description = "Operator CIDRs allowed to reach the staging ALB. Null discovers the current operator IPv4 address."
  type        = set(string)
  default     = null
  nullable    = true

  validation {
    condition = var.alb_ingress_cidrs == null ? true : alltrue([
      for cidr in var.alb_ingress_cidrs :
      # 0.0.0.0/0 is the public-launch mode (owner decision).
      # Other CIDRs are restricted to operator access.
      cidr == "0.0.0.0/0" || (
        can(cidrnetmask(cidr)) &&
        try(tonumber(split("/", cidr)[1]) >= 24, false)
      )
    ])
    error_message = "ALB ingress must be 0.0.0.0/0 (public launch) or valid IPv4 CIDRs with a /24 or narrower prefix."
  }
}

variable "public_alb_ingress_enabled" {
  description = "Allow public IPv4 access to the staging ALB; application credentials remain required for protected routes."
  type        = bool
  default     = false

  validation {
    condition     = !var.public_alb_ingress_enabled || var.alb_ingress_cidrs == null
    error_message = "public_alb_ingress_enabled cannot be combined with explicit alb_ingress_cidrs."
  }
}

variable "route53_zone_id" {
  description = "Existing public Route 53 hosted-zone ID for the staging records."
  type        = string
}

variable "app_domain_name" {
  description = "Fully qualified staging application hostname."
  type        = string
}

variable "api_domain_name" {
  description = "Fully qualified staging API hostname."
  type        = string
}

variable "acm_certificate_arn" {
  description = "Existing ACM certificate ARN covering both staging hostnames, the wildcard tenant hostname under app_domain_name, and the parent-domain wildcard when app_domain_name starts with app."
  type        = string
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

variable "cost_anomaly_threshold_usd" {
  description = "Immediate SNS alert threshold for absolute anomaly impact."
  type        = number
  default     = 20

  validation {
    condition     = var.cost_anomaly_threshold_usd > 0
    error_message = "cost_anomaly_threshold_usd must be positive."
  }
}

variable "alert_notification_email" {
  description = "Operator email that must confirm the staging SNS alert subscription after apply."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_notification_email))
    error_message = "alert_notification_email must be a valid email address."
  }
}

variable "database_name" {
  description = "Initial PostgreSQL database name."
  type        = string
  default     = "aiw"
}

variable "database_owner_username" {
  description = "Migration-owner username; its password is generated and held by RDS."
  type        = string
  default     = "aiw_owner"
}

variable "valkey_auth_token" {
  description = "Valkey AUTH token. This staging-only exception is stored in KMS-encrypted Terraform state."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[A-Za-z0-9!&#$^<>-]{16,128}$", var.valkey_auth_token))
    error_message = "valkey_auth_token must be 16-128 alphanumeric characters or the supported !&#$^<>- symbols."
  }
}

variable "dedicated_tenant_id" {
  description = "Exact synthetic staging tenant used for job-queue alarm dimensions."
  type        = string

  validation {
    condition     = can(regex("^org_[A-Za-z0-9_-]+$", var.dedicated_tenant_id))
    error_message = "dedicated_tenant_id must be an explicit organization ID beginning with org_."
  }
}

variable "scheduled_operations_enabled" {
  description = "Create enabled schedules only after exact registered task-definition revisions are supplied."
  type        = bool
  default     = false

  validation {
    condition = !var.scheduled_operations_enabled || (
      var.audit_task_definition_arn != null &&
      var.analytics_delivery_task_definition_arn != null
    )
    error_message = "scheduled_operations_enabled requires exact audit and analytics task-definition revision ARNs."
  }
}

variable "audit_task_definition_arn" {
  description = "Exact registered revision ARN for the nightly audit task; required when schedules are enabled."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition = var.audit_task_definition_arn == null || can(regex(
      "^arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-audit-verify:[0-9]+$",
      var.audit_task_definition_arn,
    ))
    error_message = "audit_task_definition_arn must be an exact aiw-dedicated-audit-verify revision ARN in this account and region."
  }
}

variable "analytics_delivery_task_definition_arn" {
  description = "Exact registered revision ARN for hourly analytics delivery; required when schedules are enabled."
  type        = string
  default     = null
  nullable    = true

  validation {
    condition = var.analytics_delivery_task_definition_arn == null || can(regex(
      "^arn:aws:ecs:${var.aws_region}:${var.aws_account_id}:task-definition/aiw-dedicated-analytics-delivery:[0-9]+$",
      var.analytics_delivery_task_definition_arn,
    ))
    error_message = "analytics_delivery_task_definition_arn must be an exact aiw-dedicated-analytics-delivery revision ARN in this account and region."
  }
}

variable "sso_enabled" {
  description = "Let the API task role read tenant single sign-on secrets. Set the same value as the AIW_SSO_ENABLED release setting."
  type        = bool
  default     = false
}

variable "service_autoscaling_enabled" {
  description = "Let Application Auto Scaling set the ECS service counts. Enable it after first boot has created the services."
  type        = bool
  default     = false
}
