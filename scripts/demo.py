"""E3 en Ministack. Contrasta el mismo ID antes, después y tras la reentrega."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from uuid import uuid4, UUID

from filelock import FileLock

from local import ROOT, INFRA, entorno, verificar, destino
import ingesta as api

sys.path.insert(0, str(ROOT))
from analitica.operacion import consultar
from analitica.src import etl
from backend.registro import cliente_local, leer
from backend.flujo import Llamada


def etapa(titulo):
    print(f"\n{titulo}", flush=True)


def inspeccionar(args, recursos, resultado, manual=False):
    """Lee artefactos locales ya publicados sin subir audio ni iniciar el ETL."""
    llamada = Llamada(args.empresa, resultado["call_id"], resultado["version"])
    tabla = recursos["source_table"]
    bucket = recursos["audio_bucket"]
    db = cliente_local("dynamodb", args.endpoint)
    s3 = cliente_local("s3", args.endpoint)
    control = leer(db, tabla, llamada.empresa, llamada.control)
    api.comprobar(control and control["estado"] == "COMPLETED" and control["version"] == llamada.version,
                  "El registro de control cambió durante la demostración.")
    original = control["audio_key"]
    meta = s3.head_object(Bucket=bucket, Key=original)
    api.comprobar(meta["ContentLength"] == control["objeto"]["bytes"] and
                  meta["ETag"].strip('"') == control["objeto"]["etag"], "El evento y el WAV no coinciden.")
    if manual:
        etapa("S3 · original")
        print(f"s3://{bucket}/{original} · {meta['ContentLength']} bytes")
    intento = leer(db, tabla, llamada.empresa, llamada.intento)
    clave = llamada.objeto("processed", "resultado.json")
    cuerpo = s3.get_object(Bucket=bucket, Key=clave)["Body"]
    try:
        artefacto = json.loads(cuerpo.read())
    finally:
        cuerpo.close()
    api.comprobar(artefacto["call_id"] == llamada.call_id and artefacto["company_id"] == llamada.empresa
                  and artefacto["version"] == llamada.version, "Resultado de otra llamada.")
    print("Modelo", intento["modelo"], "· segmentos", len(intento["manifiesto"]))
    print(f"s3://{bucket}/{clave}")
    if manual or args.mostrar_texto:
        print("Transcripción", json.dumps(artefacto["texto"], ensure_ascii=False))
    etapa("DynamoDB · resumen" if manual else "[4/5] Persistencia · DynamoDB")
    identificador = sha256(llamada.call_id.encode()).hexdigest()
    fila = leer(db, tabla, llamada.empresa, f"LLAMADA#{identificador}#v{llamada.version}")
    api.comprobar(fila and all(fila[k] == resultado[k] for k in ("call_id", "estado", "version", "categoria", "tema")),
                  "DynamoDB y la API no coinciden.")
    print(tabla, "·", llamada.control)
    print(json.dumps({k: fila[k] for k in ("company_id", "fecha", "call_id", "estado", "categoria", "tema")},
                     ensure_ascii=False, indent=2))


def seguimiento(origen, plantilla, ident, segundos, token):
    url = plantilla.replace("{call_id}", ident)
    limite = time.monotonic() + segundos
    anterior = None
    while time.monotonic() < limite:
        codigo, info = api.peticion(origen, url, "GET", cabeceras=api.autorizacion(token), max_json=65536)
        api.comprobar(codigo == 200 and info.get("call_id") == ident, f"GET de llamada: HTTP {codigo}")
        estado = info["estado"]
        if estado != anterior:
            print("Estado:", estado, flush=True)
            anterior = estado
        if estado == "COMPLETED":
            print("Resultado:", json.dumps(info, ensure_ascii=False), flush=True)
            return info
        if estado == "FAILED":
            raise RuntimeError(info.get("motivo", "Procesamiento fallido"))
        time.sleep(1)
    raise TimeoutError(f"Tiempo agotado esperando {ident}. Último estado: {anterior}")


def contar(endpoint, recursos, empresa, fecha, ident=None):
    bucket = recursos["analytics_bucket"]
    dynamo, s3 = etl.sdk(endpoint, "us-east-1")
    tabla = dynamo.Table(recursos["source_table"])
    filas = etl.preparar(etl.leer_dynamo(tabla, empresa, fecha), empresa, fecha)
    etl.publicar_s3(s3, bucket, etl.clave_parquet(empresa, fecha), filas)
    args = SimpleNamespace(empresa=empresa, fecha=fecha, call_id=ident, bucket=bucket,
                           modo="ministack-parquet", endpoint=endpoint, region="us-east-1")
    conteos = consultar.ejecutar_parquet(args)
    print("SQL (llamadas, reclamos, ID, reclamos del ID):", conteos, flush=True)
    return conteos


def reentregar(endpoint, origen, recursos, clave, datos):
    """Reproduce el aviso de creación para el mismo original sin volver a escribirlo."""
    cola = recursos["ingest_queue_url"]
    api.destino(cola, origen)
    bucket = recursos["audio_bucket"]
    meta = cliente_local("s3", endpoint).head_object(Bucket=bucket, Key=clave)
    evento = {"Records": [{"eventVersion": "2.6", "eventSource": "aws:s3", "eventName": "ObjectCreated:Put",
                            "s3": {"s3SchemaVersion": "1.0", "bucket": {"name": bucket},
                                   "object": {"key": clave, "size": len(datos),
                                              "eTag": meta["ETag"].strip('"')}}}]}
    sqs = cliente_local("sqs", endpoint)
    mensaje = sqs.send_message(QueueUrl=cola, MessageBody=json.dumps(evento))["MessageId"]
    # La API de inspección de Ministack incluye también los mensajes invisibles.
    dlq = recursos["ingest_dlq_url"]
    api.destino(dlq, origen)
    url = endpoint + "/_ministack/sqs/messages"
    limite = time.monotonic() + 45
    while time.monotonic() < limite:
        estado, info = api.peticion(origen, url, "GET", max_json=4 * 1024 * 1024)
        api.comprobar(estado == 200, "Falló la inspección de SQS.")
        colas = {k: v for regiones in info["messages"].values()
                 for grupo in regiones.values() for k, v in grupo.items()}
        api.comprobar(cola in colas and dlq in colas, "Faltan las colas de ingesta en la inspección.")
        api.comprobar(not any(m["MessageId"] == mensaje or clave in m["Body"] for m in colas[dlq]),
                      "La reentrega pasó a DLQ.")
        if not any(m["MessageId"] == mensaje for m in colas[cola]):
            print("Reentrega consumida por la cola de ingesta:", mensaje, flush=True)
            return
        time.sleep(0.5)
    raise TimeoutError("No se confirmó el consumo de la reentrega.")


def ejecutar(args):
    destino(args.endpoint)
    verificar(args.endpoint)
    origen = api.origen_url(api.destino(args.endpoint))
    recursos = api.salidas_terraform(("analytics_bucket", "consulta_url", "ingest_dlq_url"))
    for campo in ("api_url", "consulta_url", "ingest_queue_url"):
        api.destino(recursos[campo], origen)
    with api.supervisor(args.endpoint, origen, recursos, args.empresa) as token:
        ensayo(args, origen, recursos, token)


def ensayo(args, origen, recursos, token):
    if args.estado or args.inspeccionar:
        resultado = seguimiento(origen, recursos["consulta_url"], str(args.estado or args.inspeccionar),
                                args.timeout, token)
        if args.inspeccionar:
            inspeccionar(args, recursos, resultado, manual=True)
        return
    datos = api.cargar_audio(args.audio)
    instante = datetime.now(timezone.utc)
    fecha = instante.date().isoformat()
    meta = {"fecha_llamada": instante.isoformat(), "content_type": api.WAV, "bytes": len(datos)}
    # Un escritor durante todo el ensayo. Evita que dos operadores locales mezclen conteos.
    with FileLock(str(INFRA / "build" / f"{args.empresa}-{fecha}.lock"), timeout=1):
        etapa(f"Antes de la carga · {args.empresa} · {fecha} UTC")
        n, r, _, _ = contar(args.endpoint, recursos, args.empresa, fecha)
        etapa("[1/5] Ingesta · API Gateway y S3")
        carga = api.token_carga(args.endpoint, origen, recursos, args.empresa)
        codigo, resp = api.registrar(origen, recursos["api_url"], uuid4().hex, meta, carga)
        bucket = recursos["audio_bucket"]
        ident, empresa, clave, url, headers = api.reserva(codigo, resp, origen, bucket, len(datos))
        api.comprobar(empresa == args.empresa, "Empresa de la demo no coincide.")
        api.subir_audio(origen, url, datos, headers, ident, bucket, clave)
        etapa("[2/5] Eventos · SQS")
        cola = recursos["ingest_queue_url"]
        print("Cola de ingesta", cola.rsplit("/", 1)[-1], flush=True)
        visto = api.sondear(args.endpoint, origen, cola, (bucket, clave), 0.25)
        if visto:
            print("Evento ObjectCreated observado en SQS para el WAV cargado.")
        else:
            print("Aviso original no visible en la cola. Se verificará su huella en el control.")
        etapa("[3/5] Cómputo · Lambda y Whisper")
        resultado = seguimiento(origen, recursos["consulta_url"], ident, args.timeout, token)
        inspeccionar(args, recursos, resultado)
        print("La huella del evento guardada por el consumidor coincide con el WAV de S3.")
        reclamo = int(resultado["categoria"] == "reclamo")
        esperado = (n + 1, r + reclamo, 1, reclamo)
        etapa("[5/5] Analítica · Parquet y SQLite")
        print("Después de procesar la llamada")
        despues = contar(args.endpoint, recursos, args.empresa, fecha, ident)
        api.comprobar(despues == esperado, f"Conteos inesperados, se esperaba {esperado}.")
        api.comprobar(not args.esperar_reclamo or reclamo, "El audio no clasificó como reclamo.")
        etapa("Idempotencia · repetir el aviso sin volver a subir el audio")
        reentregar(args.endpoint, origen, recursos, clave, datos)
        final = seguimiento(origen, recursos["consulta_url"], ident, args.timeout, token)
        api.comprobar(final == resultado, "Cambió la versión o el resultado tras la reentrega.")
        api.comprobar(contar(args.endpoint, recursos, args.empresa, fecha, ident) == despues,
                      "El conteo cambió con la reentrega.")
        print("Verificado: una sola llamada vigente tras la reentrega.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    opcion = parser.add_mutually_exclusive_group(required=True)
    opcion.add_argument("--audio", type=Path)
    opcion.add_argument("--estado", type=UUID, help="Esperar el resultado de una llamada ya registrada")
    opcion.add_argument("--inspeccionar", type=UUID, help="Leer S3, transcripción y DynamoDB del ID local")
    parser.add_argument("--mostrar-texto", action="store_true", help="Mostrar la transcripción en la terminal local")
    parser.add_argument("--esperar-reclamo", action="store_true")
    parser.add_argument("--endpoint", default="http://127.0.0.1:4567")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--empresa", choices=api.EMPRESAS, default="empresa_a")
    args = parser.parse_args()
    local = entorno()
    os.environ.clear()
    os.environ.update(local)
    try:
        ejecutar(args)
    except (api.ErrorIngesta, RuntimeError, ValueError, OSError) as exc:
        sys.exit(f"Demo interrumpida: {exc}")
