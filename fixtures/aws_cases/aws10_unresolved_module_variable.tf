# AWS-10: Unresolved module/variable references (insufficient evidence / unresolved refs)
# Design Doc §18.2 AWS-10
# This fixture intentionally uses undeclared variables and a module with no local source
# to exercise the parser's unresolved-reference handling and INSUFFICIENT_EVIDENCE reporting.

# Intentionally no variable "environment" / "db_instance_class" / "allowed_cidr" declarations.

resource "aws_db_instance" "app" {
  identifier        = "aws10-${var.environment}-db"
  engine            = "postgres"
  instance_class    = var.db_instance_class
  allocated_storage = var.db_allocated_storage
  db_name           = "appdb"
  username          = "app_admin"
  password          = var.db_password

  # References to module outputs that cannot be resolved statically in this fixture
  db_subnet_group_name   = module.network.db_subnet_group_name
  vpc_security_group_ids = [module.network.db_security_group_id]

  publicly_accessible = var.publicly_accessible
  storage_encrypted   = var.storage_encrypted

  # Unknown/indirect setting
  backup_retention_period = local.backup_retention
  skip_final_snapshot     = true
}

module "network" {
  source = "git::https://example.invalid/terraform-modules/network.git?ref=v1.0.0"

  environment = var.environment
  cidr_block  = var.vpc_cidr
}

resource "aws_security_group_rule" "db_ingress" {
  type              = "ingress"
  from_port         = 5432
  to_port           = 5432
  protocol          = "tcp"
  cidr_blocks       = [var.allowed_cidr]
  security_group_id = module.network.db_security_group_id
}

# Local references also unresolved (no locals block defined)
output "db_endpoint" {
  value = aws_db_instance.app.address
}
