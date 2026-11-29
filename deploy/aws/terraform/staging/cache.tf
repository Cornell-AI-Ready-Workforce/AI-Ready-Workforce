resource "aws_elasticache_subnet_group" "main" {
  name       = "${local.name_prefix}-data"
  subnet_ids = [for subnet in aws_subnet.data : subnet.id]
}

resource "aws_elasticache_parameter_group" "main" {
  name   = "${local.name_prefix}-valkey9"
  family = "valkey9"
}

resource "aws_elasticache_replication_group" "main" {
  replication_group_id = "${local.name_prefix}-valkey"
  description          = "AIW synthetic staging rate-limit and queue cache"

  engine               = "valkey"
  engine_version       = "9.1"
  node_type            = "cache.t4g.small"
  port                 = 6379
  parameter_group_name = aws_elasticache_parameter_group.main.name

  num_cache_clusters         = 1
  automatic_failover_enabled = false
  multi_az_enabled           = false

  subnet_group_name  = aws_elasticache_subnet_group.main.name
  security_group_ids = [aws_security_group.cache.id]

  transit_encryption_enabled = true
  transit_encryption_mode    = "required"
  at_rest_encryption_enabled = true
  kms_key_id                 = aws_kms_key.data.arn
  auth_token                 = var.valkey_auth_token
  auth_token_update_strategy = "SET"

  snapshot_retention_limit = 0
  apply_immediately        = true
}
