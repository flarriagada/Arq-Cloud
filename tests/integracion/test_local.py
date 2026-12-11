"""Regresiones del aislamiento de la demo. No requieren servidor."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import ingesta
import local


class EntornoTest(unittest.TestCase):
    def test_aislar_arranque(self):
        ajenas = ["AWS_PROFILE", "AWS_ENDPOINT_URL", "TF_VAR_endpoint", "PERSIST_STATE",
                  "STATE_DIR", "S3_PERSIST", "S3_DATA_DIR", "LOCALSTACK_PERSISTENCE", "SERVICES"]
        with patch.dict(os.environ, dict.fromkeys(ajenas, "heredado")), \
                patch.object(sys, "argv", ["local.py", "iniciar"]), \
                patch("local.subprocess.call") as llamada:
            local.main()
        env = llamada.call_args.kwargs["env"]
        self.assertEqual(set(ajenas) & env.keys(), {"AWS_ENDPOINT_URL"})
        self.assertEqual(env["AUTH"], "true")
        self.assertEqual(env["AWS_ENDPOINT_URL"], "http://127.0.0.1:4567")
        self.assertEqual(env["BIND_HOST"], "127.0.0.1")
        self.assertTrue(env["DOCKER_HOST"].endswith("/no-docker.sock"))

    def test_preflight_rechaza_servidor_sin_firma(self):
        with patch("local.http.client.HTTPConnection") as conexion:
            respuesta = conexion.return_value.getresponse.return_value
            respuesta.status = 200
            respuesta.read.return_value = (
                b'{"auth":"disabled","services":["s3","sqs","iam","lambda","cognito-idp",'
                b'"dynamodb","apigateway","logs","sts"]}'
            )
            with self.assertRaisesRegex(ValueError, "firmas"):
                local.verificar("http://127.0.0.1:4567")

    def test_destinos_invalidos(self):
        for url in ("", "https://s3.amazonaws.com", "http://127.0.0.1:70000",
                    "http://127.0.0.1:4567@externo.invalid", "http://ministack:4567"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                local.destino(url)

    def test_sin_perfil_heredado(self):
        endpoint = "http://127.0.0.1:4567"
        origen = ingesta.origen_url(ingesta.destino(endpoint))
        with patch.dict(os.environ, {"AWS_PROFILE": "perfil-inexistente", "AWS_ENDPOINT_URL": "https://externo.invalid"}):
            for cliente in ingesta.clientes_locales(endpoint, origen):
                self.assertEqual(cliente.meta.endpoint_url, endpoint)
                cliente.close()
        with self.assertRaises(ingesta.ErrorIngesta):
            ingesta.destino("http://127.0.0.1:4566/algo", origen)
