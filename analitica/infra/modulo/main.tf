terraform {
  required_version = ">= 1.5, < 2.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.40, < 7.0"
    }
  }
}

variable "bucket" {
  type        = string
  description = "Bucket nuevo y exclusivo de analítica; no usar el bucket de audios."
}

variable "tabla" {
  type        = string
  description = "Nombre de la tabla de resultados existente o creada por el módulo del backend."
}

variable "tabla_arn" {
  type = string
}

variable "prefijo" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,35}$", var.prefijo))
    error_message = "Usa de 3 a 36 caracteres en minúscula, dígitos o guiones."
  }
}

variable "servicios_gestionados" {
  type        = bool
  description = "Crear el job Glue, permisos, catálogo y workgroup Athena."
}

variable "asegurar_bucket" {
  type        = bool
  default     = true
  description = "Bloqueo de acceso público y cifrado del bucket; desactivar solo en simulador sin esas APIs."
}

variable "endpoint_desde_job" {
  type        = string
  default     = null
  description = "Solo para simulador: URL alcanzable desde el contenedor del job; null para AWS."
}

locals {
  script_path = "${path.module}/../../src/etl.py"
  db_name     = replace("${var.prefijo}_analitica", "-", "_")
}

resource "aws_s3_bucket" "analitica" {
  bucket        = var.bucket
  force_destroy = false
}

resource "aws_s3_bucket_public_access_block" "privado" {
  count                   = var.asegurar_bucket ? 1 : 0
  bucket                  = aws_s3_bucket.analitica.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "cifrado" {
  count  = var.asegurar_bucket ? 1 : 0
  bucket = aws_s3_bucket.analitica.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_object" "etl" {
  count       = var.servicios_gestionados ? 1 : 0
  bucket      = aws_s3_bucket.analitica.id
  key         = "scripts/etl.py"
  source      = local.script_path
  source_hash = filemd5(local.script_path)
}

resource "aws_iam_role" "etl" {
  count = var.servicios_gestionados ? 1 : 0
  name  = "${var.prefijo}-glue-etl"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "glue.amazonaws.com" }
    }]
  })
}

locals {
  ddb_arn_prefix = split(":", var.tabla_arn)
  logs_arn       = "arn:${local.ddb_arn_prefix[1]}:logs:${local.ddb_arn_prefix[3]}:${local.ddb_arn_prefix[4]}:log-group:/aws-glue/python-jobs"
}

resource "aws_iam_role_policy" "etl" {
  count = var.servicios_gestionados ? 1 : 0
  name  = "${var.prefijo}-etl"
  role  = aws_iam_role.etl[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["dynamodb:Scan", "dynamodb:DescribeTable"]
        Resource = var.tabla_arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation"]
        Resource = aws_s3_bucket.analitica.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.analitica.arn
        Condition = { StringLike = {
          "s3:prefix" = ["curated/*"]
        } }
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.analitica.arn}/scripts/etl.py"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.analitica.arn}/curated/company_id=*/fecha=*/llamadas.parquet"
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogGroup"]
        Resource = [for name in ["output", "error"] : "${local.logs_arn}/${name}:*"]
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = [for name in ["output", "error"] : "${local.logs_arn}/${name}:log-stream:*"]
      }
    ]
  })
}

resource "aws_glue_job" "etl" {
  count        = var.servicios_gestionados ? 1 : 0
  name         = "${var.prefijo}-etl"
  role_arn     = aws_iam_role.etl[0].arn
  max_capacity = 0.0625
  max_retries  = 0
  timeout      = 15

  command {
    name            = "pythonshell"
    python_version  = "3.9"
    script_location = "s3://${aws_s3_bucket.analitica.id}/${aws_s3_object.etl[0].key}"
  }

  execution_property {
    max_concurrent_runs = 1
  }

  default_arguments = merge({
    "--tabla"                     = var.tabla
    "--bucket"                    = aws_s3_bucket.analitica.id
    "--en-glue"                   = "1"
    "--library-set"               = "analytics"
    "--additional-python-modules" = "pyarrow==17.0.0"
  }, var.endpoint_desde_job == null ? {} : { "--endpoint" = var.endpoint_desde_job })

  depends_on = [aws_iam_role_policy.etl]
}

resource "aws_glue_catalog_database" "analitica" {
  count = var.servicios_gestionados ? 1 : 0
  name  = local.db_name
}

resource "aws_glue_catalog_table" "llamadas" {
  count         = var.servicios_gestionados ? 1 : 0
  database_name = aws_glue_catalog_database.analitica[0].name
  name          = "llamadas"
  table_type    = "EXTERNAL_TABLE"

  parameters = {
    "EXTERNAL"                   = "TRUE"
    "classification"             = "parquet"
    "projection.enabled"         = "true"
    "projection.company_id.type" = "injected"
    "projection.fecha.type"      = "injected"
    "storage.location.template"  = "s3://${aws_s3_bucket.analitica.id}/curated/company_id=$${company_id}/fecha=$${fecha}/"
  }

  partition_keys {
    name = "company_id"
    type = "string"
  }
  partition_keys {
    name = "fecha"
    type = "string"
  }

  storage_descriptor {
    location      = "s3://${aws_s3_bucket.analitica.id}/curated/"
    input_format  = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetInputFormat"
    output_format = "org.apache.hadoop.hive.ql.io.parquet.MapredParquetOutputFormat"

    ser_de_info {
      serialization_library = "org.apache.hadoop.hive.ql.io.parquet.serde.ParquetHiveSerDe"
    }
    columns {
      name = "call_id"
      type = "string"
    }
    columns {
      name = "version"
      type = "bigint"
    }
    columns {
      name = "categoria"
      type = "string"
    }
    columns {
      name = "tema"
      type = "string"
    }
  }
}

variable "vaciar_historial_workgroup" {
  type        = bool
  default     = false
  nullable    = false
  description = "Permitir destruir el historial del grupo Athena exclusivo de la demo al retirarlo. No vacía buckets."
}

resource "aws_athena_workgroup" "demo" {
  count         = var.servicios_gestionados ? 1 : 0
  name          = "${var.prefijo}-demo"
  force_destroy = var.vaciar_historial_workgroup
  configuration {
    enforce_workgroup_configuration    = true
    publish_cloudwatch_metrics_enabled = false
    result_configuration {
      output_location = "s3://${aws_s3_bucket.analitica.id}/resultados-athena/"
      encryption_configuration {
        encryption_option = "SSE_S3"
      }
    }
  }
}
