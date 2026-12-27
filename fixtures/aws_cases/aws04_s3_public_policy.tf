# AWS-04: S3 bucket with public bucket policy (Principal "*") - misconfiguration
# Design Doc §18.2 AWS-04

resource "aws_s3_bucket" "public_assets" {
  bucket = "aws04-public-assets-bucket"
}

resource "aws_s3_bucket_public_access_block" "public_assets" {
  bucket = aws_s3_bucket.public_assets.id

  # Weakened controls - allows public policy to take effect
  block_public_acls       = false
  block_public_policy     = false
  ignore_public_acls      = false
  restrict_public_buckets = false
}

resource "aws_s3_bucket_policy" "public_read" {
  bucket = aws_s3_bucket.public_assets.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "PublicReadGetObject"
        Effect    = "Allow"
        Principal = "*"
        Action    = ["s3:GetObject"]
        Resource  = "${aws_s3_bucket.public_assets.arn}/*"
      }
    ]
  })
}
