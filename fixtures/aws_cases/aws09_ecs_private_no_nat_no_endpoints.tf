# AWS-09: ECS tasks in private subnets with no NAT and no VPC endpoints (reachability risk)
# Design Doc §18.2 AWS-09
# Expected: tasks cannot pull images / reach AWS APIs without NAT or endpoints; static analysis
# should flag missing egress path / missing VPC endpoints as INSUFFICIENT_EVIDENCE or risk.

resource "aws_vpc" "aws09" {
  cidr_block           = "10.45.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags = { Name = "aws09-vpc" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.aws09.id
  cidr_block        = "10.45.10.0/24"
  availability_zone = "us-east-1a"
  tags = { Name = "aws09-private-a" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.aws09.id
  cidr_block        = "10.45.11.0/24"
  availability_zone = "us-east-1b"
  tags = { Name = "aws09-private-b" }
}

# Private route table with NO NAT route and no IGW route
resource "aws_route_table" "private_only" {
  vpc_id = aws_vpc.aws09.id

  tags = {
    Name = "aws09-private-only-rt"
  }
}

resource "aws_route_table_association" "private_a" {
  subnet_id      = aws_subnet.private_a.id
  route_table_id = aws_route_table.private_only.id
}

resource "aws_route_table_association" "private_b" {
  subnet_id      = aws_subnet.private_b.id
  route_table_id = aws_route_table.private_only.id
}

resource "aws_security_group" "ecs_tasks" {
  name        = "aws09-ecs-tasks-sg"
  description = "ECS tasks isolated"
  vpc_id      = aws_vpc.aws09.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecs_cluster" "main" {
  name = "aws09-cluster"
}

resource "aws_iam_role" "execution" {
  name = "aws09-ecs-execution-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role" "task" {
  name = "aws09-ecs-task-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_ecs_task_definition" "app" {
  family                   = "aws09-app"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  container_definitions = jsonencode([
    {
      name      = "app"
      image     = "123456789012.dkr.ecr.us-east-1.amazonaws.com/aws09-app@sha256:9999999999abcdef0123456789abcdef01234567"
      essential = true
    }
  ])
}

resource "aws_ecs_service" "app" {
  name            = "aws09-service"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.app.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = [aws_subnet.private_a.id, aws_subnet.private_b.id]
    security_groups  = [aws_security_group.ecs_tasks.id]
    assign_public_ip = false
  }
}

# NOTE: No aws_nat_gateway, no aws_vpc_endpoint for ecr.api/ecr.dkr/s3/logs/secretsmanager.
# This is intentionally broken to exercise reachability/egress reasoning.
