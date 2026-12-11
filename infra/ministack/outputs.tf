output "api_url" {
  description = "URL local para POST /llamadas."
  value       = "${local.endpoint}/restapis/${module.llamadas.api_id}/${module.llamadas.api_stage}/_user_request_/llamadas"
}

output "consulta_url" {
  description = "Plantilla de URL local para GET /llamadas/{call_id}."
  value       = "${local.endpoint}/restapis/${module.llamadas.api_id}/${module.llamadas.api_stage}/_user_request_/llamadas/{call_id}"
}

output "audio_bucket" {
  value = module.llamadas.audio_bucket
}

output "ingest_queue_url" {
  value = module.llamadas.ingest_queue_url
}

output "ingest_dlq_url" {
  value = module.llamadas.ingest_dlq_url
}

output "source_table" {
  value = module.analitica.source_table
}

output "analytics_bucket" {
  value = module.analitica.analytics_bucket
}

output "pool_id" {
  value = module.llamadas.pool_id
}

output "lectura_client_id" {
  value = module.llamadas.lectura_client_id
}

output "carga_client_ids" {
  value = module.llamadas.carga_client_ids
}
