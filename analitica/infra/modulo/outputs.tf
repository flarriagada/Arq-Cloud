output "analytics_bucket" {
  value = aws_s3_bucket.analitica.id
}
output "source_table" {
  value = var.tabla
}
output "glue_job_name" {
  value = try(aws_glue_job.etl[0].name, "")
}
output "athena_database" {
  value = try(aws_glue_catalog_database.analitica[0].name, "")
}
output "athena_table" {
  value = try(aws_glue_catalog_table.llamadas[0].name, "")
}
output "athena_workgroup" {
  value = try(aws_athena_workgroup.demo[0].name, "")
}

# Se genera un documento para el rol interno de la demo. No se adjunta a
# estudiantes, identidades externas ni cuentas de clientes de manera implícita.
output "demo_operator_policy_json" {
  value = var.servicios_gestionados ? jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["glue:StartJobRun", "glue:GetJobRun"]
        Resource = aws_glue_job.etl[0].arn
      },
      {
        Effect   = "Allow"
        Action   = ["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:GetWorkGroup"]
        Resource = aws_athena_workgroup.demo[0].arn
      },
      {
        Effect = "Allow"
        Action = ["glue:GetDatabase", "glue:GetTable", "glue:GetPartitions"]
        Resource = [
          "arn:${local.ddb_arn_prefix[1]}:glue:${local.ddb_arn_prefix[3]}:${local.ddb_arn_prefix[4]}:catalog",
          aws_glue_catalog_database.analitica[0].arn,
          aws_glue_catalog_table.llamadas[0].arn
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]
        Resource = aws_s3_bucket.analitica.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = aws_s3_bucket.analitica.arn
        Condition = { StringLike = {
          "s3:prefix" = ["curated", "curated/*", "resultados-athena", "resultados-athena/*"]
        } }
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${aws_s3_bucket.analitica.arn}/curated/*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
        Resource = "${aws_s3_bucket.analitica.arn}/resultados-athena/*"
      }
    ]
  }) : ""
}
