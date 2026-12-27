# AWS-01: ALB -> private EC2 via SG-to-SG reference (allowed path)
# Design Doc §18.2 AWS-01

resource "aws_vpc" "aws01" {
  cidr_block = "10.40.0.0/16"
  tags = { Name = "aws01-vpc" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.aws01.id
  cidr_block              = "10.40.1.0/24"
  map_public_ip_on_launch = true
  availability_zone       = "us-east-1a"
  tags = { Name = "aws01-public" }
}

resource "aws_subnet" "private" {
  vpc_id            = aws_vpc.aws01.id
  cidr_block        = "10.40.10.0/24"
  availability_zone = "us-east-1a"
  tags = { Name = "aws01-private" }
}

resource "aws_security_group" "alb_sg" {
  name        = "aws01-alb-sg"
  description = "ALB allows HTTPS from internet"
  vpc_id      = aws_vpc.aws01.id

  ingress {
    description = "HTTPS from internet"
    from_port   = 443
    to_port     = 443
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

resource "aws_security_group" "app_sg" {
  name        = "aws01-app-sg"
  description = "App allows traffic only from ALB SG"
  vpc_id      = aws_vpc.aws01.id

  ingress {
    description     = "App port from ALB only"
    from_port       = 8080
    to_port         = 8080
    protocol        = "tcp"
    security_groups = [aws_security_group.alb_sg.id]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_lb" "app" {
  name               = "aws01-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb_sg.id]
  subnets            = [aws_subnet.public.id]
}

resource "aws_lb_target_group" "app" {
  name     = "aws01-tg"
  port     = 8080
  protocol = "HTTP"
  vpc_id   = aws_vpc.aws01.id
}

resource "aws_instance" "app" {
  ami                    = "ami-0abcdef1234567890"
  instance_type          = "t3.micro"
  subnet_id              = aws_subnet.private.id
  vpc_security_group_ids = [aws_security_group.app_sg.id]
  associate_public_ip_address = false

  tags = {
    Name = "aws01-private-app"
  }
}
