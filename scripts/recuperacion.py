"""Ensayo C3 con un WAV sintético y recursos de un solo uso en Ministack."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import flujo, registro
from scripts.local import destino, entorno, verificar

LIMITE = 5


def exigir(condicion, detalle):
    if not condicion:
        raise RuntimeError(detalle)


@contextmanager
def laboratorio(endpoint):
    """Nunca purgar ni cambiar la visibilidad de una cola del despliegue."""
    destino(endpoint)
    verificar(endpoint)
    nombre = "c3-" + uuid4().hex
    with ExitStack() as limpiar:
        db, s3, sqs = [registro.cliente_local(servicio, endpoint)
                       for servicio in ("dynamodb", "s3", "sqs")]
        db.create_table(TableName=nombre, BillingMode="PAY_PER_REQUEST",
                        KeySchema=[dict(AttributeName="company_id", KeyType="HASH"),
                                   dict(AttributeName="registro_id", KeyType="RANGE")],
                        AttributeDefinitions=[dict(AttributeName=k, AttributeType="S")
                                              for k in ("company_id", "registro_id")])
        limpiar.callback(db.delete_table, TableName=nombre)
        s3.create_bucket(Bucket=nombre)

        def retirar_audio():
            for item in s3.list_objects_v2(Bucket=nombre).get("Contents", []):
                s3.delete_object(Bucket=nombre, Key=item["Key"])
            s3.delete_bucket(Bucket=nombre)

        limpiar.callback(retirar_audio)

        def cola(sufijo, **atributos):
            url = sqs.create_queue(QueueName=nombre + sufijo, Attributes=atributos)["QueueUrl"]
            limpiar.callback(sqs.delete_queue, QueueUrl=url)
            return url

        dlq = cola("-segmentos-dlq")
        arn = sqs.get_queue_attributes(QueueUrl=dlq, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
        segmentos = cola("-segmentos", RedrivePolicy=json.dumps(
            dict(deadLetterTargetArn=arn, maxReceiveCount=LIMITE)))
        cierre = cola("-cierre")
        with patch.dict(os.environ, TABLE_NAME=nombre, AUDIO_BUCKET=nombre, LOCAL_ENDPOINT=endpoint,
                        SEGMENTOS_URL=segmentos, CIERRE_URL=cierre, TRANSCRIPTION_PROVIDER="whisper"):
            yield flujo.Flujo("SEGMENTOS_URL"), dlq, cierre


def preparar(servicios):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(31 * 32000))
    datos = buf.getvalue()
    fecha = datetime.now(timezone.utc).date().isoformat()
    reserva = registro.reservar(servicios.dynamo, servicios.tabla, "empresa_a", servicios.bucket,
                                "IDEMPOTENCIA#" + uuid4().hex,
                                ("audio/wav", len(datos), fecha, sha256(datos).hexdigest()))
    llamada = flujo.Llamada("empresa_a", reserva["call_id"], 1)
    objeto = servicios.s3.put_object(Bucket=servicios.bucket, Key=reserva["audio_key"],
                                     Body=datos, ContentType="audio/wav")
    huella = dict(etag=objeto["ETag"].strip('"'), bytes=len(datos))
    flujo.preparar(servicios, llamada, reserva, huella, {})
    return llamada


def recibir(sqs, cola):
    mensajes = sqs.receive_message(QueueUrl=cola, MessageSystemAttributeNames=["ApproximateReceiveCount"],
                                   MaxNumberOfMessages=1).get("Messages", [])
    return mensajes[0] if mensajes else None


def evento(mensaje):
    return dict(Records=[dict(eventSource="aws:sqs", body=mensaje["Body"], attributes=mensaje["Attributes"])])


def confirmar(sqs, cola, mensaje):
    sqs.delete_message(QueueUrl=cola, ReceiptHandle=mensaje["ReceiptHandle"])


def reenviar(servicios, dlq, mensaje, llamada):
    """Reenvío selectivo tras corregir la causa, nunca redrive masivo."""
    cuerpo = flujo.leer_json(mensaje["Body"], "CUERPO_INVALIDO")
    exigir(flujo.identidad(cuerpo) == llamada, "La DLQ contiene otra llamada o versión")
    _, control, intento = flujo.contexto_segmento(servicios, cuerpo, flujo.LISTO, {})
    exigir(intento and control["estado"] == flujo.TRANSCRIBING, "Estado incompatible con reenvío")
    segmento = servicios.leer(llamada, llamada.segmento(cuerpo["index"]))
    exigir(segmento and not segmento.get("parcial_sha256"), "El segmento no está pendiente")
    servicios.enviar(cuerpo)
    confirmar(servicios.sqs, dlq, mensaje)


def cierres_concurrentes(mensaje):
    # El segundo cierre intenta adquirir la concesión mientras el primero aún publica.
    retenido, continuar = Event(), Event()
    publicar = flujo.publicar_resultado

    def pausar(*args, **kwargs):
        retenido.set()
        exigir(continuar.wait(15), "Tiempo agotado con la concesión retenida")
        return publicar(*args, **kwargs)

    with patch.object(flujo, "publicar_resultado", pausar), ThreadPoolExecutor(max_workers=1) as pool:
        primero = pool.submit(flujo.cierre, evento(mensaje), None)
        try:
            exigir(retenido.wait(15), "No se alcanzó la publicación concurrente")
            try:
                flujo.cierre(evento(mensaje), None)
            except flujo.ErrorFlujo as exc:
                if str(exc) != "CIERRE_OCUPADO":
                    raise
            else:
                raise RuntimeError("Dos cierres adquirieron la concesión")
        finally:
            continuar.set()
        exigir(primero.result()["estado"] == flujo.COMPLETED, "No terminó el primer cierre")
    exigir(flujo.cierre(evento(mensaje), None)["estado"] == "DUPLICATE", "Cierre repetido no detectado")


def resultados(servicios):
    filas = servicios.dynamo.scan(TableName=servicios.tabla, ConsistentRead=True)["Items"]
    return [fila for fila in filas if fila["tipo"]["S"] == "llamada"]


def ensayo(servicios, dlq, cierre):
    llamada = preparar(servicios)
    sqs, cola = servicios.sqs, servicios.cola
    intentos = [0, 0]
    for _ in range(LIMITE + 2):
        mensaje = recibir(sqs, cola)
        exigir(mensaje, "No se recibió el fragmento esperado")
        indice = json.loads(mensaje["Body"])["index"]
        intentos[indice] += 1
        exigir(int(mensaje["Attributes"]["ApproximateReceiveCount"]) == intentos[indice],
               "No se reintentó el mismo mensaje")
        try:
            # Fallo transitorio en el primer fragmento y persistente en el segundo.
            if indice == 1 or intentos[indice] == 1:
                with patch.object(flujo.audio, "transcribir", side_effect=TimeoutError("C3_MOTOR")):
                    flujo.transcripcion(evento(mensaje), None)
            else:
                flujo.transcripcion(evento(mensaje), None)
        except TimeoutError as exc:
            if str(exc) != "C3_MOTOR":
                raise
            sqs.change_message_visibility(QueueUrl=cola, ReceiptHandle=mensaje["ReceiptHandle"],
                                          VisibilityTimeout=0)
        else:
            confirmar(sqs, cola, mensaje)
    exigir(intentos == [2, LIMITE] and not recibir(sqs, cola), "Reintentos inesperados en la cola")
    pendiente = recibir(sqs, cierre)
    exigir(pendiente and flujo.cierre(evento(pendiente), None)["estado"] == "WAITING",
           "El cierre aceptó una llamada incompleta")
    confirmar(sqs, cierre, pendiente)
    exigir(not resultados(servicios) and not servicios.s3.list_objects_v2(
        Bucket=servicios.bucket, Prefix="processed/").get("Contents"), "Se publicó un resultado incompleto")
    previo = servicios.leer(llamada, llamada.segmento(0))["parcial_sha256"]
    fallido = recibir(sqs, dlq)
    exigir(fallido and json.loads(fallido["Body"])["index"] == 1, "Falta el segmento en la DLQ")
    print(json.dumps(dict(alerta="DLQ_SEGMENTOS", call_id=llamada.call_id, version=1, indice=1,
                          intentos=intentos, causa="C3_MOTOR", estado="WAITING")), flush=True)

    # Sin inyección de fallos, se devuelve solo el segmento pendiente a su cola original.
    reenviar(servicios, dlq, fallido, llamada)
    recuperado = recibir(sqs, cola)
    exigir(recuperado and recuperado["Body"] == fallido["Body"], "El reenvío cambió la referencia")
    flujo.transcripcion(evento(recuperado), None)
    confirmar(sqs, cola, recuperado)
    final = recibir(sqs, cierre)
    exigir(final, "No se recibió la continuación del cierre")
    cierres_concurrentes(final)
    confirmar(sqs, cierre, final)
    control = servicios.control(llamada)
    filas = resultados(servicios)
    exigir(control["estado"] == flujo.COMPLETED and control["ultima_version_valida"] == 1
           and len(filas) == 1 and filas[0]["call_id"]["S"] == llamada.call_id
           and servicios.leer(llamada, llamada.segmento(0))["parcial_sha256"] == previo
           and not any(recibir(sqs, url) for url in (cola, dlq, cierre)),
           "No se pudo reconciliar control, resultados y colas")
    print("C3 OK. Segmento 0 conservado, segmento 1 recuperado, cierres concurrentes y un único resumen.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:4567")
    args = parser.parse_args()
    inicio = monotonic()
    with patch.dict(os.environ, entorno(), clear=True), laboratorio(args.endpoint) as recursos:
        ensayo(*recursos)
    print(f"Recursos temporales retirados. Duración {monotonic()-inicio:.2f} s.")


if __name__ == "__main__":
    main()
