terraform {
  required_version = ">= 1.5, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.100"
    }
  }
}

variable "region" { type = string }
variable "cuenta_esperada" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.cuenta_esperada))
    error_message = "Usa el ID de la cuenta del curso."
  }
}
variable "bucket" {
  type        = string
  description = "Nombre globalmente único de un bucket nuevo y dedicado a analítica."
}
variable "tabla" {
  type        = string
  description = "Tabla de resultados del backend, en esta cuenta y región; no se crea otra."
}
variable "prefijo" {
  type    = string
  default = "hito3-llamadas"
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.cuenta_esperada]
}

data "aws_dynamodb_table" "backend" {
  name = var.tabla
}

module "analitica" {
  source                = "../modulo"
  prefijo               = var.prefijo
  bucket                = var.bucket
  tabla                 = data.aws_dynamodb_table.backend.name
  tabla_arn             = data.aws_dynamodb_table.backend.arn
  servicios_gestionados = true
}
