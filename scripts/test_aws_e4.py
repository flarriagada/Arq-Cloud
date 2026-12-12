import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from scripts import aws_e4 as e4
from scripts import limpieza_aws as limpieza
from scripts import paquete_aws

OBJETIVO = dict(cuenta="111122223333", prefijo="h3-demo", region="us-east-2")
DATOS = dict(OBJETIVO, audio_bucket="h3-demo-audio", analytics_bucket="h3-demo-analitica")
CLAVE = "raw/empresa_a/12345678-1234-4567-8901-123456789012/original.wav"


class PreparacionTest(unittest.TestCase):
    def test_preparar_no_necesita_perfil(self):
        with patch.dict(os.environ, {"AWS_PROFILE": "ajeno", "AWS_SECRET_ACCESS_KEY": "test",
                                     "TF_VAR_x": "1", "TF_CLI_ARGS_apply": "-auto-approve"}), \
                patch.object(e4, "Session") as sesion, patch.object(e4, "construir"), \
                patch.object(e4, "terraform") as tf, patch.object(Path, "is_dir", return_value=True), \
                patch.object(e4, "ZIP"), patch("builtins.print"):
            e4.preparar()
        sesion.assert_not_called()
        self.assertEqual([c.args[1] for c in tf.call_args_list], ["init", "fmt", "validate", "test"])
        for llamada in tf.call_args_list:
            env = llamada.args[0]
            self.assertEqual(env["AWS_CONFIG_FILE"], os.devnull)
            self.assertFalse({"AWS_PROFILE", "AWS_SECRET_ACCESS_KEY", "TF_VAR_x", "TF_CLI_ARGS_apply"} & env.keys())

    def test_rechazar_cuenta_prefijo_y_endpoint(self):
        for cuenta, prefijo in (("000000000000", "demo"), ("123", "demo"),
                                (OBJETIVO["cuenta"], "h3-integrado"), (OBJETIVO["cuenta"], "../demo")):
            with self.assertRaises(ValueError):
                e4.validar(cuenta, prefijo)
        with patch.dict(os.environ, {"AWS_ENDPOINT_URL_STS": "http://localhost:4567"}), \
                patch.object(e4, "Session") as sesion, self.assertRaises(ValueError):
            e4.identificar(OBJETIVO["cuenta"], "arq-cloud")
        sesion.assert_not_called()

    @patch.dict(os.environ, {}, clear=True)
    @patch.object(e4, "Session")
    def test_identidad_y_credenciales(self, session):
        cliente = session.return_value
        cliente.get_scoped_config.return_value = {"region": e4.REGION}
        sts = cliente.create_client.return_value
        for cuenta, arn in [("000000000000", "user/operador"), (OBJETIVO["cuenta"], "arn:aws:iam::111122223333:root")]:
            sts.get_caller_identity.return_value = dict(Account=cuenta, Arn=arn)
            with self.assertRaises(ValueError):
                e4.identificar(OBJETIVO["cuenta"], "arq-cloud")
        cliente.get_credentials.return_value.token = None
        with self.assertRaises(ValueError):
            e4.identificar(OBJETIVO["cuenta"], "arq-cloud")

    def test_plan_sin_reemplazos_y_contexto_inmutable(self):
        variables = dict(OBJETIVO, lambda_zip="build/handlers.zip")
        doc = {"variables": {k: {"value": v} for k,v in variables.items()},
               "resource_changes": [{"change": {"actions": ["delete", "create"]}}]}
        for destruir in (True, False):
            with self.assertRaises(ValueError):
                e4.validar_plan(doc, OBJETIVO, destruir)
        doc["resource_changes"][0]["change"]["actions"] = ["delete"]
        e4.validar_plan(doc, OBJETIVO, True)
        with self.assertRaises(ValueError):
            e4.validar_plan(doc, dict(OBJETIVO, prefijo="otro"), True)
        with TemporaryDirectory() as tmp:
            plan = Path(tmp) / "cierre.tfplan"
            plan.write_bytes(b"primero")
            huella = e4.huella_plan(plan, OBJETIVO, True)
            plan.write_bytes(b"segundo")
            self.assertNotEqual(e4.huella_plan(plan, OBJETIVO, True), huella)

    def test_estado_parcial_exige_correspondencia_y_omite_solo_recursos_ausentes(self):
        recurso = dict(mode="managed", address="module.llamadas.aws_s3_bucket.audio",
                       values=dict(id="h3-demo-audio"))
        estado = dict(values=dict(root_module=dict(child_modules=[dict(resources=[recurso])])))
        with TemporaryDirectory() as tmp, patch.object(e4, "terraform", return_value=estado), \
                patch.object(e4, "INFRA", Path(tmp)), patch.object(e4, "BUILD", Path(tmp)):
            (Path(tmp) / "terraform.tfstate").touch()
            with self.assertRaises(ValueError):
                e4.estado({}, OBJETIVO)
            (Path(tmp) / "objetivo.json").write_text(json.dumps(OBJETIVO))
            self.assertEqual(e4.estado({}, OBJETIVO, True), dict(OBJETIVO, audio_bucket="h3-demo-audio"))
            with self.assertRaises(ValueError):
                e4.estado({}, dict(OBJETIVO, cuenta="999999999999"))
            recurso["values"]["id"] = "ajeno"
            with self.assertRaises(ValueError):
                e4.estado({}, OBJETIVO)

    def test_zip_portable_sin_muestras(self):
        with TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "handlers.zip"
            paquete_aws.construir(zip_path)
            with ZipFile(zip_path) as z:
                self.assertIn("backend/transcribe.py", z.namelist())
                self.assertIn("analitica/src/etl.py", z.namelist())
                self.assertIn("botocore/__init__.py", z.namelist())
                for nombre in z.namelist():
                    self.assertFalse(nombre.endswith((".mp3", ".wav", ".docx", ".tfstate", ".pyc")))
                    self.assertFalse(nombre.startswith(("backend/test_", "scripts/", "infra/", "faster_whisper/")))


