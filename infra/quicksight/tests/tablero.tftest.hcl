mock_provider "aws" {
  override_during = plan
  mock_resource "aws_quicksight_data_source" {
    defaults = { arn = "arn:aws:quicksight:us-east-2:111122223333:datasource/h3-demo-llamadas-a-athena" }
  }
  mock_resource "aws_quicksight_data_set" {
    defaults = { arn = "arn:aws:quicksight:us-east-2:111122223333:dataset/h3-demo-llamadas-a-resumen" }
  }
}
variables {
  cuenta    = "111122223333"
  prefijo   = "h3-demo"
  fechas    = ["2026-12-11", "2026-12-12"]
  autor_arn = "arn:aws:quicksight:us-east-2:111122223333:user/default/docente"
}
run "panel_privado" {
  command = plan
  assert {
    condition     = length(toset([aws_quicksight_data_source.athena.data_source_id, aws_quicksight_data_set.resumen.data_set_id, aws_quicksight_dashboard.llamadas.dashboard_id])) == 3
    error_message = "La fuente, el conjunto y el tablero deben tener identificadores distintos."
  }
  assert {
    condition     = length(one(one(aws_quicksight_dashboard.llamadas.definition).sheets).visuals) == 6 && one(aws_quicksight_dashboard.llamadas.permissions).principal == var.autor_arn && aws_quicksight_data_set.resumen.import_mode == "DIRECT_QUERY"
    error_message = "Se esperan seis vistas privadas sobre Athena."
  }
  assert {
    condition     = strcontains(local.sql, "company_id = 'empresa_a' AND fecha IN ('2026-12-11', '2026-12-12')") && !can(regex("call_id|texto|SELECT \\*", local.sql))
    error_message = "El SQL solo debe devolver agregados del periodo."
  }
}
run "fecha_invalida" {
  command = plan
  variables { fechas = ["2026-02-30"] }
  expect_failures = [var.fechas]
}
run "otra_cuenta" {
  command = plan
  variables { autor_arn = "arn:aws:quicksight:us-east-2:333322221111:user/default/otro" }
  expect_failures = [var.autor_arn]
}
