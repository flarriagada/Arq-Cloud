locals {
  nombre_registro = "${var.prefijo}-registro"
  etapa_api       = local.transcribe ? "demo" : "local"
}

resource "aws_cloudwatch_log_group" "registro" {
  name              = "/aws/lambda/${local.nombre_registro}"
  retention_in_days = 7
}

resource "aws_iam_role" "registro" {
  name = local.nombre_registro
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "registro" {
  name = local.nombre_registro
  role = aws_iam_role.registro.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem"]
        Resource = aws_dynamodb_table.llamadas.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.audio.arn}/raw/*"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.registro.arn}:log-stream:*"
      }
    ]
  })
}

resource "aws_lambda_function" "registro" {
  function_name    = local.nombre_registro
  role             = aws_iam_role.registro.arn
  runtime          = "python3.12"
  handler          = "backend.registro.handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  timeout          = 15

  environment {
    variables = merge(var.entorno_registro, local.identidad, {
      TABLE_NAME   = aws_dynamodb_table.llamadas.name
      AUDIO_BUCKET = aws_s3_bucket.audio.id
    })
  }

  lifecycle {
    precondition {
      condition     = !local.transcribe || !anytrue([for k in ["LOCAL_ENDPOINT", "PUBLIC_ENDPOINT"] : contains(keys(var.entorno_registro), k)])
      error_message = "Transcribe requiere la raíz AWS sin endpoints de emulación."
    }
  }

  depends_on = [aws_iam_role_policy.registro]
}

resource "aws_api_gateway_rest_api" "llamadas" {
  name = "${var.prefijo}-llamadas"

  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

resource "aws_api_gateway_resource" "llamadas" {
  rest_api_id = aws_api_gateway_rest_api.llamadas.id
  parent_id   = aws_api_gateway_rest_api.llamadas.root_resource_id
  path_part   = "llamadas"
}

resource "aws_api_gateway_method" "registrar" {
  rest_api_id          = aws_api_gateway_rest_api.llamadas.id
  resource_id          = aws_api_gateway_resource.llamadas.id
  http_method          = "POST"
  authorization        = "COGNITO_USER_POOLS"
  authorizer_id        = aws_api_gateway_authorizer.usuarios.id
  authorization_scopes = ["llamadas/carga"]
}

resource "aws_api_gateway_integration" "registro" {
  rest_api_id             = aws_api_gateway_rest_api.llamadas.id
  resource_id             = aws_api_gateway_resource.llamadas.id
  http_method             = aws_api_gateway_method.registrar.http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.registro.invoke_arn
}

resource "aws_lambda_permission" "api_registro" {
  statement_id  = "PermitirRegistro"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.registro.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.llamadas.execution_arn}/${local.etapa_api}/POST/llamadas"
}

resource "aws_api_gateway_deployment" "llamadas" {
  rest_api_id = aws_api_gateway_rest_api.llamadas.id
  triggers = {
    configuracion = sha1(jsonencode([
      aws_api_gateway_resource.llamadas.path,
      aws_api_gateway_method.registrar.http_method,
      aws_api_gateway_method.registrar.authorization,
      aws_api_gateway_method.registrar.authorizer_id,
      aws_api_gateway_method.registrar.authorization_scopes,
      aws_api_gateway_integration.registro.type,
      aws_api_gateway_integration.registro.integration_http_method,
      aws_api_gateway_integration.registro.uri,
      aws_api_gateway_resource.consulta.path,
      aws_api_gateway_method.consultar.http_method,
      aws_api_gateway_method.consultar.authorization,
      aws_api_gateway_method.consultar.authorizer_id,
      aws_api_gateway_method.consultar.authorization_scopes,
      aws_api_gateway_method.consultar.request_parameters,
      aws_api_gateway_integration.consulta.type,
      aws_api_gateway_integration.consulta.integration_http_method,
      aws_api_gateway_integration.consulta.uri,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }
}

moved {
  from = aws_cloudwatch_log_group.api
  to   = aws_cloudwatch_log_group.api[0]
}

resource "aws_cloudwatch_log_group" "api" {
  count             = local.transcribe ? 0 : 1
  name              = "/h3/${var.prefijo}/api"
  retention_in_days = 7
}

resource "aws_api_gateway_stage" "llamadas" {
  # En la cuenta personal se usan los logs de las funciones de API. Habilitar
  # los de Gateway requeriría gestionar el rol regional compartido de la cuenta.
  dynamic "access_log_settings" {
    for_each = aws_cloudwatch_log_group.api
    content {
      destination_arn = access_log_settings.value.arn
      format = jsonencode({
        requestId = "$context.requestId"
        status    = "$context.status"
      })
    }
  }

  rest_api_id   = aws_api_gateway_rest_api.llamadas.id
  deployment_id = aws_api_gateway_deployment.llamadas.id
  stage_name    = local.etapa_api

  depends_on = [aws_lambda_permission.api_registro, aws_lambda_permission.api_consulta]
}
