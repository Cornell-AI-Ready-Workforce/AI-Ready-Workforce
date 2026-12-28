output "vpc_id" {
  description = "Synthetic staging VPC ID."
  value       = aws_vpc.main.id
}

output "private_subnet_ids" {
  description = "Private ECS subnet IDs."
  value       = [for subnet in aws_subnet.private : subnet.id]
}

output "alb_dns_name" {
  description = "AWS-generated ALB DNS name."
  value       = aws_lb.main.dns_name
}

output "alb_arn" {
  description = "Application Load Balancer ARN."
  value       = aws_lb.main.arn
}

output "https_listener_arn" {
  description = "HTTPS listener ARN."
  value       = aws_lb_listener.https.arn
}

output "app_target_group_arn" {
  description = "App ALB target group ARN."
  value       = aws_lb_target_group.app.arn
}

output "api_target_group_arn" {
  description = "API ALB target group ARN."
  value       = aws_lb_target_group.api.arn
}

output "ecs_cluster_name" {
  description = "ECS cluster name."
  value       = aws_ecs_cluster.main.name
}

output "ecs_cluster_arn" {
  description = "ECS cluster ARN."
  value       = aws_ecs_cluster.main.arn
}

output "api_security_group_id" {
  description = "API task security-group ID."
  value       = aws_security_group.api.id
}

output "app_security_group_id" {
  description = "App task security-group ID."
  value       = aws_security_group.app.id
}

output "worker_security_group_id" {
  description = "Worker task security-group ID."
  value       = aws_security_group.worker.id
}

output "api_awslogs_group_name" {
  description = "CloudWatch Logs group for API tasks."
  value       = aws_cloudwatch_log_group.task["api"].name
}

output "app_awslogs_group_name" {
  description = "CloudWatch Logs group for app tasks."
  value       = aws_cloudwatch_log_group.task["app"].name
}

output "worker_awslogs_group_name" {
  description = "CloudWatch Logs group for worker tasks."
  value       = aws_cloudwatch_log_group.task["worker"].name
}

output "operations_awslogs_group_name" {
  description = "CloudWatch Logs group for one-shot and scheduled operations."
  value       = aws_cloudwatch_log_group.task["operations"].name
}

output "runtime_execution_role_arn" {
  description = "Execution role for long-running app/API/worker tasks."
  value       = aws_iam_role.runtime_execution.arn
}

output "first_boot_execution_role_arn" {
  description = "Execution role that alone can inject migration-owner credentials."
  value       = aws_iam_role.first_boot_execution.arn
}

output "synthetic_staff_execution_role_arn" {
  description = "Execution role limited to the synthetic staff task's runtime database secret."
  value       = aws_iam_role.synthetic_staff_execution.arn
}

output "api_task_role_arn" {
  description = "Task role of the API when single sign-on is enabled."
  value       = aws_iam_role.api_task.arn
}

output "runtime_task_role_arn" {
  description = "Task role for the workers, and for the API while single sign-on is off."
  value       = aws_iam_role.runtime_task.arn
}

output "app_task_role_arn" {
  description = "Task role for the frontend app."
  value       = aws_iam_role.app_task.arn
}

output "first_boot_task_role_arn" {
  description = "Task role for one-shot first-boot checks."
  value       = aws_iam_role.first_boot_task.arn
}

output "synthetic_staff_task_role_arn" {
  description = "Task role limited to the synthetic staff token handoff."
  value       = aws_iam_role.synthetic_staff_task.arn
}

output "database_address" {
  description = "Private PostgreSQL endpoint."
  value       = aws_db_instance.main.address
}

output "rds_instance_arn" {
  description = "RDS PostgreSQL instance ARN."
  value       = aws_db_instance.main.arn
}

output "database_master_secret_arn" {
  description = "RDS-managed migration-owner password secret."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "valkey_primary_endpoint" {
  description = "Private Valkey primary endpoint."
  value       = aws_elasticache_replication_group.main.primary_endpoint_address
}

output "runtime_secret_arns" {
  description = "Secrets Manager containers keyed by logical name."
  value = {
    for name, secret in aws_secretsmanager_secret.runtime : name => secret.arn
  }
}

output "synthetic_staff_token_secret_arn" {
  description = "Operator-readable handoff for the revocable synthetic staging staff token."
  value       = aws_secretsmanager_secret.synthetic_staff_token.arn
}

output "operations_bucket_name" {
  description = "Encrypted operational-artifact bucket."
  value       = aws_s3_bucket.operations.id
}

output "api_ecr_repository_url" {
  description = "Immutable API repository URL; worker images use this repository too."
  value       = aws_ecr_repository.service["api"].repository_url
}

output "app_ecr_repository_url" {
  description = "Immutable app repository URL."
  value       = aws_ecr_repository.service["app"].repository_url
}

output "data_kms_key_arn" {
  description = "KMS key ARN for staging data, ECR, secrets, and operational storage."
  value       = aws_kms_key.data.arn
}

output "alerts_topic_arn" {
  description = "SNS topic for budget and cost-anomaly notifications."
  value       = aws_sns_topic.staging_alerts.arn
}

output "budget_name" {
  description = "AWS monthly staging budget name."
  value       = aws_budgets_budget.staging.name
}

output "eventbridge_scheduler_role_arn" {
  description = "Execution role for the two reviewed staging schedules."
  value       = aws_iam_role.eventbridge_scheduler.arn
}

output "schedule_dlq_kms_key_arn" {
  description = "Customer-managed KMS key encrypting the schedule dead-letter queues."
  value       = aws_kms_key.schedule_dlq.arn
}

output "schedule_dlq_arns" {
  description = "Schedule dead-letter queue ARNs keyed by operation."
  value       = { for name, queue in aws_sqs_queue.schedule_dlq : name => queue.arn }
}

output "scheduled_operation_arns" {
  description = "Created schedule ARNs; empty until scheduled_operations_enabled is true."
  value       = { for name, schedule in aws_scheduler_schedule.operation : name => schedule.arn }
}

output "scheduled_operation_alarm_arns" {
  description = "Job-queue, schedule-DLQ, and enabled nightly audit verification alarm ARNs."
  value = merge(
    { for name, alarm in aws_cloudwatch_metric_alarm.job_queue : name => alarm.arn },
    { for name, alarm in aws_cloudwatch_metric_alarm.schedule_dlq : name => alarm.arn },
    { for alarm in aws_cloudwatch_metric_alarm.audit_verify_missing : "audit_verify_missing" => alarm.arn },
  )
}
