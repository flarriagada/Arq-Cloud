"""Comprueba la actualización de scopes que ejecuta el proveedor AWS."""
import json
import unittest
from unittest.mock import patch

from ministack.services import apigateway_v1

from scripts.ministack_local import corregir_scopes


class ScopesMinistackTest(unittest.TestCase):
    def test_actualizacion_de_metodos_cognito(self):
        gateway = apigateway_v1
        recursos = {"api": {"ruta": {"resourceMethods": {}}}}
        with patch.object(gateway, "_resources", recursos), patch.object(
            gateway, "_apply_patch", gateway._apply_patch
        ), patch.object(gateway, "_v1_response", gateway._v1_response):
            corregir_scopes(gateway)
            for metodo, scope in (
                ("GET", "aws.cognito.signin.user.admin"),
                ("POST", "llamadas/carga"),
            ):
                with self.subTest(metodo=metodo):
                    gateway._put_method("api", "ruta", metodo, {
                        "authorizationType": "COGNITO_USER_POOLS",
                        "authorizerId": "cognito",
                        "authorizationScopes": ["anterior"],
                    })
                    codigo, _, cuerpo = gateway._update_method("api", "ruta", metodo, {
                        "patchOperations": [
                            {"op": "add", "path": "/authorizationScopes", "value": scope},
                            {"op": "remove", "path": "/authorizationScopes", "value": "anterior"},
                        ],
                    })
                    self.assertEqual(codigo, 200)
                    self.assertEqual(json.loads(cuerpo)["authorizationScopes"], [scope])
                    _, _, cuerpo = gateway._get_method("api", "ruta", metodo)
                    datos = json.loads(cuerpo)
                    self.assertEqual(datos["authorizationScopes"], [scope])
                    self.assertEqual(datos["authorizationType"], "COGNITO_USER_POOLS")
                    self.assertEqual(datos["authorizerId"], "cognito")

    def test_listado_recupera_scope_guardado_como_texto(self):
        gateway = apigateway_v1
        previo = {"httpMethod": "POST", "authorizationScopes": "llamadas/carga"}
        recursos = {"api": {"ruta": {"resourceMethods": {"POST": previo}}}}
        with patch.multiple(gateway, _resources=recursos, _rest_apis={"api": {}},
                            _apply_patch=gateway._apply_patch, _v1_response=gateway._v1_response):
            corregir_scopes(gateway)
            codigo, _, cuerpo = gateway._get_resources("api", {})
        self.assertEqual(codigo, 200)
        metodo = json.loads(cuerpo)["item"][0]["resourceMethods"]["POST"]
        self.assertEqual(metodo["authorizationScopes"], ["llamadas/carga"])
