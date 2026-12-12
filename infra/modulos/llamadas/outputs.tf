output "source_table" {
  value = aws_dynamodb_table.llamadas.name
}

output "source_table_arn" {
  value = aws_dynamodb_table.llamadas.arn
}

output "audio_bucket" {
  value = aws_s3_bucket.audio.id
}

output "ingest_queue_url" {
  value = aws_sqs_queue.ingesta.url
}

output "ingest_dlq_url" {
  value = aws_sqs_queue.ingesta_dlq.url
}

output "api_id" {
  value = aws_api_gateway_stage.llamadas.rest_api_id
}

output "api_stage" {
  value = aws_api_gateway_stage.llamadas.stage_name
}

output "pool_id" {
  value = local.identidad.POOL_ID
}

output "lectura_client_id" {
  value = local.identidad.LECTURA_CLIENT_ID
}

output "carga_client_ids" {
  value = jsondecode(local.identidad.CARGA_CLIENT_IDS)
}

output "dlq_names" {
  value = merge(
    { ingesta = aws_sqs_queue.ingesta_dlq.name },
    { for nombre, cola in aws_sqs_queue.procesamiento_dlq : nombre => cola.name }
  )
}
