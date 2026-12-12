locals {
  llamadas_url = "https://${module.llamadas.api_id}.execute-api.${var.region}.amazonaws.com/${module.llamadas.api_stage}/llamadas"
}

output "cuenta" {
  value = var.cuenta
}
output "region" {
  value = var.region
}
output "prefijo" {
  value = var.prefijo
}
output "api_url" {
  value = local.llamadas_url
}
output "consulta_url" {
  value = "${local.llamadas_url}/{call_id}"
}
output "token_url" {
  value = "https://${aws_cognito_user_pool_domain.oauth.domain}.auth.${var.region}.amazoncognito.com/oauth2/token"
}
output "pool_id" {
  value = module.llamadas.pool_id
}
output "carga_client_ids" {
  value = module.llamadas.carga_client_ids
}
output "lectura_client_id" {
  value = module.llamadas.lectura_client_id
}
output "audio_bucket" {
  value = module.llamadas.audio_bucket
}
output "source_table" {
  value = module.llamadas.source_table
}
output "ingest_queue_url" {
  value = module.llamadas.ingest_queue_url
}
output "ingest_dlq_url" {
  value = module.llamadas.ingest_dlq_url
}
output "dlq_alarms" {
  value = { for k, alarma in aws_cloudwatch_metric_alarm.dlq : k => alarma.alarm_name }
}
output "analytics_bucket" {
  value = module.analitica.analytics_bucket
}
output "glue_job_name" {
  value = module.analitica.glue_job_name
}
output "athena_database" {
  value = module.analitica.athena_database
}
output "athena_table" {
  value = module.analitica.athena_table
}
output "athena_workgroup" {
  value = module.analitica.athena_workgroup
}
output "demo_operator_policy_json" {
  value = module.analitica.demo_operator_policy_json
}
