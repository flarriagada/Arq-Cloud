locals {
  colas_procesamiento = {
    segmentos = local.timeout_flujo.transcripcion
    cierre    = local.timeout_flujo.cierre
  }
}

resource "aws_sqs_queue" "procesamiento_dlq" {
  for_each                  = local.colas_procesamiento
  name                      = "${var.prefijo}-${each.key}-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "procesamiento" {
  for_each                   = local.colas_procesamiento
  name                       = "${var.prefijo}-${each.key}"
  visibility_timeout_seconds = 6 * each.value

  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.procesamiento_dlq[each.key].arn
    maxReceiveCount     = local.transcribe && each.key == "cierre" ? 10 : 5
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "procesamiento_dlq" {
  for_each  = local.colas_procesamiento
  queue_url = aws_sqs_queue.procesamiento_dlq[each.key].id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.procesamiento[each.key].arn]
  })
}
