"""Consulta de estado y del último resultado válido para la identidad local."""
from contextlib import closing
from decimal import Decimal
import json
import logging
import os
import re
from time import monotonic

from botocore.exceptions import BotoCoreError, ClientError

from backend.identidad import AccesoDenegado, empresa_autorizada

from analitica.src.etl import fila_valida
from backend.registro import HOSTS_LAMBDA, cliente_local, cliente_rol, endpoint, leer, objeto_json, respuesta


ESTADOS = {"AWAITING_UPLOAD", "SEGMENTING", "TRANSCRIBING", "ANALYZING", "COMPLETED", "FAILED"}
MOTIVOS_SEGUROS = {
    "LONGITUD_INVALIDA", "TIPO_AUDIO_INVALIDO", "WAV_INVALIDO", "DURACION_EXCEDIDA",
    "TRANSCRIBE_FAILED", "TRANSCRIBE_TIMEOUT",
    "FORMATO_INVALIDO", "WAV_TRUNCADO", "TAMANO_INVALIDO",
}
PATRON_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def numero_version(valor):
    if (isinstance(valor, bool) or not isinstance(valor, (int, Decimal)) or
            not 1 <= valor <= 9223372036854775807 or valor != int(valor)):
        raise ValueError("Versión inválida.")
    return int(valor)


def campos_publicos(s3, bucket, empresa, call_id, fecha, version):
    clave = f"processed/{empresa}/{call_id}/v{version}/resultado.json"
    objeto = s3.get_object(Bucket=bucket, Key=clave)
    with closing(objeto["Body"]) as cuerpo:
        artefacto = json.load(cuerpo, object_pairs_hook=objeto_json)
    if (not isinstance(artefacto, dict) or type(artefacto.get("schema_version")) is not int
            or artefacto["schema_version"] != 1 or artefacto.get("company_id") != empresa
            or artefacto.get("call_id") != call_id or artefacto.get("fecha") != fecha
            or type(artefacto.get("version")) is not int or artefacto["version"] != version
            or artefacto.get("estado") != "COMPLETED"):
        raise ValueError("Identidad o esquema del resultado inconsistente.")
    fila = fila_valida(artefacto)
    frecuencias = artefacto.get("frecuencias")
    if not isinstance(frecuencias, dict) or any(
        not termino.strip() or type(cantidad) is not int or cantidad < 1
        for termino, cantidad in frecuencias.items()
    ):
        raise ValueError("Frecuencias inválidas.")
    return dict(categoria=fila["categoria"], tema=fila["tema"], frecuencias=frecuencias)


def consultar(event):
    if event.get("httpMethod") != "GET":
        return respuesta(405, {"error": "Se requiere GET."})
    call_id = (event.get("pathParameters") or {}).get("call_id")
    if not isinstance(call_id, str) or not re.fullmatch(PATRON_UUID, call_id):
        return respuesta(400, {"error": "Se requiere un call_id válido."})
    try:
        empresa = empresa_autorizada(event, "consulta")
        tabla, bucket = os.environ["TABLE_NAME"], os.environ["AUDIO_BUCKET"]
        if os.getenv("TRANSCRIPTION_PROVIDER") == "transcribe":
            cliente = cliente_rol
        else:
            local = endpoint("LOCAL_ENDPOINT", HOSTS_LAMBDA)
            def cliente(servicio):
                return cliente_local(servicio, local)
        if not tabla or not bucket or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", empresa):
            raise ValueError("Configuración local inválida.")
    except AccesoDenegado as error:
        return respuesta(error.estado, {"error": str(error)})
    except (KeyError, ValueError):
        return respuesta(500, {"error": "Configuración local inválida."})

    try:
        dynamo = cliente("dynamodb")
        control = leer(dynamo, tabla, empresa, f"CONTROL#{call_id}")
        if control is None:
            return respuesta(404, {"error": "Llamada no encontrada."})
        estado = control["estado"]
        version = numero_version(control["version"])
        ultima = control.get("ultima_version_valida")
        if ultima is not None:
            ultima = numero_version(ultima)
        if (control["tipo"] != "control" or control["company_id"] != empresa
                or control["call_id"] != call_id or estado not in ESTADOS
                or (ultima is not None and ultima > version)
                or (estado == "COMPLETED") != (ultima == version)):
            raise ValueError("Control de llamada inconsistente.")
        datos = dict(call_id=call_id, estado=estado, version=version, ultima_version_valida=ultima)
        motivo = control.get("motivo")
        if estado == "FAILED" and isinstance(motivo, str) and motivo in MOTIVOS_SEGUROS:
            datos["motivo"] = motivo
        if ultima is not None:
            s3 = cliente("s3")
            datos.update(campos_publicos(s3, bucket, empresa, call_id, control["fecha"], ultima))
        return respuesta(200, datos)
    except (KeyError, TypeError, ValueError, RecursionError):
        return respuesta(500, {"error": "Consulta de llamada inconsistente."})
    except (BotoCoreError, ClientError):
        return respuesta(503, {"error": "Consulta temporalmente no disponible."})


LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


def handler(event, context):
    inicio = monotonic()
    respuesta_http = consultar(event)
    codigo = respuesta_http["statusCode"]
    datos = dict(etapa="consulta", http=codigo, duracion_ms=round((monotonic() - inicio) * 1000))
    if codigo == 200:
        cuerpo = json.loads(respuesta_http["body"])
        datos.update({campo: cuerpo[campo] for campo in ("call_id", "version", "estado")})
    LOG.info(json.dumps(datos))
    return respuesta_http
