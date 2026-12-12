# Terraform >= 1.9. Solo se evalúan planes con proveedor simulado.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:us-east-1:123456789012:log-group:/aws/lambda/demo" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = {
      arn = "arn:aws:sqs:us-east-1:123456789012:cola"
      url = "https://sqs.us-east-1.amazonaws.com/123456789012/cola"
    }
  }
  mock_resource "aws_api_gateway_authorizer" {
    defaults = { id = "authorizer" }
  }
  mock_resource "aws_dynamodb_table" {
    defaults = { arn = "arn:aws:dynamodb:us-east-1:123456789012:table/h3-llamadas" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::h3-audio", id = "h3-audio" }
  }
}

override_resource {
  target          = aws_sqs_queue.procesamiento["segmentos"]
  override_during = plan
  values = {
    arn = "arn:aws:sqs:us-east-1:123456789012:segmentos"
    url = "https://sqs.us-east-1.amazonaws.com/123456789012/segmentos"
  }
}

variables {
  prefijo          = "h3-demo"
  lambda_zip       = "main.tf" # el plan solo calcula un hash
  entorno_registro = { LOCAL_ENDPOINT = "http://127.0.0.1:4567" }
  model_path       = "/modelo"
  ffmpeg_path      = "/ffmpeg"
}

run "whisper" {
  command = plan
  assert {
    condition = alltrue([
      for funcion in concat([aws_iam_role.registro], values(aws_iam_role.flujo)) :
      jsondecode(funcion.assume_role_policy).Statement == [{
        Effect = "Allow", Principal = { Service = "lambda.amazonaws.com" }, Action = "sts:AssumeRole"
      }]
    ])
    error_message = "Los roles de ejecución solo deben confiar en Lambda."
  }

  assert {
    condition = alltrue(flatten([
      for politica in concat([aws_iam_role_policy.registro], values(aws_iam_role_policy.flujo)) : [
        for s in jsondecode(politica.policy).Statement :
        s.Resource != "*" && alltrue([for a in flatten([s.Action]) : !strcontains(a, "*") && !startswith(a, "transcribe:")])
      ]
    ]))
    error_message = "La demo local no permite comodines globales ni delega en Transcribe."
  }

  assert {
    condition = toset(flatten([for s in jsondecode(aws_iam_role_policy.flujo["consulta"].policy).Statement : s.Action])) == toset([
      "dynamodb:GetItem", "s3:GetObject", "logs:CreateLogStream", "logs:PutLogEvents"
      ]) && alltrue([
      for s in jsondecode(aws_iam_role_policy.flujo["consulta"].policy).Statement :
      !contains(flatten([s.Action]), "s3:GetObject") || s.Resource == "${aws_s3_bucket.audio.arn}/processed/*"
    ])
    error_message = "Consulta debe ser de solo lectura y no acceder a audios ni parciales."
  }

  assert {
    condition = alltrue([
      for metodo in [aws_api_gateway_method.registrar, aws_api_gateway_method.consultar] :
      metodo.authorization == "COGNITO_USER_POOLS" && metodo.authorizer_id == aws_api_gateway_authorizer.usuarios.id
    ]) && aws_api_gateway_method.registrar.authorization_scopes == toset(["llamadas/carga"]) && aws_api_gateway_method.consultar.authorization_scopes == toset(["aws.cognito.signin.user.admin"])
    error_message = "El API requiere un autorizador Cognito y scopes distintos."
  }
}

run "transcribe" {
  command = plan
  variables {
    transcription_provider = "transcribe"
    entorno_registro       = {}
  }
  assert {
    condition = (
      aws_lambda_function.flujo["cierre"].environment[0].variables.GLUE_JOB_NAME == "h3-demo-etl" &&
      jsondecode(aws_sqs_queue.procesamiento["cierre"].redrive_policy).maxReceiveCount == 10 &&
      anytrue([for s in jsondecode(aws_iam_role_policy.flujo["cierre"].policy).Statement :
        s.Action == ["glue:StartJobRun", "glue:GetJobRuns"] && s.Resource == "arn:aws:glue:us-east-1:123456789012:job/h3-demo-etl"
      ])
    )
    error_message = "El cierre debe poder iniciar y recuperar solo el job del proyecto."
  }
  assert {
    condition = (
      !aws_s3_bucket.audio.force_destroy &&
      aws_api_gateway_stage.llamadas.stage_name == "demo" &&
      length(aws_api_gateway_stage.llamadas.access_log_settings) == 0 &&
      alltrue([for funcion in values(aws_lambda_function.flujo) : funcion.reserved_concurrent_executions == -1]) &&
      alltrue([for ruta in values(aws_lambda_event_source_mapping.flujo) : ruta.scaling_config[0].maximum_concurrency == 2])
    )
    error_message = "Proteger el bucket y limitar cada consumidor SQS sin reservar concurrencia ni modificar el rol regional de logs."
  }
  assert {
    condition = alltrue([
      for nombre in ["segmentacion", "transcripcion", "cierre"] :
      aws_lambda_function.flujo[nombre].environment[0].variables.TRANSCRIPTION_PROVIDER == "transcribe"
    ]) && aws_lambda_function.flujo["transcripcion"].environment[0].variables.SEGMENTOS_URL == aws_sqs_queue.procesamiento["segmentos"].url
    error_message = "El motor debe ser coherente y reutilizar la cola de segmentos."
  }

  assert {
    condition = alltrue([
      for f in concat(values(aws_lambda_function.flujo), [aws_lambda_function.registro]) :
      !contains(keys(f.environment[0].variables), "LOCAL_ENDPOINT") && f.environment[0].variables.TRANSCRIPTION_PROVIDER == "transcribe"
      ]) && anytrue([
      for s in jsondecode(aws_iam_role_policy.flujo["transcripcion"].policy).Statement :
      s.Action == ["sqs:SendMessage"] && s.Resource == aws_sqs_queue.procesamiento["segmentos"].arn
    ])
    error_message = "No mezclar AWS y endpoints locales. Se requiere permiso de reenvío a segmentos."
  }

  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.flujo["transcripcion"].policy).Statement :
      s.Resource != "*" || (s.Action == ["transcribe:StartTranscriptionJob"] &&
        try(s.Condition.StringEquals["transcribe:OutputBucketName"], "") == aws_s3_bucket.audio.id &&
        try(s.Condition.StringEquals["aws:RequestedRegion"], "") == "us-east-1" &&
      try(s.Condition.StringLike["transcribe:OutputKey"], "") == "transcribe/*")
      ]) && anytrue([
      for s in jsondecode(aws_iam_role_policy.flujo["transcripcion"].policy).Statement :
      s.Action == ["transcribe:GetTranscriptionJob"] && s.Resource == "arn:aws:transcribe:us-east-1:123456789012:transcription-job/h3-*"
      ]) && anytrue([
      for s in jsondecode(aws_iam_role_policy.flujo["transcripcion"].policy).Statement :
      s.Action == ["transcribe:StartTranscriptionJob"] && s.Resource == "*"
    ])
    error_message = "Solo StartTranscriptionJob admite recurso global, con condiciones de salida y región."
  }
}

run "rechazar_transcribe_con_endpoint_local" {
  command = plan
  variables {
    transcription_provider = "transcribe"
  }
  expect_failures = [aws_lambda_function.registro]
}
