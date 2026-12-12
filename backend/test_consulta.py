import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

import boto3
from moto import mock_aws

from backend.test_identidad import CONFIG, contexto
from backend import consulta


@mock_aws
class ConsultaTest(unittest.TestCase):
    def setUp(self):
        self.empresa, self.otro, self.call_id = "empresa_a", "empresa_b", str(uuid4())
        self.bucket, self.endpoint = "audio-local", "http://host.docker.internal:4566"
        entorno = patch.dict(os.environ, dict(TABLE_NAME="llamadas", AUDIO_BUCKET=self.bucket,
                                              **CONFIG, LOCAL_ENDPOINT=self.endpoint))
        entorno.start()
        self.addCleanup(entorno.stop)
        self.fecha = "2026-12-11"
        self.tabla = boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="llamadas",
            KeySchema=[
                {"AttributeName": "company_id", "KeyType": "HASH"},
                {"AttributeName": "registro_id", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": campo, "AttributeType": "S"} for campo in ("company_id", "registro_id")
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.s3.create_bucket(Bucket=self.bucket)
        self.servicios = []

        def cliente_moto(servicio, url):
            self.assertEqual(url, self.endpoint)
            self.servicios.append(servicio)
            return boto3.client(servicio, region_name="us-east-1")

        cliente = patch("backend.consulta.cliente_local", side_effect=cliente_moto)
        cliente.start()
        self.addCleanup(cliente.stop)

    def escribir_control(self, empresa=None, **cambios):
        item = dict(tipo="control", company_id=empresa or self.empresa, call_id=self.call_id,
                    registro_id=f"CONTROL#{self.call_id}", estado="AWAITING_UPLOAD", version=1,
                    fecha=self.fecha, audio_key="raw/interno", audio_bucket=self.bucket)
        item.update(cambios)
        self.tabla.put_item(Item=item)

    def escribir_resultado(self, version=1, **cambios):
        resultado = dict(schema_version=1, company_id=self.empresa, call_id=self.call_id,
                         fecha=self.fecha, estado="COMPLETED", version=version, categoria="reclamo",
                         tema="facturación", frecuencias={"cobraron dos veces": 1},
                         texto="transcripción privada", modelo="modelo-interno", revision_catalogo="v1")
        resultado.update(cambios)
        clave = f"processed/{self.empresa}/{self.call_id}/v{version}/resultado.json"
        self.s3.put_object(Bucket=self.bucket, Key=clave, Body=json.dumps(resultado).encode("utf-8"))

    def consultar(self, **cambios):
        evento = dict(httpMethod="GET", requestContext=contexto("consulta"), pathParameters={"call_id": self.call_id})
        evento.update(cambios)
        respuesta = consulta.handler(evento, None)
        self.assertEqual(respuesta["headers"]["Cache-Control"], "no-store")
        return respuesta["statusCode"], json.loads(respuesta["body"])

    def test_consulta_pendiente_solo_lee_control(self):
        self.escribir_control()
        self.assertEqual(self.consultar(), (200, dict(
            call_id=self.call_id, estado="AWAITING_UPLOAD", version=1, ultima_version_valida=None,
        )))
        self.assertEqual(self.servicios, ["dynamodb"])

    def test_completada_devuelve_solo_campos_publicos(self):
        self.escribir_control(estado="COMPLETED", ultima_version_valida=1)
        self.escribir_resultado()
        self.assertEqual(self.consultar(), (200, dict(
            call_id=self.call_id, estado="COMPLETED", version=1, ultima_version_valida=1,
            categoria="reclamo", tema="facturación", frecuencias={"cobraron dos veces": 1},
        )))
        self.assertEqual(self.servicios, ["dynamodb", "s3"])

    def test_log_de_consulta_solo_incluye_estado_y_metadatos_operacionales(self):
        self.escribir_control(estado="COMPLETED", ultima_version_valida=1)
        self.escribir_resultado()
        with self.assertLogs("backend.consulta", level="INFO") as salida:
            self.consultar()
        log = json.loads(salida.records[-1].getMessage())
        self.assertGreaterEqual(log.pop("duracion_ms"), 0)
        self.assertEqual(log, dict(etapa="consulta", http=200, call_id=self.call_id, version=1,
                                   estado="COMPLETED"))

    def test_b6_un_intento_fallido_conserva_el_ultimo_resultado_valido(self):
        self.escribir_control(estado="FAILED", motivo="WAV_INVALIDO")
        estado, fallo_inicial = self.consultar()
        self.assertEqual(estado, 200)
        self.assertIsNone(fallo_inicial["ultima_version_valida"])
        self.assertEqual(fallo_inicial["motivo"], "WAV_INVALIDO")
        self.assertNotIn("categoria", fallo_inicial)
        self.escribir_resultado()
        self.escribir_control(estado="COMPLETED", ultima_version_valida=1)
        self.assertEqual(self.consultar()[1]["ultima_version_valida"], 1)
        self.escribir_resultado(version=2, categoria="consulta", tema="saldo", frecuencias={"saldo": 1})
        self.escribir_control(estado="FAILED", version=2, ultima_version_valida=1, motivo="WAV_TRUNCADO")
        self.assertEqual(self.consultar(), (200, dict(
            call_id=self.call_id, estado="FAILED", version=2, ultima_version_valida=1,
            motivo="WAV_TRUNCADO", categoria="reclamo", tema="facturación",
            frecuencias={"cobraron dos veces": 1},
        )))

    def test_otra_empresa_es_indistinguible_de_una_llamada_inexistente(self):
        ausente = self.consultar()
        self.escribir_control(empresa=self.otro, estado="COMPLETED", ultima_version_valida=1)
        self.assertEqual(self.consultar(queryStringParameters={"company_id": self.otro}), ausente)
        self.assertEqual(ausente[0], 404)
        self.assertEqual(self.servicios, ["dynamodb", "dynamodb"])

    def test_resultado_inconsistente_no_sale_en_la_respuesta(self):
        self.escribir_control(estado="COMPLETED", ultima_version_valida=1)
        for cambios in ({"company_id": self.otro}, {"schema_version": 2}, {"frecuencias": {"saldo": True}}):
            with self.subTest(cambios=cambios):
                self.escribir_resultado(**cambios)
                self.assertEqual(self.consultar(), (500, {"error": "Consulta de llamada inconsistente."}))

    def test_fallo_de_s3_devuelve_error_seguro(self):
        self.escribir_control(estado="COMPLETED", ultima_version_valida=1)
        self.assertEqual(self.consultar(), (503, {"error": "Consulta temporalmente no disponible."}))

    def test_rechaza_parametros_y_endpoint_invalidos_sin_abrir_clientes(self):
        self.assertEqual(self.consultar(httpMethod="POST")[0], 405)
        self.assertEqual(self.consultar(pathParameters={"call_id": "../clave"})[0], 400)
        with patch.dict(os.environ, {"LOCAL_ENDPOINT": "https://s3.amazonaws.com"}):
            self.assertEqual(self.consultar()[0], 500)
        self.assertEqual(self.servicios, [])


if __name__ == "__main__":
    unittest.main()
