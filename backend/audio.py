"""Audio de la demo local. Nunca descarga pesos desde un handler."""
from functools import lru_cache
from io import BytesIO
import os
import re
from pathlib import Path
import shutil
import subprocess
import wave

REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
MODELO = f"Systran/faster-whisper-base@{REVISION}:es:int8"
HZ = 16000
SEGUNDOS = 30
MARGEN = 2 * HZ
MAX_SEGUNDOS = 300


class AudioInvalido(ValueError):
    def __init__(self, codigo):
        self.codigo = codigo
        super().__init__(codigo)


def validar_wav(datos):
    """Restringe la entrada a WAV PCM16 y conserva todas las muestras."""
    if not 0 < len(datos) <= 20 * 1024 * 1024:
        raise AudioInvalido("TAMANO_INVALIDO")
    try:
        with wave.open(BytesIO(datos)) as fuente:
            if (fuente.getnchannels(), fuente.getsampwidth(), fuente.getframerate()) != (1, 2, HZ):
                raise AudioInvalido("FORMATO_INVALIDO")
            frames = fuente.getnframes()
            if not 0 < frames <= MAX_SEGUNDOS * HZ:
                raise AudioInvalido("DURACION_EXCEDIDA")
            pcm = fuente.readframes(frames)
            if len(pcm) != frames * 2:
                raise AudioInvalido("WAV_TRUNCADO")
    except (EOFError, wave.Error, OverflowError) as exc:
        raise AudioInvalido("WAV_INVALIDO") from exc
    return pcm


def segmentar(datos):
    pcm = validar_wav(datos)
    frames = len(pcm) // 2
    # Solo PCM ya validado entra a FFmpeg. Sin archivos externos ni formatos autodetectados.
    ffmpeg = os.getenv("FFMPEG_PATH") or shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg no disponible")
    analisis = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-f", "s16le",
         "-ar", str(HZ), "-ac", "1", "-i", "pipe:0",
         "-af", "silencedetect=noise=-38dB:d=0.28", "-f", "null", "-"],
        input=pcm, capture_output=True, check=True, timeout=20,
    )
    pausas = [int(float(t) * HZ) + HZ // 8 for t in
              re.findall(rb"silence_start: ([0-9.e+-]+)", analisis.stderr)]
    # Las muestras originales se conservan, sin solapamientos. Cortar en la
    # última pausa cercana al límite evita dividir palabras en la mayoría de llamadas.
    partes = []
    inicio = 0
    while inicio < frames:
        # Espacio para dos segundos a cada lado, con ventanas de hasta 30 s.
        capacidad = HZ * SEGUNDOS - (MARGEN if inicio else 0)
        fin = frames if frames - inicio <= capacidad else inicio + capacidad - MARGEN
        if fin < frames:
            fin = max((t for t in pausas if fin - 5 * HZ <= t <= fin), default=fin)
        buf = BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, HZ, 0, "NONE", "not compressed"))
            wav.writeframes(pcm[2 * inicio:2 * fin])
        inicio = fin
        partes.append(buf.getvalue())
    return partes


@lru_cache(maxsize=1)
def modelo():
    from faster_whisper import WhisperModel
    path = os.getenv("MODEL_PATH") or Path(__file__).resolve().parents[1] / "infra/ministack/build/whisper-base"
    return WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=4,
                        num_workers=1, local_files_only=True)


def con_contexto(nucleos):
    """WAV ampliado, muestras a ignorar al inicio y al final de cada ventana."""
    muestras = []
    for nucleo in nucleos:
        with wave.open(BytesIO(nucleo)) as wav:
            muestras.append(wav.readframes(wav.getnframes()))
    for i, centro in enumerate(muestras):
        izq = muestras[i-1][-2*MARGEN:] if i else b""
        der = muestras[i+1][:2*MARGEN] if i+1 < len(muestras) else b""
        buf = BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, HZ, 0, "NONE", "not compressed"))
            wav.writeframes(izq + centro + der)
        yield buf.getvalue(), len(izq) // 2, len(der) // 2


def transcribir(datos, *, antes=0, despues=0, palabras=None):
    import numpy as np
    with wave.open(BytesIO(datos)) as wav:
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    if not pcm.size or not pcm.any():
        return ""
    # Silero filtra antes de decodificar. faster-whisper restaura las marcas
    # sobre el WAV original, incluido el contexto usado para unir ventanas.
    partes, _ = modelo().transcribe(pcm.astype(np.float32) / 32768.0, language="es",
                                    beam_size=3, temperature=0.0, condition_on_previous_text=False,
                                    word_timestamps=True, repetition_penalty=1.1,
                                    no_repeat_ngram_size=6, vad_filter=True,
                                    vad_parameters=dict(min_silence_duration_ms=650,
                                                        speech_pad_ms=250))
    # Intervalo semiabierto. Una palabra centrada en el corte pertenece al lado derecho.
    limite = len(pcm) - despues
    texto = []
    for parte in partes:
        for palabra in parte.words:
            centro = round((palabra.start + palabra.end) * HZ / 2)
            if palabras is not None:
                palabras.append([centro - antes, palabra.word])
            if antes <= centro < limite:
                texto.append(palabra.word)
    return "".join(texto).strip()


def recomponer(parciales):
    """Alinea una palabra común en cada frontera, tolerando pequeñas derivas del reloj."""
    from backend.reglas import palabras
    # Las marcas están en muestras desde el inicio del núcleo, incluso las de contexto.
    marcas = [[(p["inicio"] + t, w) for t, w in p["palabras"]] for p in parciales]
    incluir = [{i for i, (centro, _) in enumerate(lista) if p["inicio"] <= centro < p["fin"]}
               for p, lista in zip(parciales, marcas)]
    for k in range(1, len(marcas)):
        corte = parciales[k]["inicio"]
        izquierda = [(i, t, palabras(w)) for i, (t, w) in enumerate(marcas[k-1]) if abs(t-corte) < 3 * HZ // 2]
        derecha = [(j, t, palabras(w)) for j, (t, w) in enumerate(marcas[k]) if abs(t-corte) < 3 * HZ // 2]
        # Solo corregir palabras que cruzan el corte según los dos relojes.
        # Una coincidencia anterior al corte no debe borrar palabras posteriores.
        usados_i, usados_j = set(), set()
        pares = sorted((abs(t-u), i, j, t, u)
                       for i, t, a in izquierda for j, u, b in derecha
                       if a and a == b and abs(t-u) <= 350 * HZ // 1000)
        for _, i, j, t, u in pares:
            if i in usados_i or j in usados_j:
                continue
            usados_i.add(i)
            usados_j.add(j)
            if t < corte <= u:
                # Ambos núcleos incluyen la palabra. Conservar la de la izquierda.
                incluir[k].discard(j)
            elif u < corte <= t:
                # Ambos núcleos la excluyen. Recuperar una sola copia.
                incluir[k-1].add(i)
    textos = ["".join(lista[i][1] for i in sorted(indices)).strip() if lista else p["texto"].strip()
              for p, lista, indices in zip(parciales, marcas, incluir)]
    return " ".join(t for t in textos if t)
