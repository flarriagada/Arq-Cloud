"""Registra una llamada y sube un WAV al Ministack local."""

import argparse
import base64
import secrets
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import parse_qs, unquote, unquote_plus, urlencode, urlsplit
from uuid import UUID, uuid4
import wave

from local import entorno


ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 20 * 1024 * 1024
WAV = "audio/wav"
PENDIENTE = "AWAITING_UPLOAD"
HOSTS = {"localhost", "127.0.0.1", "::1"}
SALIDAS = ("api_url", "audio_bucket", "ingest_queue_url", "source_table")


EMPRESAS = ("empresa_a", "empresa_b")


class ErrorIngesta(Exception):
    pass


def comprobar(condicion, mensaje):
    if not condicion:
        raise ErrorIngesta(mensaje)


def destino(url, origen=None):
    """Valida URL antes de usarla y evita exponer su query en errores."""
    mensaje = "El destino debe pertenecer al endpoint loopback de Ministack."
    comprobar(isinstance(url, str) and not re.search(r"[\x00-\x20\x7f\\#]", url), mensaje)
    try:
        partes = urlsplit(url)
        host, puerto = partes.hostname, partes.port
    except ValueError:
        raise ErrorIngesta(mensaje) from None
    comprobar(
        partes.scheme in {"http", "https"} and host in HOSTS and puerto != 0
        and partes.username is None and partes.password is None,
        mensaje,
    )
    if origen is not None:
        comprobar(origen_url(partes) == origen, mensaje)
    return partes


def origen_url(partes):
    return partes.scheme, partes.hostname, partes.port or (443 if partes.scheme == "https" else 80)


def salidas_terraform(extra=()):
    try:
        comando = subprocess.run(
            ["terraform", "-chdir=infra/ministack", "output", "-json"],
            cwd=ROOT, env=entorno(), check=True, capture_output=True, text=True, timeout=15,
        )
        datos = json.loads(comando.stdout)
        salidas = {nombre: datos[nombre]["value"] for nombre in (*SALIDAS, *extra, "pool_id", "carga_client_ids", "lectura_client_id")}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise ErrorIngesta("No se pudieron leer las salidas de Terraform de infra/ministack.") from None
    cargas = salidas["carga_client_ids"]
    comprobar(isinstance(cargas, dict) and set(cargas) == set(EMPRESAS)
              and all(isinstance(v, str) and v for v in cargas.values())
              and all(isinstance(v, str) and v for k, v in salidas.items() if k != "carga_client_ids"),
              "Las salidas de Terraform están incompletas.")
    return salidas


def peticion(origen, url, metodo, cuerpo=None, cabeceras=None, max_json=0):
    partes = destino(url, origen)
    conexion = http.client.HTTPSConnection if partes.scheme == "https" else http.client.HTTPConnection
    ruta = partes.path or "/"
    if partes.query:
        ruta += "?" + partes.query
    try:
        with closing(conexion(partes.hostname, partes.port, timeout=15)) as conn:
            conn.request(metodo, ruta, body=cuerpo, headers=cabeceras or {})
            with closing(conn.getresponse()) as respuesta:
                estado = respuesta.status
                comprobar(not 300 <= estado < 400, f"{metodo} devolvió una redirección HTTP {estado}.")
                if not max_json:
                    return estado
                bruto = respuesta.read(max_json + 1)
                comprobar(len(bruto) <= max_json, f"{metodo} devolvió una respuesta demasiado grande.")
                datos = json.loads(bruto)
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise ErrorIngesta(f"{metodo} falló al comunicarse con Ministack o leer la respuesta.") from None
    comprobar(isinstance(datos, dict), f"{metodo} no devolvió un objeto JSON.")
    return estado, datos


def registrar(origen, api_url, idempotencia, metadatos, token):
    return peticion(
        origen, api_url, "POST", json.dumps(metadatos).encode("utf-8"),
        {"Content-Type": "application/json", "Idempotency-Key": idempotencia, **autorizacion(token)},
        max_json=64 * 1024,
    )


