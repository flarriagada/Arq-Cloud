terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40, < 7.0"
    }
  }
}

variable "prefijo" {
  type = string
}

variable "lambda_zip" {
  type = string
}

variable "entorno_registro" {
  type = map(string)
}

resource "aws_dynamodb_table" "llamadas" {
  name         = "${var.prefijo}-llamadas"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "company_id"
  range_key    = "registro_id"

  attribute {
    name = "company_id"
    type = "S"
  }

  attribute {
    name = "registro_id"
    type = "S"
  }
}

resource "aws_s3_bucket" "audio" {
  bucket        = "${var.prefijo}-audio"
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "audio" {
  bucket                  = aws_s3_bucket.audio.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "audio" {
  bucket = aws_s3_bucket.audio.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_sqs_queue" "ingesta_dlq" {
  name                      = "${var.prefijo}-ingesta-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "ingesta" {
  name                       = "${var.prefijo}-ingesta"
  visibility_timeout_seconds = 6 * local.timeout_flujo.segmentacion

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.ingesta_dlq.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "ingesta_dlq" {
  queue_url = aws_sqs_queue.ingesta_dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.ingesta.arn]
  })
}

resource "aws_sqs_queue_policy" "desde_audio" {
  queue_url = aws_sqs_queue.ingesta.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "s3.amazonaws.com" }
      Action    = "sqs:SendMessage"
      Resource  = aws_sqs_queue.ingesta.arn
      Condition = {
        ArnEquals    = { "aws:SourceArn" = aws_s3_bucket.audio.arn }
        StringEquals = { "aws:SourceAccount" = split(":", aws_sqs_queue.ingesta.arn)[4] }
      }
    }]
  })
}

resource "aws_s3_bucket_notification" "ingesta" {
  bucket = aws_s3_bucket.audio.id
  queue {
    queue_arn     = aws_sqs_queue.ingesta.arn
    events        = ["s3:ObjectCreated:*"]
    filter_prefix = "raw/"
  }

  depends_on = [aws_sqs_queue_policy.desde_audio]
}
