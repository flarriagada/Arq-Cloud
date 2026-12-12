import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from analitica.src.etl import preparar, resumen
from backend.resultados import ConflictoResultado, publicar_resultado


@mock_aws
class ResultadosTest(unittest.TestCase):
    def setUp(self):
        self.cliente = boto3.client("dynamodb", region_name="us-east-1")
        self.cliente.create_table(
            TableName="resultados",
            KeySchema=[{"AttributeName": "company_id", "KeyType": "HASH"},
                       {"AttributeName": "registro_id", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"}
                                  for k in ("company_id", "registro_id")],
            BillingMode="PAY_PER_REQUEST")
        self.tabla = boto3.resource("dynamodb", region_name="us-east-1").Table("resultados")

    def publicar(self, resultado=None, **cambios):
        opciones = dict(empresa_autorizada="empresa_a", call_id="C01",
                        fecha_llamada="2026-12-01T23:30:00-03:00", version=1)
        opciones.update(cambios)
        return publicar_resultado(self.cliente, "resultados",
                                  resultado if resultado is not None else
                                  {"estado": "COMPLETED", "category": " Reclamo "}, **opciones)

    def filas(self):
        return self.tabla.scan()["Items"]

    def test_normalizacion_y_reintento_etl(self):
        fila = self.publicar()
        self.assertEqual(fila["fecha"], "2026-12-02")
        self.assertEqual(fila["tema"], "Tema no identificado")
        self.assertEqual(self.publicar(), fila)
        self.assertEqual(len(self.filas()), 2)  # Identidad + una versión, sin duplicados.
        self.assertEqual(resumen(preparar(self.filas(), "empresa_a", "2026-12-02")),
                         (1, 1, ["C01"]))

    def test_nueva_version_y_reentrega_antigua(self):
        self.publicar()
        self.publicar({"estado": "completada", "categoria": "consulta", "tema": "Plan"}, version=2)
        self.publicar()
        vigentes = preparar(self.filas(), "empresa_a", "2026-12-02")
        self.assertEqual(vigentes[0]["version"], 2)
        self.assertEqual(resumen(vigentes), (1, 0, []))

    def test_conflicto_misma_version_no_modifica(self):
        self.publicar()
        antes = self.filas()
        with self.assertRaises(ConflictoResultado):
            self.publicar({"estado": "COMPLETED", "categoria": "consulta"})
        self.assertEqual(self.filas(), antes)

    def test_fecha_y_empresa_inmutables(self):
        self.publicar()
        for cambio in ({"fecha_llamada": "2026-12-03"}, {"empresa_autorizada": "empresa_b"}):
            with self.subTest(cambio=cambio), self.assertRaises(ConflictoResultado):
                self.publicar(version=2, **cambio)
        self.assertEqual(len(self.filas()), 2)

    def test_primera_version_debe_ser_uno(self):
        with self.assertRaises(ConflictoResultado):
            self.publicar(version=2)
        self.assertEqual(self.filas(), [])

    def test_fallo_reproceso_conserva_resultado_sin_parquet(self):
        self.publicar()
        for estado in ("FAILED", "PENDING", "IN_PROGRESS", "fallida"):
            self.assertIsNone(self.publicar({"estado": estado}, version=2))
        self.assertEqual(resumen(preparar(self.filas(), "empresa_a", "2026-12-02")),
                         (1, 1, ["C01"]))

    def test_fallo_inicial_no_publica(self):
        self.assertIsNone(self.publicar({"estado": "FAILED"}))
        self.assertEqual(self.filas(), [])

    def test_rechaza_datos_invalidos_antes_de_escribir(self):
        for cambio in ({"version": True}, {"version": 0}, {"version": 1.5},
                       {"version": 2**63}, {"call_id": " "},
                       {"fecha_llamada": "2026-12-01T12:00:00"}):
            with self.subTest(cambio=cambio), self.assertRaises(ValueError):
                self.publicar(**cambio)
        for extra in ({"tenant_id": "otra"}, {"company_id": "otra"},
                      {"call_id": "otro"}, {"fecha": "2026-12-03"},
                      {"tipo": "segmento"}, {"categoria": "inventada"},
                      {"categoria": "consulta", "category": "reclamo"},
                      {"estado": "desconocido"}, {"tema": 123}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.publicar({"estado": "COMPLETED", "category": "reclamo", **extra})
        self.assertEqual(self.filas(), [])

    def test_aislamiento_entre_empresas(self):
        self.publicar()
        self.publicar(empresa_autorizada="empresa_b", call_id="C02")
        self.assertEqual(resumen(preparar(self.filas(), "empresa_a", "2026-12-02")),
                         (1, 1, ["C01"]))

    def test_error_servicio_no_se_oculta(self):
        error = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}},
                            "TransactWriteItems")
        with patch.object(self.cliente, "transact_write_items", side_effect=error):
            with self.assertRaises(ClientError):
                self.publicar()


if __name__ == "__main__":
    unittest.main()
