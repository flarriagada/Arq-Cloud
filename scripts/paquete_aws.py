"""Construye el ZIP de Lambda solo con código de la aplicación y el SDK fijado."""
from importlib.metadata import distribution
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra/aws"
BUILD = INFRA / "build"
ZIP = BUILD / "handlers.zip"
MODULOS = ("__init__", "audio", "consulta", "flujo", "identidad", "registro", "reglas",
           "resultados", "transcribe")
SDK = {"python-dateutil": "dateutil", "six": "six.py"}


def archivos():
    for modulo in MODULOS:
        nombre = f"backend/{modulo}.py"
        yield nombre, (ROOT / nombre).read_bytes()
    yield "analitica/__init__.py", b""
    yield "analitica/src/__init__.py", b""
    yield "analitica/src/etl.py", (ROOT / "analitica/src/etl.py").read_bytes()
    for linea in (ROOT / "requirements-aws.txt").read_text().splitlines():
        if not linea or linea.startswith("#"):
            continue
        paquete, version = linea.split("==")
        dist = distribution(paquete)
        if dist.version != version:
            raise ValueError(f"Instala {linea} desde requirements-aws.txt antes de empaquetar.")
        for archivo in sorted(dist.files or (), key=str):
            raiz = archivo.parts[0]
            licencia = raiz.endswith(".dist-info") and archivo.name.startswith(("LICENSE", "NOTICE"))
            if (raiz != SDK.get(paquete, paquete) and not licencia) or "__pycache__" in archivo.parts:
                continue
            if archivo.suffix in {".pyc", ".pyo"}:
                continue
            if ".." in archivo.parts or archivo.suffix in {".so", ".dylib", ".pyd"}:
                raise ValueError(f"Dependencia no portable en {paquete}")
            yield archivo.as_posix(), archivo.locate().read_bytes()


def construir(destino=ZIP):
    destino.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destino.parent) as tmp:
        temporal = Path(tmp) / "handlers.zip"
        with zipfile.ZipFile(temporal, "w") as z:
            for nombre, datos in archivos():
                info = zipfile.ZipInfo(nombre)
                info.external_attr = 0o100644 << 16
                z.writestr(info, datos, compress_type=zipfile.ZIP_DEFLATED)
        # Probar el mismo esquema de directorios que usa Lambda, sin el repo
        # ni site-packages en sys.path y sin crear clientes de red.
        with zipfile.ZipFile(temporal) as z:
            z.extractall(tmp)
        subprocess.run([sys.executable, "-I", "-S", "-c", """
import sys
sys.path.insert(0, sys.argv[1])
from backend import consulta, registro, flujo
from botocore.session import Session
for fn in (registro.handler, consulta.handler, flujo.segmentacion, flujo.transcripcion, flujo.cierre):
    assert callable(fn)
for servicio in ('s3', 'sqs', 'transcribe', 'dynamodb'):
    Session().get_service_model(servicio)
""", tmp], check=True, cwd=tmp, env={"AWS_EC2_METADATA_DISABLED": "true",
                                   "AWS_CONFIG_FILE": "/dev/null", "AWS_SHARED_CREDENTIALS_FILE": "/dev/null"})
        temporal.replace(destino)


if __name__ == "__main__":
    construir()
    print(f"ZIP verificado. {ZIP.stat().st_size:,} bytes.")
