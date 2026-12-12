"""Operador de la demo AWS. Solo cargas autorizadas, con dos supervisores efímeros."""
import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
import sys
import time
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from uuid import UUID, uuid4

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.audio import validar_wav
from scripts import aws_e4
from scripts.aws_e4 import exigir
from analitica.operacion import consultar


class SinRedireccion(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http(url, metodo, datos, cabeceras, esperado):
    req = Request(url, data=datos, headers=cabeceras, method=metodo)
    try:
        with build_opener(SinRedireccion).open(req, timeout=30) as resp:
            exigir(resp.status == esperado, f"{metodo} HTTP {resp.status}")
            return json.load(resp) if metodo != "PUT" else None
    except HTTPError as exc:
        if exc.code != esperado:
            raise ValueError(f"{metodo} HTTP {exc.code}, se esperaba {esperado}") from None


def entorno(perfil):
    salidas = aws_e4.terraform(aws_e4.entorno(perfil), "output", "-json", leer=True)
    o = {k: v["value"] for k, v in salidas.items()}
    aws_e4.validar(o["cuenta"], o["prefijo"])
    exigir(o["region"] == aws_e4.REGION, "Región no autorizada")
    sesion = aws_e4.identificar(o["cuenta"], perfil)
    prefijo = o["prefijo"]
    exigir(o["token_url"] == f"https://{prefijo}-login.auth.us-east-2.amazoncognito.com/oauth2/token"
           and re.fullmatch(r"https://[a-z0-9]+\.execute-api\.us-east-2\.amazonaws\.com/demo/llamadas", o["api_url"])
           and o["audio_bucket"] == prefijo + "-audio", "Destino de la demo inesperado")
    return o, lambda servicio: sesion.create_client(servicio, region_name=o["region"], config=aws_e4.SDK)


@contextmanager
def supervisor(cognito, o, empresa):
    cuenta = dict(UserPoolId=o["pool_id"], Username="ensayo-" + uuid4().hex)
    clave = secrets.token_urlsafe(24) + "aA1!"
    cognito.admin_create_user(**cuenta, MessageAction="SUPPRESS")
    try:
        cognito.admin_set_user_password(**cuenta, Password=clave, Permanent=True)
        cognito.admin_add_user_to_group(**cuenta, GroupName="supervisor_" + empresa)
        auth = cognito.initiate_auth(ClientId=o["lectura_client_id"], AuthFlow="USER_PASSWORD_AUTH",
                                    AuthParameters=dict(USERNAME=cuenta["Username"], PASSWORD=clave))
        yield auth["AuthenticationResult"]["AccessToken"]
    finally:
        cognito.admin_delete_user(**cuenta)


def cargar(cognito, o, datos, fecha):
    cliente = o["carga_client_ids"]["empresa_a"]
    secreto = cognito.describe_user_pool_client(UserPoolId=o["pool_id"], ClientId=cliente)["UserPoolClient"]["ClientSecret"]
    basico = base64.b64encode(f"{cliente}:{secreto}".encode()).decode()
    token = http(o["token_url"], "POST", urlencode(dict(grant_type="client_credentials", scope="llamadas/carga")).encode(),
                 {"Authorization": "Basic " + basico, "Content-Type": "application/x-www-form-urlencoded"}, 200)
    cuerpo = json.dumps(dict(content_type="audio/wav", bytes=len(datos), fecha_llamada=fecha)).encode()
    headers = {"Authorization": token["access_token"], "Idempotency-Key": uuid4().hex, "Content-Type": "application/json"}
    reserva = http(o["api_url"], "POST", cuerpo, headers, 202)
    uid = str(UUID(reserva["call_id"]))
    print("Registro 202 · call_id", uid, flush=True)
    url = urlsplit(reserva["upload_url"])
    exigir(url.scheme == "https" and url.netloc == o["audio_bucket"] + ".s3.us-east-2.amazonaws.com"
           and url.path == f"/raw/empresa_a/{uid}/original.wav" and not url.fragment, "Firma fuera del bucket")
    cabeceras = {"Content-Length": str(len(datos)), "Content-Type": "audio/wav", "If-None-Match": "*"}
    exigir(reserva["headers"] == cabeceras, "Cabeceras de carga inesperadas")
    http(reserva["upload_url"], "PUT", datos, cabeceras, 200)
    print("S3 200 · carga recibida", flush=True)
    return uid


def esperar(o, cli, uid, propio, ajeno, timeout):
    url = o["api_url"] + "/" + uid
    ddb, glue = cli("dynamodb"), cli("glue")
    clave = dict(company_id={"S": "empresa_a"}, registro_id={"S": "CONTROL#" + uid})
    inicio = time.monotonic()
    anterior = None
    while time.monotonic() - inicio < timeout:
        resultado = http(url, "GET", None, {"Authorization": propio}, 200)
        exigir(resultado["call_id"] == uid, "Respuesta de otra llamada")
        if anterior is None:
            http(url, "GET", None, {"Authorization": ajeno}, 404)
            http(url, "GET", None, {}, 401)
            print("Consulta de supervisores · empresa_a 200 · empresa_b 404 · sin token 401", flush=True)
        estado = resultado["estado"]
        exigir(estado != "FAILED", "Falló la llamada, revisar los logs por ID")
        fase = run = None
        if estado == "COMPLETED":
            item = ddb.get_item(TableName=o["source_table"], Key=clave, ConsistentRead=True)["Item"]
            run = item.get("etl_job_run_id", {}).get("S")
            if run:
                job = glue.get_job_run(JobName=o["glue_job_name"], RunId=run)["JobRun"]
                fase = job["JobRunState"]
                exigir(fase not in {"FAILED", "TIMEOUT", "ERROR", "STOPPED", "EXPIRED"}, f"Glue {fase}, revisar {run}")
        if anterior != (estado, fase):
            print(f"{time.monotonic()-inicio:.0f}s · {estado}", resultado.get("categoria", ""),
                  "Glue " + fase + " " + run if fase else "", flush=True)
            anterior = estado, fase
        if fase == "SUCCEEDED":
            return resultado
        time.sleep(4)
    raise ValueError("Espera agotada, revisar la llamada por ID antes de repetir")


def ejecutar(args):
    ruta = args.audio.resolve()
    exigir(not any("call center data samples" in p.lower() for p in ruta.parts), "No usar la carpeta privada")
    with ruta.open("rb") as f:
        datos = f.read(20 * 1024 * 1024 + 1)
    validar_wav(datos)
    o, cli = entorno(args.perfil)
    ath, cognito = cli("athena"), cli("cognito-idp")
    fecha = datetime.now(timezone.utc).date().isoformat()
    def contar(uid=None):
        filtro = SimpleNamespace(modo="aws", tabla=o["athena_table"], base=o["athena_database"],
                                 workgroup=o["athena_workgroup"], empresa="empresa_a", fecha=fecha,
                                 call_id=uid, timeout=90)
        conteo = consultar.ejecutar_athena(filtro, ath)
        print(fecha, "· llamadas", conteo[0], "· reclamos", conteo[1], flush=True)
        return conteo

    antes = contar()
    with supervisor(cognito, o, "empresa_a") as a, supervisor(cognito, o, "empresa_b") as b:
        uid = cargar(cognito, o, datos, fecha)
        resultado = esperar(o, cli, uid, a, b, args.timeout)
    despues = contar(uid)
    reclamo = int(resultado["categoria"] == "reclamo")
    exigir(despues == (antes[0]+1, antes[1]+reclamo, 1, reclamo), "Conteo inesperado, revisar cargas simultáneas")
    exigir(not args.esperar_reclamo or reclamo, "El audio no se clasificó como reclamo")
    print("Athena · una fila para", uid, "· categoría", resultado["categoria"], "· tema", resultado["tema"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perfil", default="arq-terraform")
    parser.add_argument("--audio", required=True, type=Path, help="WAV autorizado que se enviará a AWS")
    parser.add_argument("--esperar-reclamo", action="store_true")
    parser.add_argument("--timeout", type=int, default=300)
    try:
        ejecutar(parser.parse_args())
    except ClientError as exc:
        sys.exit(f"{exc.operation_name} · {exc.response['Error']['Code']}")
    except ValueError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Demo interrumpida · {type(exc).__name__}")
