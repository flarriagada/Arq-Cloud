from io import BytesIO
import unittest
import zipfile

from scripts.validar_audio import errores, referencia


class ValidacionTest(unittest.TestCase):
    def test_docx_solo_toma_intervenciones_en_espanol(self):
        docx = BytesIO()
        with zipfile.ZipFile(docx, "w") as archivo:
            archivo.writestr("word/document.xml", """
                <document xmlns="urn:word">
                  <p><t>00:00:00</t></p><p><t>Hello</t></p>
                  <p><t>ES Transcription</t></p>
                  <p><t>00:00:00</t></p><p><t>Ho</t><t>la</t></p>
                  <p><t>00:00:02</t></p><p><t>Buenos días</t></p>
                  <p><t>Fin</t></p>
                </document>""")
        self.assertEqual(referencia(docx), "Hola Buenos días")

    def test_normalizacion_y_sustitucion(self):
        self.assertEqual(errores("¡SÍ, mañana!", "si manana"),
                         dict(referencia=2, generadas=2, sustituciones=1,
                              inserciones=0, omisiones=0, wer_pct=50))

    def test_repeticiones_pueden_superar_cien_por_ciento(self):
        resultado = errores("hola", "hola hola hola")
        self.assertEqual(resultado["wer_pct"], 200)
        self.assertEqual(resultado["inserciones"], 2)

    def test_silencio_y_referencia_invalida(self):
        self.assertEqual(errores("buen día", "")["omisiones"], 2)
        with self.assertRaises(ValueError):
            errores("", "hola")