def reserva(estado, respuesta, origen, bucket, cantidad):
    comprobar(estado == 202 and respuesta.get("estado") == PENDIENTE,
              f"La API no devolvió un registro pendiente (HTTP {estado}).")
    call_id = respuesta.get("call_id")
    try:
        comprobar(str(UUID(call_id)) == call_id, "La API no devolvió un UUID canónico.")
    except (ValueError, TypeError, AttributeError):
        raise ErrorIngesta("La API no devolvió un UUID canónico.") from None
    url = destino(respuesta.get("upload_url"), origen)
    cabeceras = respuesta.get("headers")
    comprobar(cabeceras == {"Content-Type": WAV, "Content-Length": str(cantidad), "If-None-Match": "*"},
              "La API no devolvió las cabeceras del PUT esperado.")
    firmadas = parse_qs(url.query).get("X-Amz-SignedHeaders", [""])[0].split(";")
    comprobar(all(nombre.lower() in firmadas for nombre in cabeceras),
              "La URL no firma todas las cabeceras de carga requeridas.")
    clave = re.fullmatch(r"/([^/]+)/raw/([A-Za-z0-9_-]{1,128})/([^/]+)/original\.wav", unquote(url.path))
    comprobar(clave and clave[1] == bucket and clave[3] == call_id,
              "La URL no corresponde a la ubicación reservada.")
    empresa = clave[2]
    return call_id, empresa, f"raw/{empresa}/{call_id}/original.wav", respuesta["upload_url"], cabeceras


