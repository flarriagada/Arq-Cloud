"""Compara una llamada local con la sección ES Transcription de su DOCX."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import wave
import xml.etree.ElementTree as ET
import zipfile

from backend import audio, reglas
from scripts.ensayo_audio import reconocer

REVISIONES = {
    "small": "536b0662742c02347bc0e980a01041f333bce120",
    "medium": "08e178d48790749d25932bbc082711ddcfdfbc4f",
}


def referencia(docx):
    with zipfile.ZipFile(docx) as archivo:
        raiz = ET.fromstring(archivo.read("word/document.xml"))
    lineas = ["".join(t.text or "" for t in p.findall(".//{*}t")).strip()
              for p in raiz.findall(".//{*}p")]
    inicio = lineas.index("ES Transcription") + 1
    texto = " ".join(lineas[i+1] for i in range(inicio, len(lineas)-1)
                     if re.fullmatch(r"\d\d:\d\d:\d\d", lineas[i]))
    if not texto.strip():
        raise ValueError("Faltan intervenciones con marca de tiempo en español")
    return texto


def tokens(texto):
    return re.findall("[a-zñ0-9]+", texto.lower().translate(str.maketrans("áéíóúü", "aeiouu")))


def errores(real, obtenido):
    """Levenshtein con dos filas. En empate prioriza sustitución, inserción y borrado."""
    a, b = tokens(real), tokens(obtenido)
    if not a:
        raise ValueError("Referencia vacía")
    # Cada celda guarda el costo, las sustituciones y las inserciones.
    fila = [(j, 0, j) for j in range(len(b)+1)]
    for i, x in enumerate(a, 1):
        previa, fila = fila, [(i, 0, 0)]
        for j, y in enumerate(b, 1):
            costo, s, ins = previa[j-1]
            if x != y:
                costo += 1
                s += 1
                if fila[-1][0] + 1 < costo:
                    costo, s, ins = fila[-1]
                    costo += 1
                    ins += 1
                if previa[j][0] + 1 < costo:
                    costo, s, ins = previa[j]
                    costo += 1
            fila.append((costo, s, ins))
    costo, s, ins = fila[-1]
    return dict(referencia=len(a), generadas=len(b), sustituciones=s, inserciones=ins,
                omisiones=costo-s-ins, wer_pct=round(100*costo/len(a), 2))


def fragmentar(ruta):
    # Solo archivos locales de confianza. No se persisten WAV ni transcripciones.
    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                          "-i", str(ruta.resolve()), "-ac", "1", "-ar", str(audio.HZ),
                          "-f", "s16le", "pipe:1"], check=True, capture_output=True).stdout
    if not pcm:
        raise ValueError("Audio vacío")
    bloque = 240 * audio.HZ * 2
    partes = []
    for offset in range(0, len(pcm), bloque):
        buf = BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, audio.HZ, 0, "NONE", "not compressed"))
            wav.writeframes(pcm[offset:offset+bloque])
        partes.extend(audio.segmentar(buf.getvalue()))
    return partes


def etiquetas(texto, empresa):
    datos = reglas.clasificar(texto, empresa, reglas.revision(empresa))
    return [datos["categoria"], datos["tema"]]


def pesos(modelo, *, descargar=False):
    from huggingface_hub import snapshot_download
    return snapshot_download(
        "Systran/faster-whisper-" + modelo, revision=REVISIONES[modelo],
        allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.txt"],
        local_files_only=not descargar)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument("docx", type=Path)
    parser.add_argument("--modelo", choices=["base", *REVISIONES], default="base")
    args = parser.parse_args()
    if args.modelo == "base":
        os.environ.pop("MODEL_PATH", None)
    else:
        os.environ["MODEL_PATH"] = pesos(args.modelo)
    real = referencia(args.docx)
    inicio = time.monotonic()
    partes = fragmentar(args.audio)
    texto = reconocer(partes)
    resultado = dict(modelo=args.modelo, segundos=round(time.monotonic()-inicio, 2),
                     segmentos=len(partes))
    if sys.platform in ("darwin", "linux"):
        import resource
        pico = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        resultado["pico_mib"] = round(pico / (2**20 if sys.platform == "darwin" else 1024), 1)
    resultado.update(errores(real, texto))
    for empresa in reglas.REVISIONES_ACTIVAS:
        resultado[empresa] = dict(referencia=etiquetas(real, empresa), modelo=etiquetas(texto, empresa))
    print(json.dumps(resultado, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
