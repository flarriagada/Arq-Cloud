terraform {
  required_version = ">= 1.9, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.100"
    }
  }
}

variable "cuenta" {
  type        = string
  nullable    = false
  description = "ID permitido de la cuenta personal para la demo."
  validation {
    condition     = can(regex("^[0-9]{12}$", var.cuenta)) && !contains(["000000000000", "123456789012"], var.cuenta)
    error_message = "Indica 12 dígitos de una cuenta real, sin usar IDs del simulador."
  }
}

variable "region" {
  type     = string
  nullable = false
  default  = "us-east-2"
  validation {
    condition     = var.region == "us-east-2"
    error_message = "El ensayo se ha preparado únicamente para us-east-2."
  }
}

variable "prefijo" {
  type        = string
  nullable    = false
  description = "Prefijo único para los buckets de la demo y el dominio OAuth, sin datos personales."
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,33}[a-z0-9]$", var.prefijo)) && !can(regex("aws|amazon|cognito", var.prefijo)) && var.prefijo != "h3-integrado"
    error_message = "Usa entre 3 y 35 caracteres, empieza con letra y termina con letra o dígito. Solo minúsculas, dígitos y guiones, sin aws, amazon, cognito ni el prefijo local."
  }
}

variable "lambda_zip" {
  type     = string
  nullable = false
  default  = "build/handlers.zip"
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.cuenta]

  default_tags {
    tags = {
      Proyecto = "ArqCloud"
      Entorno  = var.prefijo
    }
  }
}

module "llamadas" {
  source                 = "../modulos/llamadas"
  prefijo                = var.prefijo
  lambda_zip             = var.lambda_zip
  entorno_registro       = {}
  transcription_provider = "transcribe"
}

resource "aws_cognito_user_pool_domain" "oauth" {
  domain       = "${var.prefijo}-login"
  user_pool_id = module.llamadas.pool_id
}

module "analitica" {
  source                     = "../../analitica/infra/modulo"
  prefijo                    = var.prefijo
  bucket                     = "${var.prefijo}-analitica"
  tabla                      = module.llamadas.source_table
  tabla_arn                  = module.llamadas.source_table_arn
  servicios_gestionados      = true
  asegurar_bucket            = true
  vaciar_historial_workgroup = true
}

# Alerta observable en la consola. No se crean suscripciones ni destinos externos.
resource "aws_cloudwatch_metric_alarm" "dlq" {
  for_each            = module.llamadas.dlq_names
  alarm_name          = "${var.prefijo}-dlq-${each.key}"
  alarm_description   = "Revisar la cola de errores de ${each.key} antes de reenviar."
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = each.value }
  statistic           = "Maximum"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  period              = 60
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
}
