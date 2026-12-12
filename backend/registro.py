"""Registro de llamadas y firma del PUT de audio para el entorno Ministack."""
import base64
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
import re
import logging
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.identidad import AccesoDenegado, empresa_autorizada


MAX_BYTES = 20 * 1024 * 1024
EXPIRES_IN = 300
PENDIENTE = "AWAITING_UPLOAD"
HOSTS_CLIENTE = {"localhost", "127.0.0.1", "::1"}
HOSTS_LAMBDA = HOSTS_CLIENTE | {"host.docker.internal", "ministack"}
SERIALIZADOR = TypeSerializer()
DESERIALIZADOR = TypeDeserializer()


class ErrorSolicitud(ValueError):
    def __init__(self, estado, mensaje):
        super().__init__(mensaje)
        self.estado = estado


def endpoint(nombre, hosts):
    valor = os.environ[nombre]
    if not re.fullmatch(r"https?://(?:[a-zA-Z0-9.-]+|\[::1\])(?::[0-9]{1,5})?/?", valor):
        raise ValueError(nombre)
    url = urlsplit(valor)
    if url.hostname not in hosts or url.port == 0:
        raise ValueError(nombre)
    return valor.rstrip("/")


def cliente_rol(servicio):
    """Solo para el entorno de AWS seleccionado de forma explícita en Terraform."""
    if (os.getenv("TRANSCRIPTION_PROVIDER") != "transcribe"
            or "LOCAL_ENDPOINT" in os.environ or "PUBLIC_ENDPOINT" in os.environ):
        raise ValueError("Configuración de AWS incompatible")
    # Firmar el host regional desde el inicio. Un PUT firmado no puede seguir
    # el 307 del dominio global de un bucket recién creado.
    config = Config(signature_version="s3v4", s3={"addressing_style": "virtual"}) if servicio == "s3" else None
    return boto3.client(servicio, config=config)


def cliente_local(servicio, url):
    config = Config(proxies={})
    if servicio == "s3":
        config = Config(signature_version="s3v4", s3={"addressing_style": "path"}, proxies={})
    return boto3.client(
        servicio, endpoint_url=url, region_name=os.getenv("AWS_REGION", "us-east-1"),
        aws_access_key_id="test", aws_secret_access_key="test", config=config,
    )


def clave_idempotencia(evento):
    cabecera = "idempotency-key"
    valores = [
        valor
        for nombre, grupo in (evento.get("multiValueHeaders") or {}).items()
        if nombre.lower() == cabecera
        for valor in grupo
    ]
    if not valores:
        valores = [
            valor
            for nombre, valor in (evento.get("headers") or {}).items()
            if nombre.lower() == cabecera
        ]
    if len(valores) != 1 or not isinstance(valores[0], str) or not re.fullmatch(
            r"[!-~]{1,256}", valores[0]):
        raise ErrorSolicitud(400, "Se requiere una sola cabecera Idempotency-Key válida.")
    return "IDEMPOTENCIA#" + sha256(valores[0].encode("ascii")).hexdigest()


def objeto_json(pares):
    objeto = dict(pares)
    if len(objeto) != len(pares):
        raise ValueError("Campo JSON repetido")
    return objeto


def metadatos(evento):
    cuerpo = evento.get("body")
    if not isinstance(cuerpo, str):
        raise ErrorSolicitud(400, "Se requiere un cuerpo JSON.")
    try:
        if evento.get("isBase64Encoded"):
            cuerpo = base64.b64decode(cuerpo, validate=True).decode("utf-8")
        datos = json.loads(cuerpo, object_pairs_hook=objeto_json)
    except (ValueError, RecursionError):
        raise ErrorSolicitud(400, "El cuerpo JSON es inválido.") from None
    if not isinstance(datos, dict) or set(datos) != {"content_type", "bytes", "fecha_llamada"}:
        raise ErrorSolicitud(400, "Se requieren content_type, bytes y fecha_llamada.")
    if datos["content_type"] != "audio/wav":
        raise ErrorSolicitud(415, "Se requiere content_type audio/wav.")
    cantidad = datos["bytes"]
    if type(cantidad) is not int or cantidad <= 0:
        raise ErrorSolicitud(400, "bytes debe ser un entero positivo.")
    if cantidad > MAX_BYTES:
        raise ErrorSolicitud(413, "El tamaño máximo es de 20 MiB.")
    try:
        fecha = datos["fecha_llamada"]
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fecha):
            dia = instante = date.fromisoformat(fecha).isoformat()
        else:
            con_zona = datetime.fromisoformat(fecha)
            if con_zona.utcoffset() is None:
                raise ValueError
            utc = con_zona.astimezone(timezone.utc)
            dia, instante = utc.date().isoformat(), utc.isoformat()
    except (ValueError, TypeError, OverflowError):
        raise ErrorSolicitud(400, "fecha_llamada debe ser un día UTC o una fecha con zona.") from None
    canonico = dict(datos, fecha_llamada=instante)
    huella = sha256(json.dumps(canonico, sort_keys=True).encode("utf-8")).hexdigest()
    return datos["content_type"], cantidad, dia, huella


def atributos(item):
    return {nombre: SERIALIZADOR.serialize(valor) for nombre, valor in item.items()}