def cargar_audio(ruta):
    if ruta is not None:
        with ruta.open("rb") as archivo:
            datos = archivo.read(MAX_BYTES + 1)
        comprobar(0 < len(datos) <= MAX_BYTES, "El archivo debe contener entre 1 byte y 20 MiB.")
        return datos
    memoria = io.BytesIO()
    with wave.open(memoria, "wb") as wav:
        wav.setparams((1, 2, 16_000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\0\0" * 4_000)
    return memoria.getvalue()


def clientes_locales(endpoint, origen, servicios=("dynamodb", "s3")):
    import boto3
    from botocore.config import Config
    from botocore.session import Session

    def verificar_destino(request, **_):
        destino(request.url, origen)

    sdk = Session(session_vars={"profile": (None, None, None, None)})
    for clave, valor in (
        ("config_file", os.devnull),
        ("credentials_file", os.devnull), ("data_path", ""),
    ):
        sdk.set_config_variable(clave, valor)
    sesion = boto3.Session(
        aws_access_key_id="test", aws_secret_access_key="test", region_name="us-east-1",
        botocore_session=sdk,
    )
    config = Config(
        proxies={}, signature_version="v4", s3={"addressing_style": "path"},
        connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1},
    )
    clientes = []
    for servicio in servicios:
        cliente = sesion.client(servicio, endpoint_url=endpoint, config=config)
        cliente.meta.events.register("before-send", verificar_destino)
        clientes.append(cliente)
    return clientes


def autorizacion(token):
    return {"Authorization": f"Bearer {token}"} if token else {}


@contextmanager
def cognito(endpoint, origen):
    from botocore.exceptions import BotoCoreError, ClientError

    destino(endpoint, origen)
    try:
        cliente, = clientes_locales(endpoint, origen, ("cognito-idp",))
        with closing(cliente):
            yield cliente
    except (BotoCoreError, ClientError) as exc:
        raise ErrorIngesta(f"Error de Cognito local ({type(exc).__name__}).") from None


def token_carga(endpoint, origen, recursos, empresa):
    """El operador local obtiene el secreto del emulador, nunca de outputs ni CLI."""
    cliente = recursos["carga_client_ids"][empresa]
    with cognito(endpoint, origen) as sdk:
        secreto = sdk.describe_user_pool_client(
            UserPoolId=recursos["pool_id"], ClientId=cliente)["UserPoolClient"]["ClientSecret"]
    basico = base64.b64encode(f"{cliente}:{secreto}".encode()).decode()
    codigo, datos = peticion(
        origen, endpoint + "/oauth2/token", "POST",
        urlencode(dict(grant_type="client_credentials", scope="llamadas/carga")),
        {"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"Basic {basico}"},
        max_json=65536)
    comprobar(codigo == 200 and datos.get("access_token"), f"Error OAuth local HTTP {codigo}.")
    return datos["access_token"]


@contextmanager
def supervisor(endpoint, origen, recursos, empresa):
    """Usuario de ensayo efímero. Solo el operador local tiene permisos administrativos."""
    pool, usuario = recursos["pool_id"], "ensayo-" + uuid4().hex
    clave = secrets.token_urlsafe(24) + "aA1!"
    with cognito(endpoint, origen) as sdk:
        sdk.admin_create_user(UserPoolId=pool, Username=usuario, MessageAction="SUPPRESS")
        try:
            sdk.admin_set_user_password(UserPoolId=pool, Username=usuario, Password=clave, Permanent=True)
            sdk.admin_add_user_to_group(UserPoolId=pool, Username=usuario, GroupName="supervisor_" + empresa)
            sesion = sdk.initiate_auth(ClientId=recursos["lectura_client_id"], AuthFlow="USER_PASSWORD_AUTH",
                                       AuthParameters=dict(USERNAME=usuario, PASSWORD=clave))
            yield sesion["AuthenticationResult"]["AccessToken"]
        finally:
            sdk.admin_delete_user(UserPoolId=pool, Username=usuario)


def comprobar_control(dynamo, tabla, empresa, call_id, clave, bucket, metadatos, idempotencia):
    from boto3.dynamodb.types import TypeDeserializer

    def leer(registro_id):
        item = dynamo.get_item(
            TableName=tabla, ConsistentRead=True,
            Key={"company_id": {"S": empresa}, "registro_id": {"S": registro_id}},
        ).get("Item", {})
        deserializar = TypeDeserializer().deserialize
        return {nombre: deserializar(valor) for nombre, valor in item.items()}

    control = leer(f"CONTROL#{call_id}")
    previsto = {
        "tipo": "control", "call_id": call_id, "fecha": metadatos["fecha_llamada"][:10],
        "estado": PENDIENTE, "version": 1, "audio_key": clave, "audio_bucket": bucket,
        "content_type": WAV, "bytes": metadatos["bytes"],
    }
    comprobar(all(control.get(campo) == valor for campo, valor in previsto.items()),
              "A2: DynamoDB no contiene el control reservado con los metadatos esperados.")
    huella_clave = sha256(idempotencia.encode("ascii")).hexdigest()
    indice = leer(f"IDEMPOTENCIA#{huella_clave}")
    comprobar(indice.get("tipo") == "idempotencia" and indice.get("call_id") == call_id,
              "A2: el índice de idempotencia no apunta al control reservado.")


def comprobar_objeto(s3, bucket, clave, datos, prueba):
    objeto = s3.get_object(Bucket=bucket, Key=clave)
    with closing(objeto["Body"]) as cuerpo:
        comprobar(objeto["ContentType"] == WAV and cuerpo.read(len(datos) + 1) == datos,
                  f"{prueba}: S3 no conserva el WAV esperado.")


def objetos_notificados(mensajes):
    for mensaje in mensajes:
        try:
            evento = json.loads(mensaje["Body"])
            for registro in evento.get("Records", []):
                if registro["eventSource"] == "aws:s3" and registro["eventName"].startswith("ObjectCreated:"):
                    s3 = registro["s3"]
                    yield s3["bucket"]["name"], unquote_plus(s3["object"]["key"])
        except (AttributeError, KeyError, TypeError, ValueError):
            # SQS puede contener un evento de prueba o un mensaje ajeno al aviso de S3.
            continue


def sondear(endpoint, origen, cola, objetivo, segundos, control=None):
    # La inspección de Ministack no muta visibilidad ni contador de recepción.
    url = endpoint + "/_ministack/sqs/messages?" + urlencode({"QueueUrl": cola})
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        estado, datos = peticion(origen, url, "GET", max_json=4 * 1024 * 1024)
        cuentas = datos.get("messages")
        comprobar(estado == 200 and isinstance(cuentas, dict),
                  f"Falló la inspección de SQS en Ministack (HTTP {estado}).")
        for regiones in cuentas.values():
            for colas in regiones.values():
                if objetivo in objetos_notificados(colas.get(cola, [])):
                    return True
        if control is not None and control():
            # E2 puede consumir la notificación antes del primer sondeo.
            return True
        time.sleep(0.25)
    return False


def verificar_rechazo(origen, api_url, idempotencia, metadatos, esperado, prueba, token):
    estado, respuesta = registrar(origen, api_url, idempotencia, metadatos, token)
    comprobar(estado == esperado and "upload_url" not in respuesta,
              f"{prueba}: se esperaba HTTP {esperado} sin URL firmada, se recibió HTTP {estado}.")


def verificar_carga(endpoint, salidas, origen, datos, metadatos, idempotencia, token, empresa_esperada):
    try:
        import boto3  # noqa: F401
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        raise ErrorIngesta("Instala boto3 con requirements-ministack.txt para usar --verificar.") from None

    api_url, bucket, cola, tabla = (salidas[nombre] for nombre in SALIDAS)
    try:
        dynamo, s3 = clientes_locales(endpoint, origen)
        estado, respuesta = registrar(origen, api_url, idempotencia, metadatos, token)
        reserva_inicial = reserva(estado, respuesta, origen, bucket, len(datos))
        call_id, empresa, clave, url, cabeceras = reserva_inicial
        comprobar(empresa == empresa_esperada, "Empresa de la URL incorrecta.")
        estado, respuesta = registrar(origen, api_url, idempotencia, metadatos, token)
        repetida = reserva(estado, respuesta, origen, bucket, len(datos))
        comprobar(repetida[:3] == reserva_inicial[:3], "A2: el reintento cambió la reserva.")
        comprobar_control(dynamo, tabla, empresa, call_id, clave, bucket, metadatos, idempotencia)

        alteradas = {**cabeceras, "Content-Type": "audio/mpeg"}
        estado = peticion(origen, url, "PUT", datos, alteradas)
        comprobar(estado == 403, f"A3: PUT con cabecera alterada devolvió HTTP {estado}, se esperaba 403.")
        subir_audio(origen, url, datos, cabeceras, call_id, bucket, clave)
        comprobar_objeto(s3, bucket, clave, datos, "A2")
        def procesando():
            item = dynamo.get_item(
                TableName=tabla, ConsistentRead=True,
                Key={"company_id": {"S": empresa}, "registro_id": {"S": f"CONTROL#{call_id}"}},
            ).get("Item", {})
            return item.get("estado", {}).get("S") in {"SEGMENTING", "TRANSCRIBING", "ANALYZING", "COMPLETED"}

        comprobar(sondear(endpoint, origen, cola, (bucket, clave), 30, procesando),
                  "A2: no llegó a SQS el evento ObjectCreated de la clave reservada.")
        print(f"A2 verificado. DynamoDB, s3://{bucket}/{clave} y ObjectCreated coinciden.", flush=True)

        fecha_distinta = (datetime.fromisoformat(metadatos["fecha_llamada"]) - timedelta(days=1)).isoformat()
        verificar_rechazo(origen, api_url, idempotencia,
                          dict(metadatos, fecha_llamada=fecha_distinta), 409, "A3 metadatos distintos", token)
        alternativo = datos[:-1] + bytes([datos[-1] ^ 1])
        estado = peticion(origen, url, "PUT", alternativo, cabeceras)
        comprobar(estado == 412, f"A3: el segundo PUT devolvió HTTP {estado}. Se esperaba HTTP 412.")
        comprobar_objeto(s3, bucket, clave, datos, "A3")
        fuera = f"segments/{empresa}/{call_id}/prueba-filtro.wav"
        s3.put_object(Bucket=bucket, Key=fuera, Body=datos, ContentType=WAV)
        comprobar_objeto(s3, bucket, fuera, datos, "A3")
        comprobar(not sondear(endpoint, origen, cola, (bucket, fuera), 5),
                  "A3: SQS recibió un evento ObjectCreated fuera de raw/.")
        print(f"A3 verificado. HTTP 403, 409 y 412, original intacto y sin aviso para {fuera} en 5 s.")

        ajena = "empresa_ajena" if empresa != "empresa_ajena" else "empresa_distinta"
        for cambio, codigo in (
            ({"company_id": ajena}, 400),
            ({"bytes": MAX_BYTES + 1}, 413),
            ({"content_type": "audio/mpeg"}, 415),
        ):
            verificar_rechazo(origen, api_url, uuid4().hex, dict(metadatos, **cambio), codigo, "A4", token)
        print("A4 verificado. HTTP 400 para empresa ajena, 413 para exceso de tamaño y 415 para otro formato.")
    except (BotoCoreError, ClientError) as error:
        raise ErrorIngesta(f"Falló una operación del SDK local ({type(error).__name__}).") from None


def subir_audio(origen, url, datos, cabeceras, call_id, bucket, clave):
    estado = peticion(origen, url, "PUT", datos, cabeceras)
    comprobar(200 <= estado < 300, f"S3 rechazó el PUT de audio (HTTP {estado}).")
    print(f"Llamada {call_id} registrada (HTTP 202) y WAV cargado (HTTP {estado}).", flush=True)
    print(f"Objeto s3://{bucket}/{clave}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:4567",
                        help="URL base local (por defecto http://127.0.0.1:4567)")
    parser.add_argument("--audio", type=Path, help="Ruta a un WAV propio. El valor por defecto es un WAV sintético.")
    parser.add_argument("--verificar", action="store_true", help="Ejecuta A2–A4 contra el despliegue local.")
    parser.add_argument("--empresa", choices=EMPRESAS, default="empresa_a")
    args = parser.parse_args()

    partes = destino(args.endpoint)
    comprobar(partes.path in {"", "/"} and not partes.query, "Indica la URL base del endpoint sin ruta ni query.")
    args.endpoint = args.endpoint.rstrip("/")
    origen = origen_url(partes)
    salidas = salidas_terraform()
    api_url, bucket, cola, _ = (salidas[nombre] for nombre in SALIDAS)
    api = destino(api_url, origen)
    comprobar(api.path.endswith("/llamadas") and not api.query, "api_url debe apuntar a POST /llamadas.")
    destino(cola, origen)
    datos = cargar_audio(args.audio)
    metadatos = {"content_type": WAV, "bytes": len(datos),
                 "fecha_llamada": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    idempotencia = uuid4().hex
    token = token_carga(args.endpoint, origen, salidas, args.empresa)
    if args.verificar:
        verificar_carga(args.endpoint, salidas, origen, datos, metadatos, idempotencia, token, args.empresa)
    else:
        estado, respuesta = registrar(origen, api_url, idempotencia, metadatos, token)
        call_id, empresa, clave, url, cabeceras = reserva(estado, respuesta, origen, bucket, len(datos))
        comprobar(empresa == args.empresa, "Empresa de la URL incorrecta.")
        subir_audio(origen, url, datos, cabeceras, call_id, bucket, clave)


if __name__ == "__main__":
    try:
        main()
    except (ErrorIngesta, OSError) as error:
        sys.exit(f"Error de ingesta: {error}")
