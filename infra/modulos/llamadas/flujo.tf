variable "model_path" {
  type = string
}

variable "ffmpeg_path" {
  type = string
}

locals {
  timeout_flujo = {
    segmentacion  = 60
    transcripcion = 120
    cierre        = 30
  }
  consumidores = {
    segmentacion  = aws_sqs_queue.ingesta.arn
    transcripcion = aws_sqs_queue.procesamiento["segmentos"].arn
    cierre        = aws_sqs_queue.procesamiento["cierre"].arn
  }
  entorno_flujo = {
    COMPANY_ID     = var.entorno_registro.COMPANY_ID
    LOCAL_ENDPOINT = var.entorno_registro.LOCAL_ENDPOINT
    TABLE_NAME     = aws_dynamodb_table.llamadas.name
    AUDIO_BUCKET   = aws_s3_bucket.audio.id
  }
  funciones_flujo = {
    segmentacion = {
      handler = "backend.flujo.segmentacion"
      timeout = local.timeout_flujo.segmentacion
      entorno = {
        FFMPEG_PATH   = var.ffmpeg_path
        SEGMENTOS_URL = aws_sqs_queue.procesamiento["segmentos"].url
      }
      permisos_dynamo = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
      permisos = [
        { Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.audio.arn}/raw/*" },
        { Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.audio.arn}/segments/*" },
        { Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.procesamiento["segmentos"].arn },
      ]
    }
    transcripcion = {
      handler = "backend.flujo.transcripcion"
      timeout = local.timeout_flujo.transcripcion
      entorno = {
        CIERRE_URL = aws_sqs_queue.procesamiento["cierre"].url
        MODEL_PATH = var.model_path
      }
      permisos_dynamo = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
      permisos = [
        { Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.audio.arn}/segments/*" },
        { Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.audio.arn}/partials/*" },
        { Action = ["sqs:SendMessage"], Resource = aws_sqs_queue.procesamiento["cierre"].arn },
      ]
    }
    cierre = {
      handler         = "backend.flujo.cierre"
      timeout         = local.timeout_flujo.cierre
      entorno         = {}
      permisos_dynamo = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
      permisos = [
        { Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.audio.arn}/partials/*" },
        { Action = ["s3:GetObject", "s3:PutObject"], Resource = "${aws_s3_bucket.audio.arn}/processed/*" },
      ]
    }
    consulta = {
      handler         = "backend.consulta.handler"
      timeout         = 15
      entorno         = {}
      permisos_dynamo = ["dynamodb:GetItem"]
      permisos        = [{ Action = ["s3:GetObject"], Resource = "${aws_s3_bucket.audio.arn}/processed/*" }]
    }
  }
}

resource "aws_cloudwatch_log_group" "flujo" {
  for_each          = local.funciones_flujo
  name              = "/aws/lambda/${var.prefijo}-${each.key}"
  retention_in_days = 7
}

resource "aws_iam_role" "flujo" {
  for_each = local.funciones_flujo
  name     = "${var.prefijo}-${each.key}"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "flujo" {
  for_each = local.funciones_flujo
  name     = "${var.prefijo}-${each.key}"
  role     = aws_iam_role.flujo[each.key].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Effect   = "Allow"
          Action   = each.value.permisos_dynamo
          Resource = aws_dynamodb_table.llamadas.arn
        },
        {
          Effect   = "Allow"
          Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
          Resource = "${aws_cloudwatch_log_group.flujo[each.key].arn}:log-stream:*"
        },
      ],
      [for permiso in each.value.permisos : merge(permiso, { Effect = "Allow" })],
      [for identidad in ["transcripcion"] : {
        Effect    = "Allow"
        Action    = ["s3:ListBucket"]
        Resource  = aws_s3_bucket.audio.arn
        Condition = { StringLike = { "s3:prefix" = "partials/*" } }
      } if each.key == identidad],
      [for funcion, cola in local.consumidores : {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = cola
      } if funcion == each.key],
    )
  })
}

resource "aws_lambda_function" "flujo" {
  for_each                       = local.funciones_flujo
  function_name                  = "${var.prefijo}-${each.key}"
  role                           = aws_iam_role.flujo[each.key].arn
  runtime                        = "python3.12"
  handler                        = each.value.handler
  filename                       = var.lambda_zip
  source_code_hash               = filebase64sha256(var.lambda_zip)
  timeout                        = each.value.timeout
  memory_size                    = each.key == "transcripcion" ? 1024 : 256
  reserved_concurrent_executions = contains(keys(local.consumidores), each.key) ? 1 : -1

  environment {
    variables = merge(local.entorno_flujo, each.value.entorno)
  }

  depends_on = [aws_iam_role_policy.flujo]
}

resource "aws_lambda_event_source_mapping" "flujo" {
  for_each         = local.consumidores
  event_source_arn = each.value
  function_name    = aws_lambda_function.flujo[each.key].arn
  batch_size       = 1
}
