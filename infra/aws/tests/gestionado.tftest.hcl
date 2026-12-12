# Solo planes con provider simulado. Sin credenciales, red ni ZIP ejecutable.
mock_provider "aws" {
  override_during = plan
  mock_resource "aws_dynamodb_table" {
    defaults = { arn = "arn:aws:dynamodb:us-east-2:111122223333:table/h3-demo-llamadas" }
  }
  mock_resource "aws_api_gateway_rest_api" {
    defaults = { id = "api1234", execution_arn = "arn:aws:execute-api:us-east-2:111122223333:api1234" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::111122223333:role/demo" }
  }
  mock_resource "aws_cognito_user_pool" {
    defaults = { arn = "arn:aws:cognito-idp:us-east-2:111122223333:userpool/us-east-2_demo", id = "us-east-2_demo" }
  }
  mock_resource "aws_cognito_user_pool_client" {
    defaults = { id = "demo" }
  }
  mock_resource "aws_glue_job" {
    defaults = { arn = "arn:aws:glue:us-east-2:111122223333:job/h3-demo-etl" }
  }
  mock_resource "aws_glue_catalog_database" {
    defaults = { arn = "arn:aws:glue:us-east-2:111122223333:database/h3_demo_analitica" }
  }
  mock_resource "aws_glue_catalog_table" {
    defaults = { arn = "arn:aws:glue:us-east-2:111122223333:table/h3_demo_analitica/llamadas" }
  }
  mock_resource "aws_athena_workgroup" {
    defaults = { arn = "arn:aws:athena:us-east-2:111122223333:workgroup/h3-demo-demo" }
  }
  mock_resource "aws_sqs_queue" {
    defaults = {
      arn = "arn:aws:sqs:us-east-2:111122223333:cola"
      url = "https://sqs.us-east-2.amazonaws.com/111122223333/cola"
    }
  }
}

override_resource {
  target          = module.llamadas.aws_s3_bucket.audio
  override_during = plan
  values = {
    id  = "h3-demo-audio"
    arn = "arn:aws:s3:::h3-demo-audio"
  }
}

override_resource {
  target          = module.analitica.aws_s3_bucket.analitica
  override_during = plan
  values = {
    id  = "h3-demo-analitica"
    arn = "arn:aws:s3:::h3-demo-analitica"
  }
}

variables {
  cuenta     = "111122223333"
  prefijo    = "h3-demo"
  lambda_zip = "main.tf"
}

run "integracion" {
  command = plan
  assert {
    condition = (
      output.region == "us-east-2" && output.cuenta == var.cuenta &&
      output.audio_bucket == "${var.prefijo}-audio" &&
      output.analytics_bucket == "${var.prefijo}-analitica" &&
      output.source_table == "${var.prefijo}-llamadas"
    )
    error_message = "La ingesta y analítica deben compartir tabla y usar buckets separados."
  }
  assert {
    condition = (
      output.api_url == "https://api1234.execute-api.us-east-2.amazonaws.com/demo/llamadas" &&
      output.consulta_url == "${output.api_url}/{call_id}" &&
      output.token_url == "https://h3-demo-login.auth.us-east-2.amazoncognito.com/oauth2/token" &&
      aws_cognito_user_pool_domain.oauth.user_pool_id == output.pool_id &&
      toset(keys(output.carga_client_ids)) == toset(["empresa_a", "empresa_b"])
    )
    error_message = "Las URLs y el dominio OAuth deben pertenecer al mismo despliegue gestionado."
  }
  assert {
    condition = (
      output.glue_job_name == "h3-demo-etl" && output.athena_database == "h3_demo_analitica" &&
      output.athena_table == "llamadas" && output.athena_workgroup == "h3-demo-demo" &&
      contains(flatten([for s in jsondecode(output.demo_operator_policy_json).Statement : s.Action]), "athena:StartQueryExecution")
    )
    error_message = "Faltan Glue, catálogo, Athena o permisos del operador."
  }
  assert {
    condition = (
      toset(keys(output.dlq_alarms)) == toset(["ingesta", "segmentos", "cierre"]) &&
      alltrue([for nombre, alarma in aws_cloudwatch_metric_alarm.dlq :
        alarma.dimensions.QueueName == "${var.prefijo}-${nombre}-dlq" && alarma.threshold == 1
      ])
    )
    error_message = "Debe detectarse un mensaje visible en cualquiera de las tres DLQ."
  }
}

run "cuenta_invalida" {
  command = plan
  variables {
    cuenta = "000000000000"
  }
  expect_failures = [var.cuenta]
}

run "region_invalida" {
  command = plan
  variables {
    region = "us-west-2"
  }
  expect_failures = [var.region]
}

run "prefijo_invalido" {
  command = plan
  variables {
    prefijo = "h3-integrado"
  }
  expect_failures = [var.prefijo]
}

run "grupo_dedicado" {
  command = plan
  module {
    source = "../../analitica/infra/modulo"
  }
  variables {
    bucket                     = "h3-demo-analitica"
    tabla                      = "h3-demo-llamadas"
    tabla_arn                  = "arn:aws:dynamodb:us-east-2:111122223333:table/h3-demo-llamadas"
    servicios_gestionados      = true
    vaciar_historial_workgroup = true
  }
  assert {
    condition = (
      aws_athena_workgroup.demo[0].force_destroy && !aws_s3_bucket.analitica.force_destroy &&
      aws_athena_workgroup.demo[0].configuration[0].enforce_workgroup_configuration &&
      aws_glue_job.etl[0].max_capacity == 0.0625 &&
      !contains(keys(aws_glue_job.etl[0].default_arguments), "--endpoint")
    )
    error_message = "Solo debe poder eliminarse el historial del grupo dedicado. Validar además el consumo de Glue y su acceso remoto."
  }
}

run "grupo_existente" {
  command = plan
  module {
    source = "../../analitica/infra/modulo"
  }
  variables {
    bucket                = "h3-demo-analitica"
    tabla                 = "h3-demo-llamadas"
    tabla_arn             = "arn:aws:dynamodb:us-east-2:111122223333:table/h3-demo-llamadas"
    servicios_gestionados = true
  }
  assert {
    condition     = !aws_athena_workgroup.demo[0].force_destroy && !aws_s3_bucket.analitica.force_destroy
    error_message = "Por defecto deben conservarse el historial de Athena y los objetos."
  }
}
