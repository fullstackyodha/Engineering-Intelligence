# AWS-07: Lambda with wildcard DynamoDB IAM + API Gateway route with no authorizer
# Design Doc §18.2 AWS-07

data "aws_caller_identity" "current" {}

resource "aws_dynamodb_table" "orders" {
  name         = "aws07-orders"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "orderId"

  attribute {
    name = "orderId"
    type = "S"
  }
}

resource "aws_iam_role" "lambda_exec" {
  name = "aws07-lambda-exec-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = { Service = "lambda.amazonaws.com" }
        Action = "sts:AssumeRole"
      }
    ]
  })
}

# BAD: wildcard DynamoDB actions on wildcard resources
resource "aws_iam_role_policy" "lambda_wildcard_dynamo" {
  name = "aws07-lambda-wildcard-dynamo"
  role = aws_iam_role.lambda_exec.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "WildcardDynamoDB"
        Effect   = "Allow"
        Action   = ["dynamodb:*"]
        Resource = "*"
      }
    ]
  })
}

resource "aws_lambda_function" "orders" {
  function_name = "aws07-orders-handler"
  role          = aws_iam_role.lambda_exec.arn
  handler       = "index.handler"
  runtime       = "nodejs20.x"
  filename      = "lambda.zip"

  environment {
    variables = {
      TABLE_NAME = aws_dynamodb_table.orders.name
    }
  }
}

resource "aws_apigatewayv2_api" "http" {
  name          = "aws07-orders-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.orders.invoke_arn
  payload_format_version = "2.0"
}

# BAD: no authorizer on route (authorization_type = "NONE")
resource "aws_apigatewayv2_route" "get_orders" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "GET /orders"
  target    = "integrations/${aws_apigatewayv2_integration.lambda.id}"

  authorization_type = "NONE"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.orders.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
