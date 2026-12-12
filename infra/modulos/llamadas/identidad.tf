locals {
  empresas = toset(["empresa_a", "empresa_b"])
  identidad = {
    TRANSCRIPTION_PROVIDER = var.transcription_provider
    POOL_ID                = aws_cognito_user_pool.llamadas.id
    LECTURA_CLIENT_ID      = aws_cognito_user_pool_client.lectura.id
    CARGA_CLIENT_IDS       = jsonencode({ for empresa, cliente in aws_cognito_user_pool_client.carga : empresa => cliente.id })
  }
}

resource "aws_cognito_user_pool" "llamadas" {
  name = "${var.prefijo}-usuarios"

  admin_create_user_config {
    allow_admin_create_user_only = true
  }
}

resource "aws_cognito_user_group" "supervisor" {
  for_each     = local.empresas
  name         = "supervisor_${each.key}"
  user_pool_id = aws_cognito_user_pool.llamadas.id
}

resource "aws_cognito_resource_server" "llamadas" {
  identifier   = "llamadas"
  name         = "${var.prefijo}-api"
  user_pool_id = aws_cognito_user_pool.llamadas.id

  scope {
    scope_name        = "carga"
    scope_description = "Registrar una llamada de la empresa del cliente"
  }
}

resource "aws_cognito_user_pool_client" "carga" {
  for_each                             = local.empresas
  name                                 = "${var.prefijo}-carga-${each.key}"
  user_pool_id                         = aws_cognito_user_pool.llamadas.id
  generate_secret                      = true
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["client_credentials"]
  allowed_oauth_scopes                 = aws_cognito_resource_server.llamadas.scope_identifiers
}

resource "aws_cognito_user_pool_client" "lectura" {
  name                = "${var.prefijo}-lectura"
  user_pool_id        = aws_cognito_user_pool.llamadas.id
  generate_secret     = false
  explicit_auth_flows = ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
}

resource "aws_api_gateway_authorizer" "usuarios" {
  name            = "${var.prefijo}-usuarios"
  rest_api_id     = aws_api_gateway_rest_api.llamadas.id
  type            = "COGNITO_USER_POOLS"
  provider_arns   = [aws_cognito_user_pool.llamadas.arn]
  identity_source = "method.request.header.Authorization"
}
