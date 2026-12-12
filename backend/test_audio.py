from io import BytesIO
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import wave

from backend.audio import AudioInvalido, HZ, con_contexto, recomponer, segmentar, transcribir


def wav(pcm, hz=HZ):
    buf = BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, hz, 0, "NONE", "not compressed"))
        f.writeframes(pcm)
    return buf.getvalue()


def muestras(datos):
    with wave.open(BytesIO(datos)) as f:
        return f.readframes(f.getnframes())


class AudioTest(unittest.TestCase):
    def test_limites(self):
        for frames, n in [(30*HZ, 1), (30*HZ+1, 2), (300*HZ, 12)]:
            pcm = b"\x00\x40" * frames
            partes = segmentar(wav(pcm))
            self.assertEqual(len(partes), n)
            self.assertEqual(b"".join(map(muestras, partes)), pcm)

    def test_corte_en_pausa(self):
        tono = b"\x00\x40" * HZ
        pcm = tono * 27 + bytes(HZ * 2) + tono * 5
        partes = segmentar(wav(pcm))
        self.assertEqual(len(partes), 2)
        self.assertTrue(27 < len(muestras(partes[0])) / (2 * HZ) < 28)
        self.assertEqual(b"".join(map(muestras, partes)), pcm)

    def test_solapamiento_con_extremos_y_ventanas_acotadas(self):
        pcm = b"".join(i.to_bytes(2, "little") * HZ for i in range(1000, 1068))
        partes = list(con_contexto(segmentar(wav(pcm))))
        self.assertEqual([(a, d) for _, a, d in partes],
                         [(0, 2*HZ), (2*HZ, 2*HZ), (2*HZ, 0)])
        datos = [muestras(p) for p, _, _ in partes]
        self.assertTrue(all(len(d) <= 30 * HZ * 2 for d in datos))
        for previo, actual in zip(datos, datos[1:]):
            self.assertEqual(previo[-8*HZ:], actual[:8*HZ])
        self.assertEqual(b"".join(muestras(p)[2*a:len(muestras(p))-2*d]
                                  for p, a, d in partes), pcm)

    @patch("backend.audio.modelo")
    def test_palabra_en_corte_pertenece_una_sola_vez(self, modelo):
        # La misma palabra se oye dos veces en el contexto pero su centro
        # coincide exactamente con el límite en ambos relojes.
        def segmento(t):
            palabra = SimpleNamespace(start=t-0.2, end=t+0.2, word=" cobraron")
            return [SimpleNamespace(words=[palabra])], None
        modelo.return_value.transcribe.side_effect = [segmento(28), segmento(2)]
        ventanas = con_contexto(segmentar(wav(bytes([0, 64])*HZ*40)))
        textos = [transcribir(p, antes=a, despues=d) for p,a,d in ventanas]
        self.assertEqual(textos, ["", "cobraron"])

    def test_deriva_de_ambos_relojes_y_repeticion_real(self):
        corte = 28 * HZ
        for delta in (320, -320):
            izq = [[corte-8000, " Sí"], [corte+delta, " sí,"], [corte+6000, " gracias"]]
            der = [[-8000, " Sí"], [-delta, " sí,"], [6000, " gracias"]]
            texto = recomponer([dict(inicio=0, fin=corte, palabras=izq),
                                dict(inicio=corte, fin=corte+HZ, palabras=der)])
            self.assertEqual(texto, "Sí sí, gracias")
            self.assertEqual(recomponer([dict(inicio=0, fin=corte, palabras=izq[1:2]),
                                         dict(inicio=corte, fin=corte+HZ, palabras=der[1:2])]), "sí,")

    def test_ancla_anterior_no_borra_palabra_y_conserva_repeticiones(self):
        def unir(izq, der):
            return recomponer([dict(inicio=0, fin=HZ, palabras=izq),
                               dict(inicio=HZ, fin=2*HZ, palabras=der)])
        self.assertEqual(unir([[8000, " Su"], [14400, " saldo"]],
                              [[-8000, " Su"], [3200, " vence"]]), "Su saldo vence")
        self.assertEqual(unir([[14400, " sí"], [17600, " sí"]],
                              [[-1600, " sí"], [1600, " sí"]]), "sí sí")

    def test_invalido(self):
        for datos in (b"roto", wav(bytes(100))[:-4], wav(bytes(12), 8000),
                      wav(bytes(2 * (300 * HZ + 1))), wav(b"")):
            with self.assertRaises(AudioInvalido):
                segmentar(datos)

    def test_silencio_sin_alucinaciones(self):
        self.assertEqual(transcribir(wav(bytes(HZ * 2))), "")

    @patch("backend.audio.modelo")
    def test_ventana_sin_voz_no_genera_marcas(self, modelo):
        modelo.return_value.transcribe.return_value = (iter(()), None)
        marcas = []
        self.assertEqual(transcribir(wav(b"\x01\x00" * HZ), palabras=marcas), "")
        self.assertEqual(marcas, [])
        opciones = modelo.return_value.transcribe.call_args.kwargs
        self.assertTrue(opciones["vad_filter"])
        self.assertTrue(opciones["word_timestamps"])
        self.assertGreater(opciones["repetition_penalty"], 1)
        self.assertGreater(opciones["no_repeat_ngram_size"], 0)
