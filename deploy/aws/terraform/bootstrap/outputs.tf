output "state_bucket_name" {
  description = "S3 bucket used by the staging Terraform backend."
  value       = aws_s3_bucket.terraform_state.id
}

output "state_kms_key_arn" {
  description = "KMS key used to encrypt Terraform state."
  value       = aws_kms_key.terraform_state.arn
}

output "deployment_role_arn" {
  description = "Restricted role staging Terraform assumes."
  value       = aws_iam_role.deployment.arn
}

output "workload_operator_role_arn" {
  description = "Least-privilege human-assumable principal for staging live-gate workload operations."
  value       = aws_iam_role.workload_operator.arn
}

output "github_release_role_arn" {
  description = "GitHub Actions principal restricted to immutable staging service releases."
  value       = aws_iam_role.github_release.arn
}

output "staging_task_permissions_boundary_arn" {
  description = "Permissions boundary required on every staging ECS role."
  value       = aws_iam_policy.staging_task_boundary.arn
}

output "ci_github_connection_arn" {
  description = "Approve this PENDING GitHub connection before creating the CI runner webhook."
  value       = var.enable_codebuild_ci_runner ? aws_codeconnections_connection.ci_github[0].arn : null
}

output "ci_github_connection_console_url" {
  description = "Open the CI GitHub connection and complete its pending authorization."
  value       = var.enable_codebuild_ci_runner ? "https://${var.aws_region}.console.aws.amazon.com/codesuite/settings/connections?region=${var.aws_region}" : null
}
