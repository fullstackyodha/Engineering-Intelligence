# AWS-08: ECS task with separated roles, image digest pin, private networking (good pattern)
# Design Doc §18.2 AWS-08

resource "aws_vpc" "aws08" {
  cidr_block = "10.44.0.0/16"
  tags = { Name = "aws08-vpc" }
}

resource "aws_subnet" "private_a" {
  vpc_id            = aws_vpc.aws08.id
  cidr_block        = "10.44.10.0/24"
  availability_zone = "us-east-1a"
  tags = { Name = "aws08-private-a" }
}

resource "aws_subnet" "private_b" {
  vpc_id            = aws_vpc.aws08.id
  cidr_block        = "10.44.11.0/24"
  availability_zone = "us-east-1b"
  tags = { Name = "aws08-private-b" }
}

resource "aws_security_group" "ecs_tasks" {
  name        = "aws08-ecs-tasks-sg"
  description = "ECS tasks - no public ingress"
  vpc_id      = aws_vpc.aws08.id

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecs_cluster" "main" {
  name = "aws08-cluster"
}

resource "aws_iam_role" "execution" {
  name = "aws08-ecs-execution-role"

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
  name = "aws08-ecs-task-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
      Action = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "task_app" {
  name = "aws08-task-app"
  role = aws_iam_role.task.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject"]
      Resource = ["arn:aws:s3:::aws08-app-assets/*"]
    }]
  })
}

resource "aws_cloudwatch_log_group" "app" {
  name              = "/ecs/aws08/app"
  retention_in_days = 30
}

resource "aws_ecs_task_definition" "app" {
  family                   = "aws08-app"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = "256"
  memory                   = "512"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  container_definitions = jsonencode([
    {
      name      = "app"
      image     = "123456789012.dkr.ecr.us-east-1.amazonaws.com/aws08-app@sha256:abcdef0123456789abcdef0123456789abcdef01"
      essential = true
      portMappings = [{ containerPort = 8080, protocol = "tcp" }]
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.app.name
          "awslogs-region"        = "us-east-1"
          "awslogs-stream-prefix" = "app"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "app" {
  name            = "aws08-service"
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
