# Daily export: EventBridge Scheduler -> Lambda -> reads agent.drafts in RDS
# -> writes decisions/YYYY-MM-DD.jsonl to the locked bucket.
# Run ./lambda/build.sh before plan or apply.
#
# The Lambda runs in the private subnets and needs no internet (its security group
# allows only Postgres and S3): the database is in the VPC, S3 is reached through the
# gateway endpoint, the IAM database token is signed locally, and S3 calls KMS on its behalf.

resource "aws_security_group" "export" {
  name        = "aml-triage-export"
  description = "Daily export Lambda: Postgres and S3 only"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_egress_rule" "export_to_db" {
  security_group_id            = aws_security_group.export.id
  description                  = "Postgres"
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.db.id
}

resource "aws_vpc_security_group_egress_rule" "export_to_s3" {
  security_group_id = aws_security_group.export.id
  description       = "S3 through the gateway endpoint"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
}

resource "aws_iam_role" "export" {
  name = "aml-triage-export"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "export_vpc" {
  role       = aws_iam_role.export.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

# Least privilege: log in as one read-only DB user, add files, use the key.
# No delete permission (and Object Lock would refuse anyway).
resource "aws_iam_role_policy" "export" {
  role = aws_iam_role.export.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "rds-db:connect"
        Resource = "arn:aws:rds-db:eu-central-1:${var.account_id}:dbuser:${aws_db_instance.main.resource_id}/archiver"
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.archive.arn}/decisions/*"
      },
      {
        Effect   = "Allow"
        Action   = "kms:GenerateDataKey"
        Resource = aws_kms_key.decisions.arn
      },
    ]
  })
}

resource "aws_cloudwatch_log_group" "export" {
  name              = "/aws/lambda/aml-triage-export"
  retention_in_days = 14
}

data "archive_file" "export" {
  type        = "zip"
  source_dir  = "${path.module}/build/lambda"
  output_path = "${path.module}/build/export.zip"
}

resource "aws_lambda_function" "export" {
  function_name    = "aml-triage-export"
  role             = aws_iam_role.export.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "handler.handler"
  filename         = data.archive_file.export.output_path
  source_code_hash = data.archive_file.export.output_base64sha256
  timeout          = 60
  memory_size      = 256

  vpc_config {
    subnet_ids         = aws_subnet.private[*].id
    security_group_ids = [aws_security_group.export.id]
  }

  environment {
    variables = {
      DB_HOST = aws_db_instance.main.address
      DB_NAME = aws_db_instance.main.db_name
      DB_USER = "archiver"
      BUCKET  = aws_s3_bucket.archive.id
      KMS_KEY = aws_kms_key.decisions.arn
    }
  }

  depends_on = [aws_cloudwatch_log_group.export, aws_iam_role_policy_attachment.export_vpc]
}

resource "aws_iam_role" "scheduler" {
  name = "aml-triage-export-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "scheduler.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.export.arn }]
  })
}

# 00:15 bank time (Asia/Dubai) every day: export the day that just ended.
resource "aws_scheduler_schedule" "daily_export" {
  name                         = "aml-triage-daily-export"
  schedule_expression          = "cron(15 0 * * ? *)"
  schedule_expression_timezone = "Asia/Dubai"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.export.arn
    role_arn = aws_iam_role.scheduler.arn
    retry_policy {
      maximum_retry_attempts = 3
    }
  }
}
