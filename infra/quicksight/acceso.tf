# En esta suscripción no existe el rol s3-consumers. QuickSight usa el rol
# de servicio existente con AWSQuicksightAthenaAccess para consultar Athena.
locals {
  bucket_arn = "arn:aws:s3:::${var.prefijo}-analitica"
}

resource "aws_iam_role_policy" "lectura_analitica" {
  name = "${var.prefijo}-quicksight-empresa-a"
  role = "aws-quicksight-service-role-v0"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["s3:GetBucketLocation", "s3:ListBucketMultipartUploads"]
        Resource = local.bucket_arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = local.bucket_arn
        Condition = { StringLike = {
          "s3:prefix" = ["curated/company_id=empresa_a/*", "resultados-athena", "resultados-athena/*"]
        } }
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${local.bucket_arn}/curated/company_id=empresa_a/fecha=*/llamadas.parquet"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"]
        Resource = "${local.bucket_arn}/resultados-athena/*"
      }
    ]
  })
}
