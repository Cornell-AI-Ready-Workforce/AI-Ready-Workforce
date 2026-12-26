# Application Auto Scaling owns the desired count of the ECS services. The services are not in Terraform:
# first boot creates them, and deploys change only the task definition.

locals {
  capacity         = jsondecode(file("${path.module}/../../capacity.json"))
  autoscaled       = var.service_autoscaling_enabled ? local.ecs_service_names : {}
  autoscaled_cpu   = var.service_autoscaling_enabled ? { api = 50, app = 60 } : {}
  autoscaled_queue = var.service_autoscaling_enabled ? 1 : 0
}

resource "aws_appautoscaling_target" "service" {
  for_each = local.autoscaled

  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${each.value}"
  min_capacity       = local.capacity.rest[each.key]
  max_capacity       = local.capacity.max[each.key]

  lifecycle {
    # The release scale stages move the limits for a study. An unrelated apply must not move them back.
    ignore_changes = [min_capacity, max_capacity]
  }
}

resource "aws_appautoscaling_policy" "cpu" {
  for_each = local.autoscaled_cpu

  name               = "${local.name_prefix}-${each.key}-cpu"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.service[each.key].service_namespace
  scalable_dimension = aws_appautoscaling_target.service[each.key].scalable_dimension
  resource_id        = aws_appautoscaling_target.service[each.key].resource_id

  target_tracking_scaling_policy_configuration {
    target_value       = each.value
    scale_out_cooldown = 60
    scale_in_cooldown  = 600

    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}

resource "aws_appautoscaling_policy" "worker_add" {
  count = local.autoscaled_queue

  name               = "${local.name_prefix}-worker-queue-wait-add"
  policy_type        = "StepScaling"
  service_namespace  = aws_appautoscaling_target.service["worker"].service_namespace
  scalable_dimension = aws_appautoscaling_target.service["worker"].scalable_dimension
  resource_id        = aws_appautoscaling_target.service["worker"].resource_id

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    metric_aggregation_type = "Maximum"
    cooldown                = 120

    # Bounds are seconds above the alarm threshold: at least 60 seconds, then at least 180.
    step_adjustment {
      metric_interval_lower_bound = 0
      metric_interval_upper_bound = 120
      scaling_adjustment          = 1
    }
    step_adjustment {
      metric_interval_lower_bound = 120
      scaling_adjustment          = 2
    }
  }
}

resource "aws_appautoscaling_policy" "worker_remove" {
  count = local.autoscaled_queue

  name               = "${local.name_prefix}-worker-queue-wait-remove"
  policy_type        = "StepScaling"
  service_namespace  = aws_appautoscaling_target.service["worker"].service_namespace
  scalable_dimension = aws_appautoscaling_target.service["worker"].scalable_dimension
  resource_id        = aws_appautoscaling_target.service["worker"].resource_id

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    metric_aggregation_type = "Maximum"
    cooldown                = 600

    step_adjustment {
      metric_interval_upper_bound = 0
      scaling_adjustment          = -1
    }
  }
}

# Every worker publishes the age of the oldest waiting job each minute, and zero when none waits.
# Missing data changes nothing here; the job-queue-pending-age alarm pages for it.
resource "aws_cloudwatch_metric_alarm" "worker_queue_wait_long" {
  count = local.autoscaled_queue

  alarm_name          = "${local.name_prefix}-worker-queue-wait-long"
  alarm_description   = "Adds a worker: the oldest waiting job is at least 60 seconds old"
  namespace           = "AIW/JobQueue"
  metric_name         = "OldestPendingAge"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 60
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.worker_add[0].arn]
}

resource "aws_cloudwatch_metric_alarm" "worker_queue_wait_short" {
  count = local.autoscaled_queue

  alarm_name          = "${local.name_prefix}-worker-queue-wait-short"
  alarm_description   = "Removes a worker above the minimum: no job waited 10 seconds in the last 15 minutes"
  namespace           = "AIW/JobQueue"
  metric_name         = "OldestPendingAge"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 15
  threshold           = 10
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.worker_remove[0].arn]
}
