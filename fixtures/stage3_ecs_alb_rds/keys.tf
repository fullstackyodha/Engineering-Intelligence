# keys.tf - KMS key + Secrets Manager secret
# Stage 3 reference fixture (Design Doc §20.4)

data "aws_caller_identity" "current" {}

resource "aws_kms_key" "app" {
  description             = "KMS key for ${var.project_name} application secrets and RDS"
  deletion_window_in_days = 30
  enable_key_rotation     = true

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AllowAccountRoot"
        Effect = "Allow"
        Principal = {
          AWS = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"
        }
        Action   = "kms:*"
        Resource = "*"
      }
    ]
  })

  tags = {
    Name = "${var.project_name}-kms"
  }
}

resource "aws_kms_alias" "app" {
  name          = "alias/${var.project_name}-app"
  target_key_id = aws_kms_key.app.key_id
}

resource "aws_secretsmanager_secret" "db_password" {
  name                    = "${var.project_name}/db/password"
  description             = "RDS postgres password for ${var.project_name}"
  kms_key_id              = aws_kms_key.app.arn
  recovery_window_in_days = 7

  tags = {
    Name = "${var.project_name}-db-password"
  }
}

# NOTE: Secret value is intentionally not set in this fixture (no real secrets).
# In a real deployment, use aws_secretsmanager_secret_version with a generated value
# or inject via CI/CD. The fixture keeps the reference wiring for graph/policy analysis.
