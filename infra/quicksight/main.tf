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
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.cuenta))
    error_message = "Usa el identificador del proyecto de Ohio."
  }
}

variable "prefijo" {
  type = string
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,33}[a-z0-9]$", var.prefijo)) && var.prefijo != "h3-integrado"
    error_message = "Usa el prefijo del despliegue de AWS."
  }
}

variable "autor_arn" {
  type = string
  validation {
    condition     = can(regex("^arn:aws:quicksight:us-east-2:${var.cuenta}:user/[^/]+/[^*?]+$", var.autor_arn))
    error_message = "Se requiere un usuario interno de QuickSight del mismo proyecto en Ohio."
  }
}

variable "fechas" {
  type = set(string)
  validation {
    condition = length(var.fechas) > 0 && length(var.fechas) <= 31 && alltrue([
      for dia in var.fechas : can(regex("^\\d{4}-\\d{2}-\\d{2}$", dia)) && can(formatdate("YYYY-MM-DD", "${dia}T00:00:00Z"))
    ])
    error_message = "Selecciona entre 1 y 31 fechas UTC válidas AAAA-MM-DD."
  }
}

provider "aws" {
  region              = "us-east-2"
  allowed_account_ids = [var.cuenta]
}

locals {
  id = "${var.prefijo}-llamadas-a"
  sql = templatefile("${path.module}/indicadores.sql.tftpl", {
    base   = replace("${var.prefijo}_analitica", "-", "_")
    fechas = join(", ", [for d in sort(tolist(var.fechas)) : "'${d}'"])
  })
}

resource "aws_quicksight_data_source" "athena" {
  depends_on     = [aws_iam_role_policy.lectura_analitica]
  data_source_id = "${local.id}-athena"
  lifecycle {
    create_before_destroy = true
  }
  name = "${var.prefijo} - Athena"
  type = "ATHENA"
  parameters {
    athena {
      work_group = "${var.prefijo}-demo"
    }
  }
  permission {
    principal = var.autor_arn
    actions   = ["quicksight:DescribeDataSource", "quicksight:DescribeDataSourcePermissions", "quicksight:PassDataSource"]
  }
}

resource "aws_quicksight_data_set" "resumen" {
  data_set_id = "${local.id}-resumen"
  lifecycle {
    create_before_destroy = true
  }
  name        = "${var.prefijo} - Resumen de llamadas"
  import_mode = "DIRECT_QUERY"
  physical_table_map {
    physical_table_map_id = "resumen"
    custom_sql {
      data_source_arn = aws_quicksight_data_source.athena.arn
      name            = "Resumen"
      sql_query       = local.sql
      dynamic "columns" {
        for_each = ["fecha", "categoria", "tema", "llamadas", "reclamos", "porcentaje"]
        content {
          name = columns.value
          type = ["STRING", "STRING", "STRING", "INTEGER", "INTEGER", "DECIMAL"][columns.key]
        }
      }
    }
  }
  permissions {
    principal = var.autor_arn
    actions   = ["quicksight:DescribeDataSet", "quicksight:DescribeDataSetPermissions", "quicksight:PassDataSet", "quicksight:DescribeIngestion", "quicksight:ListIngestions"]
  }
}

resource "aws_quicksight_dashboard" "llamadas" {
  dashboard_id        = local.id
  name                = "Llamadas de empresa A · ${var.prefijo}"
  version_description = "Indicadores del call center en UTC"
  permissions {
    principal = var.autor_arn
    actions   = ["quicksight:DescribeDashboard", "quicksight:ListDashboardVersions", "quicksight:QueryDashboard"]
  }
  definition {
    data_set_identifiers_declarations {
      identifier   = "resumen"
      data_set_arn = aws_quicksight_data_set.resumen.arn
    }
    sheets {
      sheet_id     = "llamadas"
      name         = "Atención al cliente"
      content_type = "INTERACTIVE"
      layouts {
        configuration {
          grid_layout {
            dynamic "elements" {
              for_each = ["llamadas", "reclamos", "porcentaje", "por-categoria", "por-tema", "por-fecha"]
              content {
                element_id   = elements.value
                element_type = "VISUAL"
                column_index = (elements.key % 3) * 12
                column_span  = 12
                row_index    = elements.key < 3 ? 0 : 5
                row_span     = elements.key < 3 ? 5 : 11
              }
            }
          }
        }
      }
      dynamic "visuals" {
        for_each = [
          { campo = "llamadas", titulo = "Total de llamadas" },
          { campo = "reclamos", titulo = "Total de reclamos" },
          { campo = "porcentaje", titulo = "Reclamos del periodo (%)" }
        ]
        iterator = kpi
        content {
          kpi_visual {
            visual_id = kpi.value.campo
            title {
              visibility = "VISIBLE"
              format_text {
                plain_text = kpi.value.titulo
              }
            }
            chart_configuration {
              field_wells {
                values {
                  numerical_measure_field {
                    field_id = "total-${kpi.value.campo}"
                    column {
                      column_name         = kpi.value.campo
                      data_set_identifier = "resumen"
                    }
                    aggregation_function {
                      simple_numerical_aggregation = kpi.value.campo == "porcentaje" ? "MAX" : "SUM"
                    }
                  }
                }
              }
            }
          }
        }
      }
      dynamic "visuals" {
        for_each = { categoria = "Llamadas por categoría", tema = "Motivos de contacto", fecha = "Llamadas por día UTC" }
        iterator = barra
        content {
          bar_chart_visual {
            visual_id = "por-${barra.key}"
            title {
              visibility = "VISIBLE"
              format_text {
                plain_text = barra.value
              }
            }
            chart_configuration {
              orientation = barra.key == "fecha" ? "VERTICAL" : "HORIZONTAL"
              field_wells {
                bar_chart_aggregated_field_wells {
                  category {
                    categorical_dimension_field {
                      field_id = "grupo-${barra.key}"
                      column {
                        column_name         = barra.key
                        data_set_identifier = "resumen"
                      }
                    }
                  }
                  values {
                    numerical_measure_field {
                      field_id = "conteo-${barra.key}"
                      column {
                        column_name         = "llamadas"
                        data_set_identifier = "resumen"
                      }
                      aggregation_function {
                        simple_numerical_aggregation = "SUM"
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}

output "dashboard_url" {
  value = "https://us-east-2.quicksight.aws.amazon.com/sn/dashboards/${aws_quicksight_dashboard.llamadas.dashboard_id}"
}
