# AWS-02: Public EC2 instance with open security group port (bad exposure)
# Design Doc §18.2 AWS-02

resource "aws_vpc" "aws02" {
  cidr_block = "10.41.0.0/16"
  tags = { Name = "aws02-vpc" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.aws02.id
  cidr_block              = "10.41.1.0/24"
  map_public_ip_on_launch = true
  availability_zone       = "us-east-1a"
  tags = { Name = "aws02-public" }
}

resource "aws_security_group" "open_ssh" {
  name        = "aws02-open-ssh-sg"
  description = "Bad: SSH open to the world on a public instance"
  vpc_id      = aws_vpc.aws02.id

  ingress {
    description = "SSH from anywhere - MISCONFIGURATION"
    from_port   = 22
    to_port     = 22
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

resource "aws_instance" "public_bastion" {
  ami                         = "ami-0abcdef1234567890"
  instance_type               = "t3.micro"
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.open_ssh.id]
  associate_public_ip_address = true

  tags = {
    Name = "aws02-public-open-ssh"
  }
}