class LimpiezaTest(unittest.TestCase):
    def setUp(self):
        self.sesion = Mock()
        self.s3 = self.sesion.create_client.return_value
        self.s3.get_bucket_tagging.return_value = dict(TagSet=[
            dict(Key="Proyecto", Value="ArqCloud"), dict(Key="Entorno", Value="h3-demo")])
        self.s3.get_bucket_versioning.return_value = {}
        self.objeto = dict(Key=CLAVE, ETag='"abc"', Size=42)
        self.paginador = self.s3.get_paginator.return_value
        self.paginador.paginate.side_effect = self.paginas

    def paginas(self, Bucket, ExpectedBucketOwner):
        self.assertEqual(ExpectedBucketOwner, OBJETIVO["cuenta"])
        if Bucket == DATOS["audio_bucket"]:
            return [dict(Contents=[self.objeto])]
        return [dict(Contents=[dict(Key="scripts/etl.py")])]

    def test_bloquea_objetos_ajenos_versiones_y_etiquetas(self):
        self.objeto["Key"] = "raw/empresa_b/documento.txt"
        with self.assertRaises(ValueError):
            limpieza.gestionar(self.sesion, DATOS, "vaciar", "foo")
        self.objeto["Key"] = CLAVE
        self.s3.get_bucket_versioning.return_value = dict(Status="Suspended")
        with self.assertRaises(ValueError):
            limpieza.inventario(self.s3, DATOS)
        self.s3.get_bucket_versioning.return_value = {}
        self.s3.get_bucket_tagging.return_value = dict(TagSet=[])
        with self.assertRaises(ValueError):
            limpieza.inventario(self.s3, DATOS)
        self.s3.delete_object.assert_not_called()

    @patch("builtins.print")
    def test_solo_las_claves_aprobadas_con_etag(self, _):
        with patch("builtins.print") as mostrar:
            limpieza.gestionar(self.sesion, DATOS, "inventario")
            codigo = mostrar.call_args.args[-1]
        self.s3.delete_object.assert_not_called()
        with self.assertRaises(ValueError):
            limpieza.gestionar(self.sesion, DATOS, "destruir")
        self.objeto["ETag"] = '"otro"'
        with self.assertRaises(ValueError):
            limpieza.gestionar(self.sesion, DATOS, "vaciar", codigo)
        self.s3.delete_object.assert_not_called()
        self.objeto["ETag"] = '"abc"'
        self.s3.delete_object.side_effect = lambda **kw: setattr(self.paginador.paginate, "side_effect", lambda **kw: [{}])
        limpieza.gestionar(self.sesion, DATOS, "vaciar", codigo)
        self.s3.delete_object.assert_called_once_with(Bucket=DATOS["audio_bucket"], Key=CLAVE,
                                                     ExpectedBucketOwner=DATOS["cuenta"], IfMatch='"abc"')
