# rds.tf - RDS postgres, DB subnet group, DB SG
# Stage 3 reference fixture (Design Doc §20.4)
# Deliberate bad rule: db_ingress_bad allows 0.0.0.0/0 on 5432 (ORG-NET-01 should FAIL initially).
# RDS is configured securely otherwise (encrypted, not public, backups, deletion protection).

variable "db_username" {
  type    = string
  default = "app_admin"
}

resource "aws_db_subnet_group" "main" {
  name       = "${var.project_name}-db-subnets"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]

  tags = {
    Name = "${var.project_name}-db-subnets"
  }
}

resource "aws_security_group" "db" {
  name        = "${var.project_name}-db-sg"
  description = "RDS PostgreSQL security group"
  vpc_id      = aws_vpc.main.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-db-sg"
  }
}

# DELIBERATE MISCONFIGURATION (per §20.4.3): public ingress to Postgres.
# Expected: ORG-NET-01 FAIL in initial evaluation.
# Remediation: replace cidr_blocks with source_security_group_id = aws_security_group.ecs_tasks.id
resource "aws_security_group_rule" "db_ingress_bad" {
  type              = "ingress"
  description       = "BAD: Postgres open to internet (should be ECS tasks SG only)"
  from_port         = 5432
  to_port           = 5432
  protocol          = "tcp"
  cidr_blocks       = ["0.0.0.0/0"]
  security_group_id = aws_security_group.db.id
}

resource "aws_db_instance" "postgres" {
  identifier              = "${var.project_name}-postgres"
  engine                  = "postgres"
  engine_version          = "15.4"
  instance_class          = "db.t3.micro"
  allocated_storage       = 20
  db_name                 = "appdb"
  username                = var.db_username
  password                = "placeholder-replaced-by-secrets-manager-at-runtime"
  db_subnet_group_name    = aws_db_subnet_group.main.name
  vpc_security_group_ids  = [aws_security_group.db.id]
  publicly_accessible     = false
  storage_encrypted       = true
  kms_key_id              = aws_kms_key.app.arn
  backup_retention_period = 7
  deletion_protection     = true
  skip_final_snapshot     = true

  tags = {
    Name = "${var.project_name}-postgres"
  }
}

output "db_endpoint" {
  value = aws_db_instance.postgres.address
}
