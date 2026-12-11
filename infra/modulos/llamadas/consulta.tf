resource "aws_api_gateway_resource" "consulta" {
  rest_api_id = aws_api_gateway_rest_api.llamadas.id
  parent_id   = aws_api_gateway_resource.llamadas.id
  path_part   = "{call_id}"
}

resource "aws_api_gateway_method" "consultar" {
  rest_api_id          = aws_api_gateway_rest_api.llamadas.id
  resource_id          = aws_api_gateway_resource.consulta.id
  http_method          = "GET"
  authorization        = "COGNITO_USER_POOLS"
  authorizer_id        = aws_api_gateway_authorizer.usuarios.id
  authorization_scopes = ["aws.cognito.signin.user.admin"]
  request_parameters = {
    "method.request.path.call_id" = true
  }
}

resource "aws_api_gateway_integration" "consulta" {
  rest_api_id             = aws_api_gateway_rest_api.llamadas.id
  resource_id             = aws_api_gateway_resource.consulta.id
  http_method             = aws_api_gateway_method.consultar.http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.flujo["consulta"].invoke_arn
}

resource "aws_lambda_permission" "api_consulta" {
  statement_id  = "PermitirConsulta"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.flujo["consulta"].function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.llamadas.execution_arn}/${local.etapa_api}/GET/llamadas/*"
}
