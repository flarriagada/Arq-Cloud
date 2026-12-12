"""Prepara una llamada ficticia en macOS y mide la transcripción en CPU."""
import argparse
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra/ministack"

sys.path.insert(0, str(ROOT))
from backend.audio import HZ, con_contexto, recomponer, segmentar, transcribir
from backend.reglas import clasificar, revision

FRASE = ("Hola, buenas tardes. Quiero hacer un reclamo por mi factura. "
         "Me cobraron dos veces y necesito que lo corrijan.")


def crear():
    if sys.platform != "darwin":
        raise SystemExit("Usa --audio con un WAV local. La voz sintética requiere say de macOS.")
    carpeta = INFRA / "build"
    carpeta.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        origen = Path(tmp) / "voz.aiff"
        subprocess.run(["say", "-v", "Paulina", "-o", str(origen), FRASE], check=True)
        corto = carpeta / "reclamo.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(origen), "-ar", str(HZ),
                        "-ac", "1", str(corto)], check=True)
    with wave.open(str(corto)) as wav:
        pcm = wav.readframes(wav.getnframes())
    if not pcm:
        raise SystemExit("La voz de prueba no generó audio.")
    largo = carpeta / "varios.wav"
    with wave.open(str(largo), "wb") as wav:
        wav.setparams((1, 2, HZ, 0, "NONE", "not compressed"))
        wav.writeframes((pcm + bytes(2 * HZ)) * 5)
    return [corto, largo]


def reconocer(partes):
    parciales = []
    offset = 0
    for p, i, d in con_contexto(partes):
        marcas = []
        texto = transcribir(p, antes=i, despues=d, palabras=marcas)
        with wave.open(BytesIO(p)) as wav:
            fin = offset + wav.getnframes() - i - d
        parciales.append(dict(inicio=offset, fin=fin, palabras=marcas, texto=texto))
        offset = fin
    return recomponer(parciales)


def medir(archivo):
    datos = archivo.read_bytes()
    inicio = time.monotonic()
    partes = segmentar(datos)
    texto = reconocer(partes)
    segundos = time.monotonic() - inicio
    duraciones = []
    for p in partes:
        with wave.open(BytesIO(p)) as wav:
            duraciones.append(round(wav.getnframes() / HZ, 3))
    print(archivo.name, "segmentos (s)", duraciones, "proceso (s)", round(segundos, 3),
          clasificar(texto, "empresa_a", revision("empresa_a"))["categoria"])
    if sys.platform == "darwin":
        import resource
        print("Pico del proceso en MiB", round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--audio", type=Path, nargs="+")
    archivos = p.parse_args().audio or crear()
    medir(archivos[0])
    for archivo in archivos:
        medir(archivo)
