"""Ensayo local de E3 contra un despliegue de Ministack ya preparado."""
import argparse
from pathlib import Path
import subprocess
import sys
from time import monotonic

from local import ROOT, INFRA, destino, entorno, verificar


def ejecutar(nombre, *args):
    inicio = monotonic()
    print(f"\n{nombre}", flush=True)
    subprocess.run([sys.executable, *args], cwd=ROOT, env=entorno(), check=True)
    print(f"{nombre} OK en {monotonic()-inicio:.2f} s", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:4567")
    parser.add_argument("--audio", type=Path, default=INFRA / "build/varios.wav",
                        help="Reclamo sintético de facturación en WAV")
    args = parser.parse_args()
    host, puerto = destino(args.endpoint)
    if host != "127.0.0.1":
        parser.error("El ensayo de IAM requiere 127.0.0.1")
    if not args.audio.is_file():
        parser.error("Prepara el reclamo con python scripts/ensayo_audio.py o usa --audio")
    verificar(args.endpoint)
    local = ("--endpoint", args.endpoint)
    inicio = monotonic()
    ejecutar("C1 y C2", "scripts/acceso.py", *local)
    ejecutar("C3", "scripts/recuperacion.py", *local)
    ejecutar("C4 IAM", "infra/ministack/auditar_iam.py", "--puerto", str(puerto))
    ejecutar("C4 B9", "scripts/demo.py", *local, "--audio", str(args.audio.resolve()),
             "--esperar-reclamo")
    print(f"Ensayo completado en {monotonic()-inicio:.2f} s")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(error.returncode)
