import base64
from hashlib import sha256
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from backend.test_identidad import CONFIG, contexto
from backend import registro


@mock_aws
class RegistroTest(unittest.TestCase):
    def setUp(self):
        self.entorno = {
            "TABLE_NAME": "registro",
            "AUDIO_BUCKET": "audio-local",
            **CONFIG,
            "LOCAL_ENDPOINT": "http://host.docker.internal:4566",
            "PUBLIC_ENDPOINT": "http://127.0.0.1:4566",
            "AWS_REGION": "us-east-1",
        }
        parche = patch.dict(os.environ, self.entorno)
        parche.start()
        self.addCleanup(parche.stop)
        self.tabla = boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName="registro",
            KeySchema=[
                {"AttributeName": "company_id", "KeyType": "HASH"},
                {"AttributeName": "registro_id", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[{"AttributeName": campo, "AttributeType": "S"}
                                  for campo in ("company_id", "registro_id")],
            BillingMode="PAY_PER_REQUEST",
        )
        cliente_boto3 = boto3.client

        def cliente_moto(servicio, **opciones):
            if servicio == "dynamodb":
                # Moto intercepta el host estándar de DynamoDB en memoria.
                self.assertEqual(opciones.pop("endpoint_url"), self.entorno["LOCAL_ENDPOINT"])
            return cliente_boto3(servicio, **opciones)

        clientes = patch("backend.registro.boto3.client", side_effect=cliente_moto)
        clientes.start()
        self.addCleanup(clientes.stop)

    def evento(self, **cambios):
        metadatos = dict(content_type="audio/wav", bytes=320044,
                         fecha_llamada="2026-12-11T23:30:00-03:00")
        metadatos.update(cambios)
        return dict(httpMethod="POST", requestContext=contexto("carga"), headers={"IDEMPOTENCY-Key": "prueba-123"},
                    body=json.dumps(metadatos, allow_nan=False))

    def enviar(self, evento):
        respuesta = registro.handler(evento, None)
        self.assertEqual(respuesta["headers"]["Cache-Control"], "no-store")
        return respuesta["statusCode"], json.loads(respuesta["body"])

    def control(self, call_id):
        return self.tabla.get_item(Key=dict(company_id="empresa_a",
                                           registro_id=f"CONTROL#{call_id}"))["Item"]

    def test_log_de_registro_sin_url_o_clave_de_idempotencia(self):
        with self.assertLogs("backend.registro", level="INFO") as salida:
            codigo, datos = self.enviar(self.evento())
        evento = json.loads(salida.records[-1].getMessage())
        self.assertEqual(evento["call_id"], datos["call_id"])
        self.assertEqual(evento["http"], codigo)
        self.assertNotIn("prueba-123", str(evento))
        self.assertNotIn("X-Amz", str(evento))

    def test_reserva_archivo_y_firma_put(self):
        estado, cuerpo = self.enviar(self.evento())
        self.assertEqual(estado, 202)
        call_id = cuerpo["call_id"]
        self.assertEqual(UUID(call_id).version, 4)
        self.assertEqual(cuerpo["estado"], "AWAITING_UPLOAD")
        self.assertEqual(cuerpo["expires_in"], 300)
        self.assertEqual(cuerpo["headers"], {
            "Content-Type": "audio/wav", "Content-Length": "320044", "If-None-Match": "*",
        })

        clave = f"raw/empresa_a/{call_id}/original.wav"
        url = urlsplit(cuerpo["upload_url"])
        firma = parse_qs(url.query)
        self.assertEqual(url.netloc, "127.0.0.1:4566")
        self.assertEqual(url.path, f"/audio-local/{clave}")
        self.assertEqual(firma["X-Amz-Algorithm"], ["AWS4-HMAC-SHA256"])
        self.assertEqual(firma["X-Amz-Expires"], ["300"])
        self.assertEqual(firma["X-Amz-SignedHeaders"], ["content-length;content-type;host;if-none-match"])
        self.assertTrue(firma["X-Amz-Credential"][0].startswith("test/"))

        control = self.control(call_id)
        campos = ("tipo", "fecha", "audio_bucket", "audio_key", "estado", "version", "bytes")
        self.assertEqual(tuple(control[campo] for campo in campos),
                         ("control", "2026-12-12", "audio-local", clave, "AWAITING_UPLOAD", 1, 320044))
        filas = self.tabla.scan()["Items"]
        self.assertEqual(len(filas), 2)
        indice = next(fila for fila in filas if fila["tipo"] == "idempotencia")
        self.assertEqual(indice["call_id"], call_id)
        self.assertEqual(indice["registro_id"],
                         "IDEMPOTENCIA#" + sha256(b"prueba-123").hexdigest())

    def test_reintento_equivalente_y_conflicto(self):
        _, primera = self.enviar(self.evento())
        estado, reintento = self.enviar(self.evento(fecha_llamada="2026-12-12T02:30:00Z"))
        self.assertEqual(estado, 202)
        self.assertEqual(reintento["call_id"], primera["call_id"])
        for cambio in (dict(bytes=320046), dict(fecha_llamada="2026-12-12T02:31:00Z")):
            with self.subTest(cambio=cambio):
                estado, conflicto = self.enviar(self.evento(**cambio))
                self.assertEqual(estado, 409)
                self.assertNotIn("upload_url", conflicto)
        self.assertEqual(self.tabla.scan()["Count"], 2)

    def test_otra_reserva_gana_la_escritura_condicional(self):
        _, primera = self.enviar(self.evento())
        leer_real = registro.leer
        # Emula que el índice no existía durante la primera lectura de otra solicitud.
        for cambios, codigo in (({}, 202), ({"bytes": 320046}, 409)):
            with self.subTest(cambios=cambios), patch("backend.registro.leer") as leer:
                leer.side_effect = lambda *args: None if leer.call_count == 1 else leer_real(*args)
                estado, cuerpo = self.enviar(self.evento(**cambios))
                self.assertEqual(estado, codigo)
                if codigo == 202:
                    self.assertEqual(cuerpo["call_id"], primera["call_id"])
        self.assertEqual(self.tabla.scan()["Count"], 2)

    def test_misma_clave_de_otra_empresa(self):
        _, primera = self.enviar(self.evento())
        estado, segunda = self.enviar(dict(self.evento(), requestContext=contexto("carga", "empresa_b")))
        self.assertEqual(estado, 202)
        self.assertNotEqual(segunda["call_id"], primera["call_id"])
        self.assertIn("/raw/empresa_b/", urlsplit(segunda["upload_url"]).path)
        self.assertEqual(self.tabla.scan()["Count"], 4)

    def test_reintento_procesado_no_reemite_url(self):
        _, primera = self.enviar(self.evento())
        call_id = primera["call_id"]
        self.tabla.update_item(
            Key=dict(company_id="empresa_a", registro_id=f"CONTROL#{call_id}"),
            UpdateExpression="SET estado = :e",
            ExpressionAttributeValues={":e": "SEGMENTING"},
        )
        self.assertEqual(self.enviar(self.evento()),
                         (202, {"call_id": call_id, "estado": "SEGMENTING"}))

    def test_metadatos_invalidos_no_acceden_a_servicios(self):
        casos = [
            ({"company_id": "empresa_b"}, 400),
            ({"estado": "COMPLETED"}, 400),
            ({"version": 2}, 400),
            ({"audio_key": "raw/otra"}, 400),
            ({"bytes": True}, 400),
            ({"bytes": 1.5}, 400),
            ({"bytes": 0}, 400),
            ({"bytes": registro.MAX_BYTES + 1}, 413),
            ({"content_type": "audio/mp3"}, 415),
            ({"fecha_llamada": "2026-12-11T13:00:00"}, 400),
            ({"fecha_llamada": "2026-02-29"}, 400),
        ]
        with patch("backend.registro.boto3.client") as cliente:
            for cambios, esperado in casos:
                with self.subTest(cambios=cambios):
                    estado, cuerpo = self.enviar(self.evento(**cambios))
                    self.assertEqual(estado, esperado)
                    self.assertNotIn("upload_url", cuerpo)
            cliente.assert_not_called()
        self.assertEqual(self.tabla.scan()["Count"], 0)

    def test_cabecera_ausente_repetida_y_json_invalido(self):
        casos = (
            {"headers": None},
            {"multiValueHeaders": {"Idempotency-Key": ["clave-a", "clave-b"]}},
            {"body": '{"content_type":"audio/wav","bytes":4,"bytes":6,"fecha_llamada":"2026-12-11"}'},
            {"body": "malformado"},
            {"body": "- -", "isBase64Encoded": True},
        )
        for cambios in casos:
            with self.subTest(cambios=cambios):
                estado, cuerpo = self.enviar(dict(self.evento(), **cambios))
                self.assertEqual(estado, 400)
                self.assertNotIn("upload_url", cuerpo)
        self.assertEqual(self.tabla.scan()["Count"], 0)

    def test_cuerpo_base64_y_cabecera_multivalor(self):
        evento = self.evento(bytes=registro.MAX_BYTES, fecha_llamada="2026-12-11")
        evento["body"] = base64.b64encode(evento["body"].encode("utf-8")).decode("ascii")
        evento["isBase64Encoded"] = True
        evento.pop("headers")
        evento["multiValueHeaders"] = {"Idempotency-Key": ["prueba"]}
        estado, cuerpo = self.enviar(evento)
        self.assertEqual(estado, 202)
        self.assertEqual(self.control(cuerpo["call_id"])["fecha"], "2026-12-11")

    def test_configuracion_incompleta_o_no_local_no_crea_clientes(self):
        configuraciones = [
            {"PUBLIC_ENDPOINT": "https://s3.amazonaws.com"},
            {"PUBLIC_ENDPOINT": "http://ministack:4566"},
            {"LOCAL_ENDPOINT": "http://localhost:4566@amazonaws.com"},
            {"LOCAL_ENDPOINT": "http://localhost:4566/ruta"},
            {"LOCAL_ENDPOINT": "http://localhost:65536"},
            {"LOCAL_ENDPOINT": ""},
            {"CARGA_CLIENT_IDS": "{}"},
        ]
        with patch("backend.registro.boto3.client") as cliente:
            for cambios in configuraciones:
                with self.subTest(cambios=cambios), patch.dict(os.environ, cambios):
                    self.assertEqual(self.enviar(self.evento())[0], 500)
            with patch.dict(os.environ):
                del os.environ["TABLE_NAME"]
                self.assertEqual(self.enviar(self.evento())[0], 500)
            cliente.assert_not_called()

    def test_fallo_de_servicio_devuelve_error_seguro(self):
        error = ClientError({"Error": {"Code": "AccessDenied", "Message": "detalle interno"}}, "GetItem")
        with patch("backend.registro.leer", side_effect=error):
            self.assertEqual(self.enviar(self.evento()),
                             (503, {"error": "Registro temporalmente no disponible."}))


if __name__ == "__main__":
    unittest.main()
