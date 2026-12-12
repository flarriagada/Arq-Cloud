"""Transcripción por lotes. El orquestador conserva en SQS solo referencias."""
from hashlib import sha256
import json

from botocore.exceptions import ClientError

MODELO = "amazon-transcribe:es-US:v1"
INICIAR = "INICIAR"
VERIFICAR = "VERIFICAR"
# Dejar margen para los consumidores de ingesta y cierre en la misma cadena.
ESPERAS = (30, 30, 30, 30, 60, 60, 60, 120, 120, 120)


class TrabajoInvalido(ValueError):
    pass


def nombre_trabajo(bucket, salida):
    # La salida incluye empresa, llamada y versión. Un reintento de Start tras
    # perder la respuesta debe recuperar el mismo trabajo, incluso en paralelo.
    return "h3-" + sha256(f"{bucket}/{salida}".encode()).hexdigest()


def trabajo(cliente, bucket, entrada, salida, iniciar):
    nombre = nombre_trabajo(bucket, salida)
    fuente = {"MediaFileUri": f"s3://{bucket}/{entrada}"}
    respuesta = None
    if iniciar:
        try:
            respuesta = cliente.start_transcription_job(
                TranscriptionJobName=nombre, LanguageCode="es-US", MediaFormat="wav",
                Media=fuente, OutputBucketName=bucket, OutputKey=salida)
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "ConflictException":
                raise
    if respuesta is None:
        respuesta = cliente.get_transcription_job(TranscriptionJobName=nombre)
    job = respuesta["TranscriptionJob"]
    if (job.get("TranscriptionJobName") != nombre or job.get("Media") != fuente
            or job.get("LanguageCode") != "es-US"):
        raise TrabajoInvalido("TRABAJO_INCONSISTENTE")
    return job["TranscriptionJobStatus"]


def extraer(bruto, nombre):
    try:
        datos = json.loads(bruto)
        texto = datos["results"]["transcripts"][0]["transcript"]
        if (datos["jobName"] != nombre or datos["status"] != "COMPLETED"
                or not isinstance(texto, str)):
            raise ValueError
    except (ValueError, KeyError, IndexError, TypeError):
        raise TrabajoInvalido("SALIDA_TRANSCRIBE_INVALIDA") from None
    return texto
