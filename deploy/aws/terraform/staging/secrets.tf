locals {
  runtime_secret_names = toset([
    "analytics-delivery-token",
    "assessment-token-secret",
    "database-url",
    "jwt-signing-keys",
    "litellm-api-key",
    "platform-operator-emails",
    "platform-operator-password",
    "redis-url",
    "runtime-password",
    "role-context-consent-text",
    "session-binding-secret",
  ])
}

resource "aws_secretsmanager_secret" "runtime" {
  for_each = local.runtime_secret_names

  name                    = "aiw/staging/${each.value}"
  kms_key_id              = aws_kms_key.data.arn
  recovery_window_in_days = 0
}

resource "aws_secretsmanager_secret" "synthetic_staff_token" {
  name                    = "aiw/staging/synthetic-staff-token"
  kms_key_id              = aws_kms_key.data.arn
  recovery_window_in_days = 0
}

# Staging exception: the Valkey AUTH token is accepted in KMS-encrypted state,
# so Terraform can assemble this one runtime secret. All other secret
# containers are intentionally value-less and populated outside Terraform.
resource "aws_secretsmanager_secret_version" "valkey_url" {
  secret_id = aws_secretsmanager_secret.runtime["redis-url"].id
  secret_string = format(
    "rediss://:%s@%s:%d/0",
    urlencode(var.valkey_auth_token),
    aws_elasticache_replication_group.main.primary_endpoint_address,
    6379,
  )
}
