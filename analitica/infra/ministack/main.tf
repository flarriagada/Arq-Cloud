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
  description = "Endpoint de Ministack del curso, accesible desde tu equipo."
  validation {
    condition     = can(regex("^https?://", var.endpoint)) && !can(regex("(?i)amazonaws\\.", var.endpoint))
    error_message = "Indica el endpoint local de tu simulador; no un endpoint AWS."
  }
}
variable "region" {
  type    = string
  default = "us-east-1"
}
variable "bucket" {
  type    = string
  default = "h3-ensayo-analitica"
}
variable "servicios_gestionados" {
  type    = bool
  default = false
}
variable "endpoint_desde_job" {
  type        = string
  default     = null
  description = "Si se prueba Glue local, indicar una dirección del simulador accesible desde el contenedor de Glue."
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
    dynamodb       = var.endpoint
    s3             = var.endpoint
    s3control      = var.endpoint
    sts            = var.endpoint
    iam            = var.endpoint
    glue           = var.endpoint
    athena         = var.endpoint
    cloudwatchlogs = var.endpoint
  }
}

resource "aws_dynamodb_table" "ensayo" {
  name         = "h3-ensayo-resultados"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "company_id"
  range_key    = "registro_id"
  attribute {
    name = "company_id"
    type = "S"
  }
  attribute {
    name = "registro_id"
    type = "S"
  }

  lifecycle {
    precondition {
      condition     = !var.servicios_gestionados || can(regex("^https?://", var.endpoint_desde_job))
      error_message = "Al activar Glue local indica endpoint_desde_job, alcanzable desde el runtime del job."
    }
  }
}

module "analitica" {
  source                = "../modulo"
  prefijo               = "h3-ensayo"
  bucket                = var.bucket
  tabla                 = aws_dynamodb_table.ensayo.name
  tabla_arn             = aws_dynamodb_table.ensayo.arn
  servicios_gestionados = var.servicios_gestionados
  asegurar_bucket       = false
  endpoint_desde_job    = var.endpoint_desde_job
}
