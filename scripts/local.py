"""E1–E3: arranque aislado de Ministack y control de Terraform desde la raíz."""
import argparse
import http.client
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra/ministack"
ZIP = INFRA / "build/registro.zip"


def destino(url, contenedor=False):
    hosts = ["localhost", "127.0.0.1"]
    if contenedor:
        hosts += ["ministack", "host.docker.internal"]
    match = re.fullmatch(r"http://([a-z0-9.-]+):([1-9][0-9]{0,4})", url)
    if not match or match[1] not in hosts or int(match[2]) > 65535:
        raise ValueError(f"Destino local inválido: {url!r}")
    return match[1], int(match[2])


def verificar(endpoint):
    conn = http.client.HTTPConnection(*destino(endpoint), timeout=4)
    try:
        conn.request("GET", "/_ministack/health")
        r = conn.getresponse()
        if r.status != 200:
            raise ValueError(f"Ministack devolvió HTTP {r.status}")
        health = json.loads(r.read())
        faltan = {"s3", "sqs", "dynamodb", "lambda", "iam", "apigateway", "logs", "sts", "cognito-idp"} - set(health["services"])
        if faltan:
            raise ValueError(f"Faltan servicios: {sorted(faltan)}")
        if health.get("auth") != "enabled":
            raise ValueError("La validación de firmas está desactivada. Inicia con scripts/local.py iniciar.")
        print("Ministack", health["version"], endpoint, "AUTH habilitado", flush=True)
    finally:
        conn.close()


def entorno():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("AWS_", "TF_VAR_", "TF_CLI_ARGS", "MINISTACK_", "LAMBDA_"))
           and k.upper() not in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "TF_DATA_DIR", "TF_LOG",
                                 "PERSIST_STATE", "STATE_DIR", "S3_PERSIST", "S3_DATA_DIR",
                                 "LOCALSTACK_PERSISTENCE", "SERVICES", "AUTH", "EDGE_PORT"}}
    env.update(AWS_ACCESS_KEY_ID="test", AWS_SECRET_ACCESS_KEY="test",
               AWS_DEFAULT_REGION="us-east-1", AWS_EC2_METADATA_DISABLED="true",
               AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_CONFIG_FILE=os.devnull,
               CHECKPOINT_DISABLE="1")
    return env


def empaquetar():
    ZIP.parent.mkdir(exist_ok=True)
    # Fechas y permisos estables para evitar cambios espurios en el segundo plan.
    with zipfile.ZipFile(ZIP, "w") as z:
        for name in ("backend/__init__.py", "backend/registro.py", "backend/audio.py",
                     "backend/identidad.py", "backend/transcribe.py",
                     "backend/flujo.py", "backend/consulta.py", "backend/reglas.py",
                     "backend/resultados.py", "analitica/src/etl.py"):
            z.writestr(zipfile.ZipInfo(name), (ROOT / name).read_bytes())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("accion", choices=("iniciar", "verificar", "init", "validate", "plan", "apply", "output"))
    p.add_argument("--endpoint", default="http://127.0.0.1:4567")
    p.add_argument("--desde-lambda", help="Por defecto el mismo endpoint del host")
    args = p.parse_args()
    host, port = destino(args.endpoint)
    interno = args.desde_lambda or args.endpoint
    destino(interno, contenedor=True)
    env = entorno()
    if args.accion == "iniciar":
        # Este ejecutor no necesita ni debe inspeccionar el daemon de otros laboratorios.
        env.update(DOCKER_HOST="unix://" + str(ROOT / ".venv/no-docker.sock"),
                   AUTH="true", BIND_HOST="127.0.0.1", MINISTACK_HOST=host, GATEWAY_PORT=str(port),
                   IOT_MTLS_ENABLED="0", LAMBDA_EXECUTOR="local", AWS_ENDPOINT_URL=args.endpoint)
        return subprocess.call([sys.executable, str(ROOT / "scripts/ministack_local.py")], env=env, cwd=ROOT)
    ffmpeg = shutil.which("ffmpeg")
    if args.accion in ("plan", "apply", "verificar"):
        from modelo import FIRMAS, PESOS, valido
        if not ffmpeg:
            raise ValueError("Instala FFmpeg en el PATH del equipo.")
        if not all(valido(PESOS / name) for name in FIRMAS):
            raise ValueError("Ejecuta python scripts/modelo.py antes de desplegar.")
        env["TF_VAR_ffmpeg_path"] = ffmpeg
    if args.accion == "verificar":
        print("Python", sys.version.split()[0], "boto3", importlib.metadata.version("boto3"))
        for cmd in (["ffmpeg", "-version"], ["terraform", "version"]):
            try:
                subprocess.run(cmd, env=env, check=True)
            except FileNotFoundError:
                print(cmd[0], "no encontrado")
        verificar(args.endpoint)
        return 0
    if args.accion in ("plan", "apply"):
        verificar(args.endpoint)
    if args.accion in ("init", "validate", "plan", "apply"):
        empaquetar()
    env.update(TF_VAR_endpoint=args.endpoint, TF_VAR_endpoint_desde_lambda=interno)
    return subprocess.call(["terraform", args.accion], cwd=INFRA, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
        sys.exit(f"Error local: {exc}")
