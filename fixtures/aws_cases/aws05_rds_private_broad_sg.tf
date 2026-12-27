# AWS-05: RDS publicly_accessible=false but security group allows broad DB ingress (network misconfig)
# Design Doc §18.2 AWS-05

resource "aws_vpc" "aws05" {
  cidr_block = "10.42.0.0/16"
  tags = { Name = "aws05-vpc" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.aws05.id
  cidr_block        = "10.42.1.0/24"
  availability_zone = "us-east-1a"
  tags = { Name = "aws05-private-a" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.aws05.id
  cidr_block        = "10.42.2.0/24"
  availability_zone = "us-east-1b"
  tags = { Name = "aws05-private-b" }
}

resource "aws_db_subnet_group" "aws05" {
  name       = "aws05-db-subnets"
  subnet_ids = [aws_subnet.private_a.id, aws_subnet.private_b.id]
}

resource "aws_security_group" "db" {
  name        = "aws05-db-sg"
  description = "DB SG with overly broad ingress"
  vpc_id      = aws_vpc.aws05.id

  ingress {
    description = "Postgres from anywhere - bad even though RDS is not publicly accessible"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_db_instance" "postgres" {
  identifier             = "aws05-postgres"
  engine                 = "postgres"
  engine_version         = "15.4"
  instance_class         = "db.t3.micro"
  allocated_storage      = 20
  db_name                = "appdb"
  username               = "app_admin"
  password               = "not-a-real-password"
  db_subnet_group_name   = aws_db_subnet_group.aws05.name
  vpc_security_group_ids = [aws_security_group.db.id]

  publicly_accessible     = false
  storage_encrypted       = true
  backup_retention_period = 7
  skip_final_snapshot     = true
}
