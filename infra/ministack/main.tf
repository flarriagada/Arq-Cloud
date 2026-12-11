terraform {
  required_version = ">= 1.5, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.100"
    }
  }
}

variable "endpoint" {
  type        = string
  nullable    = false
  description = "URL base de Ministack accesible desde el equipo."
  validation {
    condition     = can(regex("^https?://(localhost|127\\.0\\.0\\.1|\\[::1\\])(:[0-9]{1,5})?/?$", var.endpoint))
    error_message = "Indica una URL base HTTP(S) con localhost, 127.0.0.1 o [::1]."
  }
}

variable "endpoint_desde_lambda" {
  type        = string
  nullable    = false
  description = "URL base de Ministack accesible desde el proceso o contenedor de Lambda."
  validation {
    condition     = can(regex("^https?://(localhost|127\\.0\\.0\\.1|ministack|host\\.docker\\.internal)(:[0-9]{1,5})?/?$", var.endpoint_desde_lambda))
    error_message = "Indica una URL base HTTP(S) con loopback, ministack o host.docker.internal."
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "ffmpeg_path" {
  type        = string
  nullable    = false
  description = "Ruta al ejecutable FFmpeg que usa el proceso local de Lambda."
}

variable "prefijo" {
  type        = string
  default     = "h3-integrado"
  description = "Prefijo de recursos de esta raíz integrada."
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,35}$", var.prefijo))
    error_message = "Usa de 3 a 36 caracteres en minúscula, dígitos o guiones."
  }
}

locals {
  endpoint              = trimsuffix(var.endpoint, "/")
  endpoint_desde_lambda = trimsuffix(var.endpoint_desde_lambda, "/")
}

provider "aws" {
  region                      = var.region
  access_key                  = "test"
  secret_key                  = "test"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  skip_region_validation      = true
  s3_use_path_style           = true

  endpoints {
    apigateway     = local.endpoint
    cloudwatchlogs = local.endpoint
    cognitoidp     = local.endpoint
    dynamodb       = local.endpoint
    iam            = local.endpoint
    lambda         = local.endpoint
    s3             = local.endpoint
    s3control      = local.endpoint
    sqs            = local.endpoint
    sts            = local.endpoint
  }
}

module "llamadas" {
  source      = "../modulos/llamadas"
  prefijo     = var.prefijo
  lambda_zip  = "${path.root}/build/registro.zip"
  model_path  = abspath("${path.root}/build/whisper-base")
  ffmpeg_path = var.ffmpeg_path

  entorno_registro = {
    LOCAL_ENDPOINT  = local.endpoint_desde_lambda
    PUBLIC_ENDPOINT = local.endpoint
  }
}

module "analitica" {
  source                = "../../analitica/infra/modulo"
  prefijo               = var.prefijo
  bucket                = "${var.prefijo}-analitica"
  tabla                 = module.llamadas.source_table
  tabla_arn             = module.llamadas.source_table_arn
  servicios_gestionados = false
}
