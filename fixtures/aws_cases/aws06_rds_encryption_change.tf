# AWS-06: RDS encryption change scenario (before/after represented as "desired" encrypted config)
# Design Doc §18.2 AWS-06
# This snippet represents the post-change (desired) state: encryption enabled with KMS key.
# A test harness can compare against a "before" variant with storage_encrypted=false to
# exercise plan-impact / replacement-risk detection (encryption toggle typically forces replacement).

resource "aws_vpc" "aws06" {
  cidr_block = "10.43.0.0/16"
  tags = { Name = "aws06-vpc" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.aws06.id
  cidr_block        = "10.43.1.0/24"
  availability_zone = "us-east-1a"
  tags = { Name = "aws06-private-a" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.aws06.id
  cidr_block        = "10.43.2.0/24"
  availability_zone = "us-east-1b"
  tags = { Name = "aws06-private-b" }
}

resource "aws_db_subnet_group" "aws06" {
  name       = "aws06-db-subnets"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

resource "aws_kms_key" "rds" {
  description             = "KMS key for aws06 RDS encryption"
  deletion_window_in_days = 30
  enable_key_rotation     = true
}

resource "aws_security_group" "db" {
  name        = "aws06-db-sg"
  description = "DB SG restricted to app tier"
  vpc_id      = aws_vpc.aws06.id

  ingress {
    description = "Postgres from app tier CIDR"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["10.43.10.0/24"]
  }
}

# Desired (post-change) state: encryption enabled.
# NOTE: Changing storage_encrypted from false->true on an existing aws_db_instance
# forces replacement in Terraform/AWS; remediation planner must flag this.
resource "aws_db_instance" "postgres" {
  identifier             = "aws06-postgres"
  engine                 = "postgres"
  engine_version         = "15.4"
  instance_class         = "db.t3.micro"
  allocated_storage      = 20
  db_name                = "appdb"
  username               = "app_admin"
  password               = "not-a-real-password"
  db_subnet_group_name   = aws_db_subnet_group.aws06.name
  vpc_security_group_ids = [aws_security_group.db.id]

  publicly_accessible     = false
  storage_encrypted       = true
  kms_key_id              = aws_kms_key.rds.arn
  backup_retention_period = 7
  skip_final_snapshot     = true
}
