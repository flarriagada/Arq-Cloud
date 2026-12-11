import unittest

from backend.reglas import clasificar, revision


class ReglasTest(unittest.TestCase):
    def clasificar(self, texto, empresa="empresa_a"):
        return clasificar(texto, empresa, revision(empresa))

    def test_b1_correccion_del_cobro_es_parte_del_reclamo(self):
        resultado = self.clasificar("Me COBRARON, dos veces y necesito que lo corrijan.")
        self.assertEqual(resultado, {
            "categoria": "reclamo",
            "tema": "facturación",
            "frecuencias": {"cobraron dos veces": 1},
        })

    def test_b2_consulta_y_solicitud_por_separado(self):
        casos = (
            ("¿Cuál es mi saldo?", "consulta", "saldo", "cual es mi saldo"),
            ("Quiero actualizar mi dirección.", "solicitud", "datos personales",
             "actualizar mi direccion"),
        )
        for texto, categoria, tema, expresion in casos:
            with self.subTest(texto=texto):
                self.assertEqual(self.clasificar(texto), {
                    "categoria": categoria, "tema": tema, "frecuencias": {expresion: 1},
                })

    def test_b3_intenciones_independientes_y_texto_sin_evidencia(self):
        mixta = self.clasificar("Me cobraron dos veces. Además quiero cambiar mi dirección.")
        self.assertEqual(mixta["categoria"], "mixta")
        self.assertEqual(mixta["tema"], "facturación")
        self.assertEqual(mixta["frecuencias"], {"cobraron dos veces": 1, "cambiar mi direccion": 1})
        for texto in ("Buenos días. Hasta luego.", "El cobroduplicado consultaría saldosito", ""):
            with self.subTest(texto=texto):
                self.assertEqual(self.clasificar(texto), {
                    "categoria": "indeterminada", "tema": "Tema no identificado", "frecuencias": {},
                })

    def test_cuenta_expresiones_completas_y_prioriza_temas_especificos(self):
        resultado = self.clasificar(
            "Dirección, dirección, dirección. Cobro-DUPLICADO, cobro duplicado. Anticobro."
        )
        self.assertEqual(resultado, {
            "categoria": "reclamo", "tema": "facturación",
            "frecuencias": {"cobro duplicado": 2, "direccion": 3},
        })

    def test_vocabulario_y_prioridad_dependen_de_la_empresa(self):
        texto = "Me debitaron dos veces. Quiero cambiar mi domicilio."
        self.assertEqual(self.clasificar(texto, "empresa_a")["categoria"], "indeterminada")
        self.assertEqual(self.clasificar(texto, "empresa_b"), {
            "categoria": "mixta", "tema": "datos personales",
            "frecuencias": {"me debitaron dos veces": 1, "cambiar mi domicilio": 1},
        })
        self.assertEqual(self.clasificar("Necesito una boleta.", "empresa_a")["tema"], "facturación")
        self.assertEqual(self.clasificar("Necesito una boleta.", "empresa_b")["tema"],
                         "Tema no identificado")

    def test_no_sustituye_una_revision_que_falta(self):
        with self.assertRaises(ValueError):
            revision("otra")
        with self.assertRaises(ValueError):
            clasificar("Me cobraron dos veces", "empresa_a", "v2")


if __name__ == "__main__":
    unittest.main()
