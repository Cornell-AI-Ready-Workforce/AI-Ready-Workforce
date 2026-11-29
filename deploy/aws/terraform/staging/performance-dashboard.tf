locals {
  performance_operations = [
    { service = "aiw-browser", operation = "workspace.ready", title = "Workspace ready" },
    { service = "aiw-browser", operation = "workspace.tab", title = "Workspace tab" },
    { service = "aiw-browser", operation = "workspace.file", title = "File preview" },
    { service = "aiw-browser", operation = "workspace.save", title = "Save confirmation" },
    { service = "aiw-browser", operation = "workspace.sheet", title = "Workbook sheet" },
    { service = "aiw-browser", operation = "assistant.first_response", title = "Assistant first response" },
    { service = "aiw-browser", operation = "assistant.complete", title = "Assistant completion" },
    { service = "aiw-browser", operation = "assessment.results", title = "Submission to results" },
    { service = "aiw-browser", operation = "feedback.ready", title = "Feedback ready" },
    { service = "aiw-browser", operation = "organization.ready", title = "Organization dashboard ready" },
    { service = "aiw-app", operation = "next.proxy", title = "Next.js proxy" },
    { service = "aiw-app", operation = "next.upstream", title = "Next.js upstream response headers" },
  ]
}

resource "aws_cloudwatch_dashboard" "performance" {
  dashboard_name = "${local.name_prefix}-performance"
  dashboard_body = jsonencode({
    widgets = concat([
      for index, operations in [slice(local.performance_operations, 0, 10), slice(local.performance_operations, 10, 12)] : {
        type = "metric", x = index * 12, y = 0, width = 12, height = 6
        properties = {
          title  = index == 0 ? "Workspace successful latency" : "Request successful latency"
          region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([
            for item in operations : [
              for stat in ["p50", "p95"] :
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "ok", { stat = stat, label = "${item.title}: ${stat}" }]
            ]
          ]...)
          yAxis = { left = { min = 0, label = "Seconds", showUnits = false } }
        }
      }
      ], [
      {
        type = "metric", x = 0, y = 6, width = 12, height = 6
        properties = {
          title = "Operation sample counts", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([
            for index, item in local.performance_operations : [
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "ok", { stat = "SampleCount", id = "ok${index}", visible = false }],
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "error", { stat = "SampleCount", id = "err${index}", visible = false }],
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "cancelled", { stat = "SampleCount", id = "cancel${index}", visible = false }],
              [{ expression = "SUM([ok${index},err${index},cancel${index}])", id = "count${index}", label = item.title }],
            ]
          ]...)
          yAxis = { left = { min = 0 } }
        }
      },
      {
        type = "metric", x = 12, y = 6, width = 12, height = 6
        properties = {
          title = "Operation failure rates", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([
            for index, item in local.performance_operations : [
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "ok", { stat = "SampleCount", id = "ok${index}", visible = false }],
              ["AIW/Service", "aiw.operation.duration", "service.name", item.service, "operation", item.operation, "outcome", "error", { stat = "SampleCount", id = "err${index}", visible = false }],
              [{ expression = "IF(FILL(ok${index},0)+FILL(err${index},0)>0,100*FILL(err${index},0)/(FILL(ok${index},0)+FILL(err${index},0)))", id = "rate${index}", label = item.title }],
            ]
          ]...)
          yAxis = { left = { min = 0, max = 100, label = "Percent", showUnits = false } }
        }
      },
      {
        type = "metric", x = 0, y = 12, width = 12, height = 6
        properties = {
          title = "API and worker operation means", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([
            for service in ["aiw-api", "aiw-worker"] : [
              for operation in ["db.pool.acquire", "db.query", "db.transaction", "db.commit", "job.queue", "job.execute", "provider.call"] :
              ["AIW/Service", "aiw.operation.duration", "service.name", service, "operation", operation, "outcome", "ok", { stat = "Average", label = "${service}: ${operation}" }]
            ]
          ]...)
          yAxis = { left = { min = 0, label = "Seconds", showUnits = false } }
        }
      },
      {
        type = "metric", x = 12, y = 12, width = 12, height = 6
        properties = {
          title = "Database connections and CPU", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = [
            ["AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Maximum" }],
            ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average", yAxis = "right" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 18, width = 24, height = 6
        properties = {
          title = "Service CPU and memory", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([
            for service in ["api", "app", "worker"] : [
              for metric in ["CPUUtilization", "MemoryUtilization"] :
              ["AWS/ECS", metric, "ClusterName", aws_ecs_cluster.main.name, "ServiceName", "aiw-dedicated-${service}", { stat = "Average", label = "${service}: ${metric}" }]
            ]
          ]...)
          yAxis = { left = { min = 0, label = "Percent", showUnits = false } }
        }
      },
      {
        type = "metric", x = 0, y = 24, width = 12, height = 6
        properties = {
          title = "Database active sessions", region = var.aws_region, period = 60, view = "timeSeries"
          metrics = [for metric in ["DBLoad", "DBLoadCPU", "DBLoadNonCPU"] :
            ["AWS/RDS", metric, "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average" }]
          ]
        }
      },
      {
        type = "metric", x = 12, y = 24, width = 12, height = 6
        properties = {
          title = "Database blocked transactions and deadlocks", region = var.aws_region, period = 60, view = "timeSeries"
          metrics = [
            [{ expression = "DB_PERF_INSIGHTS('RDS','${aws_db_instance.main.resource_id}','db.Transactions.blocked_transactions.avg')", label = "Blocked transactions", id = "blocked" }],
            [{ expression = "DB_PERF_INSIGHTS('RDS','${aws_db_instance.main.resource_id}','db.Concurrency.deadlocks.avg')", label = "Deadlocks per minute", id = "deadlocks", yAxis = "right" }],
          ]
        }
      },
      {
        type = "metric", x = 0, y = 30, width = 12, height = 6
        properties = {
          title = "Database storage latency and queue", region = var.aws_region, period = 60, view = "timeSeries"
          metrics = [
            ["AWS/RDS", "ReadLatency", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average" }],
            ["AWS/RDS", "WriteLatency", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average" }],
            ["AWS/RDS", "DiskQueueDepth", "DBInstanceIdentifier", aws_db_instance.main.identifier, { stat = "Average", yAxis = "right" }],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 30, width = 12, height = 6
        properties = {
          title   = "Queries per request by route", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = [[{ expression = "SEARCH('{AIW/Service,service.name,http.route,http.request.method,outcome} MetricName=\"aiw.db.queries_per_request\"', 'Average', 300)", id = "queries" }]]
          yAxis   = { left = { min = 0, label = "Queries", showUnits = false } }
        }
      },
      {
        type = "metric", x = 0, y = 36, width = 12, height = 6
        properties = {
          title = "Core Web Vitals p75: loading and interaction", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = concat([for page in ["workspace", "feedback", "organization", "results"] : [
            for vital in ["lcp", "inp"] : ["AIW/Service", "aiw.web_vital.${vital}", "service.name", "aiw-browser", "page", page, { stat = "p75", label = "${page}: ${vital}" }]
          ]]...)
          yAxis = { left = { min = 0, label = "Seconds", showUnits = false } }
        }
      },
      {
        type = "metric", x = 12, y = 36, width = 12, height = 6
        properties = {
          title = "Core Web Vitals p75: layout shift", region = var.aws_region, period = 300, view = "timeSeries"
          metrics = [for page in ["workspace", "feedback", "organization", "results"] :
            ["AIW/Service", "aiw.web_vital.cls", "service.name", "aiw-browser", "page", page, { stat = "p75", label = page }]
          ]
          yAxis = { left = { min = 0, label = "Score", showUnits = false } }
        }
      },
    ])
  })
}

output "performance_dashboard_name" {
  value = aws_cloudwatch_dashboard.performance.dashboard_name
}
