"""Contrato del despliegue gestionado sin conectarse a AWS."""
import json
import os
import unittest
from unittest.mock import patch
from uuid import uuid4
from urllib.parse import urlsplit

from backend import consulta, registro
from backend.test_identidad import CONFIG, contexto


class MotorTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, dict(
            CONFIG, TABLE_NAME="llamadas", AUDIO_BUCKET="audio", TRANSCRIPTION_PROVIDER="transcribe"
        ), clear=True))

    def test_firma_para_el_bucket_regional(self):
        sesion = registro.boto3.Session(region_name="us-east-2", aws_access_key_id="test",
                                        aws_secret_access_key="test")
        with patch.object(registro.boto3, "client", side_effect=sesion.client):
            url = registro.cliente_rol("s3").generate_presigned_url(
                "put_object", Params=dict(Bucket="h3-demo-audio", Key="raw/prueba", IfNoneMatch="*"))
        self.assertEqual(urlsplit(url).hostname, "h3-demo-audio.s3.us-east-2.amazonaws.com")

    def test_sin_claves_locales_ni_endpoint_de_prueba(self):
        with patch.object(registro.boto3, "client") as sdk:
            registro.cliente_rol("s3")
            self.assertEqual(set(sdk.call_args.kwargs), {"config"})
            self.assertEqual(sdk.call_args.kwargs["config"].signature_version, "s3v4")
            for k in ("LOCAL_ENDPOINT", "PUBLIC_ENDPOINT"):
                with patch.dict(os.environ, {k: "http://127.0.0.1:4567"}):
                    with self.assertRaises(ValueError):
                        registro.cliente_rol("transcribe")
            sdk.assert_called_once()

    def test_registro_y_consulta_por_rol(self):
        ident = str(uuid4())
        control = dict(tipo="control", company_id="empresa_a", call_id=ident, version=1,
                       estado=registro.PENDIENTE, content_type="audio/wav", bytes=44,
                       audio_bucket="audio", audio_key=registro.clave_audio("empresa_a", ident))
        post = dict(httpMethod="POST", requestContext=contexto("carga"),
                    headers={"Idempotency-Key": "prueba"},
                    body=json.dumps(dict(content_type="audio/wav", bytes=44, fecha_llamada="2026-12-11")))
        get = dict(httpMethod="GET", requestContext=contexto("consulta"),
                   pathParameters=dict(call_id=ident))
        with patch.object(registro.boto3, "client") as sdk, \
                patch.object(registro, "reservar", return_value=control), \
                patch.object(consulta, "leer", return_value=control):
            sdk.return_value.generate_presigned_url.return_value = "url-simulada"
            self.assertEqual(registro.handler(post, None)["statusCode"], 202)
            self.assertEqual(consulta.handler(get, None)["statusCode"], 200)
            self.assertEqual([c.args[0] for c in sdk.call_args_list], ["dynamodb", "s3", "dynamodb"])
