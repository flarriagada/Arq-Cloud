"""El operador de reenvío debe preservar la DLQ frente a fallos o referencias ajenas."""
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4

from backend import flujo
from scripts.recuperacion import laboratorio, reenviar


class ReenvioTest(unittest.TestCase):
    def setUp(self):
        self.servicios = Mock()
        self.llamada = flujo.Llamada("empresa_a", str(uuid4()), 1)
        self.manifiesto = [dict(start_ms=0, end_ms=4000, key=self.llamada.objeto("segments", "0.wav"))]
        self.cuerpo = flujo.mensaje_segmento(self.llamada, self.manifiesto, 0, flujo.LISTO)
        self.servicios.control.return_value = dict(version=1, estado=flujo.TRANSCRIBING)
        self.servicios.leer.side_effect = [dict(manifiesto=self.manifiesto), dict(tipo="segmento")]

    def enviar(self, **cambios):
        mensaje = dict(Body=json.dumps(dict(self.cuerpo, **cambios)), ReceiptHandle="recibo")
        reenviar(self.servicios, "dlq", mensaje, self.llamada)

    def test_no_borra_si_envio_falla(self):
        self.servicios.enviar.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.enviar()
        self.servicios.sqs.delete_message.assert_not_called()

    def test_rechaza_referencia_ajena_y_clave_manipulada(self):
        for cambio in (dict(company_id="empresa_b"), dict(version=2), dict(key="otra")):
            with self.subTest(cambio=cambio), self.assertRaises((RuntimeError, flujo.ErrorFlujo)):
                self.enviar(**cambio)
        self.servicios.enviar.assert_not_called()
        self.servicios.sqs.delete_message.assert_not_called()

    def test_omite_parcial_ya_confirmado(self):
        self.servicios.leer.side_effect = [dict(manifiesto=self.manifiesto), dict(parcial_sha256="hecho")]
        with self.assertRaises(RuntimeError):
            self.enviar()
        self.servicios.enviar.assert_not_called()
        self.servicios.sqs.delete_message.assert_not_called()

    def test_no_hay_ejecucion_remota(self):
        with self.assertRaises(ValueError), laboratorio("https://sqs.us-east-1.amazonaws.com"):
            self.fail("No se puede abrir el laboratorio contra recursos remotos")
