"""Descarga explícita y verificada del modelo para el ejecutor local."""
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from local import ROOT, INFRA

sys.path.insert(0, str(ROOT))
from backend.audio import REVISION

PESOS = INFRA / "build/whisper-base"
FIRMAS = {
    "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
    "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}


def valido(path):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == FIRMAS[path.name]


def preparar():
    PESOS.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=PESOS) as tmp:
        for nombre in FIRMAS:
            if valido(PESOS / nombre):
                continue
            url = f"https://huggingface.co/Systran/faster-whisper-base/resolve/{REVISION}/{nombre}"
            temporal = Path(tmp) / nombre
            with urlopen(url, timeout=120) as fuente, temporal.open("wb") as f:
                while bloque := fuente.read(1024 * 1024):
                    f.write(bloque)
            if not valido(temporal):
                raise ValueError(f"SHA-256 incorrecto para {nombre}")
            temporal.replace(PESOS / nombre)
    print("Whisper Base verificado", REVISION)


if __name__ == "__main__":
    preparar()
