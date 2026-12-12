import json
import os
import time
import unittest
from unittest.mock import patch

from backend.identidad import AccesoDenegado, empresa_autorizada

CONFIG = dict(POOL_ID="us-east-1_pool", AWS_REGION="us-east-1", LECTURA_CLIENT_ID="supervisores",
              CARGA_CLIENT_IDS=json.dumps({"empresa_a": "cargaA", "empresa_b": "cargaB"}))


def contexto(operacion, empresa="empresa_a", **cambios):
    ahora = int(time.time())
    claims = dict(iss="https://cognito-idp.us-east-1.amazonaws.com/us-east-1_pool",
                  token_use="access", iat=str(ahora), exp=str(ahora + 300))
    if operacion == "carga":
        cliente = json.loads(CONFIG["CARGA_CLIENT_IDS"])[empresa]
        claims.update(client_id=cliente, sub=cliente, scope="llamadas/carga")
    else:
        claims.update(client_id="supervisores", sub="persona", scope="aws.cognito.signin.user.admin")
        claims["cognito:groups"] = f"[supervisor_{empresa}]"
    claims.update(cambios)
    return {"authorizer": {"claims": claims}}


@patch.dict(os.environ, CONFIG)
class IdentidadTest(unittest.TestCase):
    @patch("backend.identidad.time.time", return_value=1797031958)
    def test_fechas_gateway_rest(self, _):
        inicio = "Fri Dec 11 23:32:33 UTC 2026"
        fin = "Sat Dec 12 00:32:33 GMT 2026"
        for op in ("carga", "consulta"):
            ctx = contexto(op, iat=inicio, exp=fin)
            self.assertEqual(empresa_autorizada(dict(requestContext=ctx), op), "empresa_a")
            for cambios in (dict(exp=inicio), dict(iat=fin), dict(nbf=fin),
                            dict(exp=fin.replace("GMT", "PST")), dict(iat=False)):
                with self.assertRaises(AccesoDenegado):
                    empresa_autorizada(dict(requestContext=contexto(op, **cambios)), op)

    def test_contexto_verificado_obligatorio(self):
        for cambios in [dict(exp="1"), dict(iat="9999999999"), dict(nbf="9999999999"),
                        dict(iss="otro"), dict(client_id="otro"), dict(token_use="id"),
                        dict(scope=""), dict(sub="otra")]:
            with self.subTest(cambios=cambios), self.assertRaises(AccesoDenegado):
                empresa_autorizada(dict(requestContext=contexto("carga", **cambios)), "carga")
        with self.assertRaises(AccesoDenegado):
            empresa_autorizada(dict(headers={"Authorization": "Bearer inventado"}), "consulta")

    def test_rol_y_empresa_no_se_eligen_por_parametros(self):
        for empresa in ("empresa_a", "empresa_b"):
            for op, otra in (("carga", "consulta"), ("consulta", "carga")):
                evento = dict(requestContext=contexto(op, empresa), company_id="ajena")
                self.assertEqual(empresa_autorizada(evento, op), empresa)
                with self.assertRaises(AccesoDenegado):
                    empresa_autorizada(evento, otra)

    def test_grupos_ambiguos_o_ausentes(self):
        for grupo in (None, "supervisor_ajena", "[supervisor_empresa_a supervisor_empresa_b]"):
            with self.assertRaises(AccesoDenegado):
                ctx = contexto("consulta", **{"cognito:groups": grupo})
                empresa_autorizada(dict(requestContext=ctx), "consulta")