def leer(dynamo, tabla, empresa, registro_id):
    item = dynamo.get_item(
        TableName=tabla, Key=atributos(dict(company_id=empresa, registro_id=registro_id)),
        ConsistentRead=True,
    ).get("Item")
    if not item:
        return None
    return {nombre: DESERIALIZADOR.deserialize(valor) for nombre, valor in item.items()}


def clave_audio(empresa, call_id):
    return f"raw/{empresa}/{call_id}/original.wav"


def reservar(dynamo, tabla, empresa, bucket, idempotencia, solicitud):
    content_type, cantidad, dia, huella = solicitud
    indice = leer(dynamo, tabla, empresa, idempotencia)
    if indice is None:
        call_id = str(uuid4())
        indice = dict(company_id=empresa, registro_id=idempotencia, tipo="idempotencia",
                      call_id=call_id, huella=huella)
        control = dict(company_id=empresa, registro_id=f"CONTROL#{call_id}", tipo="control",
                       call_id=call_id, fecha=dia, estado=PENDIENTE, version=1,
                       audio_bucket=bucket, audio_key=clave_audio(empresa, call_id),
                       content_type=content_type, bytes=cantidad)
        try:
            dynamo.transact_write_items(TransactItems=[
                {"Put": dict(TableName=tabla, Item=atributos(item),
                             ConditionExpression="attribute_not_exists(company_id)")}
                for item in (indice, control)
            ])
        except ClientError as error:
            if error.response["Error"]["Code"] not in {
                "TransactionCanceledException", "TransactionConflictException",
            }:
                raise
            # Otra solicitud pudo reservar la misma clave entre la lectura y la transacción.
            indice = leer(dynamo, tabla, empresa, idempotencia)
            if indice is None:
                raise
    if indice["huella"] != huella:
        raise ErrorSolicitud(409, "Idempotency-Key ya está asociada a otros metadatos.")
    return leer(dynamo, tabla, empresa, f"CONTROL#{indice['call_id']}")


def respuesta(estado, cuerpo):
    return {
        "statusCode": estado,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(cuerpo, ensure_ascii=False),
    }


def registrar(event):
    if event.get("httpMethod") != "POST":
        return respuesta(405, {"error": "Se requiere POST."})
    try:
        empresa = empresa_autorizada(event, "carga")
        idempotencia = clave_idempotencia(event)
        solicitud = metadatos(event)
        tabla, bucket = os.environ["TABLE_NAME"], os.environ["AUDIO_BUCKET"]
        if os.getenv("TRANSCRIPTION_PROVIDER") == "transcribe":
            if "LOCAL_ENDPOINT" in os.environ or "PUBLIC_ENDPOINT" in os.environ:
                raise ValueError("Entornos mezclados")
            cliente = cliente_rol
        else:
            local = endpoint("LOCAL_ENDPOINT", HOSTS_LAMBDA)
            publico = endpoint("PUBLIC_ENDPOINT", HOSTS_CLIENTE)
            def cliente(servicio):
                return cliente_local(servicio, publico if servicio == "s3" else local)
        if not tabla or not bucket or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", empresa):
            raise ValueError("Configuración local inválida")
    except ErrorSolicitud as error:
        return respuesta(error.estado, {"error": str(error)})
    except AccesoDenegado as error:
        return respuesta(error.estado, {"error": str(error)})
    except (KeyError, ValueError):
        return respuesta(500, {"error": "Configuración local inválida."})
    try:
        dynamo = cliente("dynamodb")
        control = reservar(dynamo, tabla, empresa, bucket, idempotencia, solicitud)
        if not control or control["tipo"] != "control":
            return respuesta(500, {"error": "La reserva es inconsistente."})
        call_id, estado = control["call_id"], control["estado"]
        resultado = dict(call_id=call_id, estado=estado)
        if estado == PENDIENTE:
            clave = clave_audio(empresa, call_id)
            if control["audio_bucket"] != bucket or control["audio_key"] != clave:
                return respuesta(500, {"error": "La ubicación de la reserva es inconsistente."})
            content_type, cantidad = control["content_type"], int(control["bytes"])
            resultado["upload_url"] = cliente("s3").generate_presigned_url(
                "put_object", HttpMethod="PUT", ExpiresIn=EXPIRES_IN,
                Params=dict(Bucket=bucket, Key=clave, ContentType=content_type,
                            ContentLength=cantidad, IfNoneMatch="*"),
            )
            resultado["expires_in"] = EXPIRES_IN
            resultado["headers"] = {
                "Content-Type": content_type, "Content-Length": str(cantidad), "If-None-Match": "*",
            }
        return respuesta(202, resultado)
    except ErrorSolicitud as error:
        return respuesta(error.estado, {"error": str(error)})
    except (BotoCoreError, ClientError):
        return respuesta(503, {"error": "Registro temporalmente no disponible."})


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


def handler(event, context):
    inicio = monotonic()
    respuesta_http = registrar(event)
    datos = json.loads(respuesta_http["body"])
    log = dict(etapa="registro", http=respuesta_http["statusCode"],
               duracion_ms=round((monotonic() - inicio) * 1000))
    if "call_id" in datos:
        log.update(call_id=datos["call_id"], estado=datos["estado"])
    LOG.info(json.dumps(log))
    return respuesta_http
