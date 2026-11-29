provider "aws" {
  region              = var.aws_region
  profile             = var.aws_profile
  allowed_account_ids = [var.aws_account_id]

  assume_role {
    role_arn     = var.deployment_role_arn
    session_name = "aiw-staging-terraform"
  }

  default_tags {
    tags = {
      project     = "aiw"
      environment = "staging"
      owner       = var.owner
      managed-by  = "terraform"
    }
  }
}
