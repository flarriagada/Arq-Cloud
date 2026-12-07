output "source_table" {
  value = module.analitica.source_table
}
output "analytics_bucket" {
  value = module.analitica.analytics_bucket
}
output "glue_job_name" {
  value = module.analitica.glue_job_name
}
output "athena_database" {
  value = module.analitica.athena_database
}
output "athena_table" {
  value = module.analitica.athena_table
}
output "athena_workgroup" {
  value = module.analitica.athena_workgroup
}
output "demo_operator_policy_json" {
  value = module.analitica.demo_operator_policy_json
}
