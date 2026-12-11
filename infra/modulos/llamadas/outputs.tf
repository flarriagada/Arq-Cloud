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
