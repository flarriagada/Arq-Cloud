"""Hito 3. ETL por empresa y fecha (UTC); un único objeto por partición.

Entrada real: tabla DynamoDB de resultados finales de llamada. Si es mixta,
cada segmento debe llevar tipo=segmento y cada resultado tipo=llamada. Ver README.
Las fechas de llamada son inmutables. No se modelan bajas, solo publicaciones y
nuevas versiones. No ejecutar dos escritores simultáneos sobre una partición.
Emplear una ubicación independiente para los ensayos; los JSON nunca van a S3.
"""
import argparse
from datetime import date
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


PENDIENTES = {"pendiente", "pending", "en_proceso", "procesando", "processing", "in_progress",
              "fallida", "fallido", "failed"}
COMPLETOS = {"completada", "completed"}
CATEGORIAS = {"consulta", "reclamo", "solicitud", "mixta", "indeterminada"}
CAMPOS = ("call_id", "version", "categoria", "tema")


def revisar_particion(empresa, fecha):
    if not isinstance(empresa, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", empresa):
        raise ValueError("company_id: usa solo letras, números, guion o guion bajo (1..128).")
    if not isinstance(fecha, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", fecha):
        raise ValueError("fecha: se requiere AAAA-MM-DD (fecha UTC de la llamada).")
    try:
        date.fromisoformat(fecha)
    except ValueError:
        raise ValueError("fecha inexistente: " + fecha) from None


def clave_parquet(empresa, fecha):
    revisar_particion(empresa, fecha)
    return "curated/company_id={}/fecha={}/llamadas.parquet".format(empresa, fecha)


def texto(r, campo):
    v = r.get(campo)
    if not isinstance(v, str) or not v.strip():
        raise ValueError("Resultado inválido: falta texto en el campo " + campo)
    return v.strip()


def fila_valida(r):
    v = r.get("version")
    if (isinstance(v, bool) or not isinstance(v, (int, Decimal)) or
            v != int(v) or not 1 <= int(v) <= 9223372036854775807):
        raise ValueError("version debe ser un entero de 1 en adelante, también en la primera publicación.")
    c = texto(r, "categoria").lower()
    if c not in CATEGORIAS:
        raise ValueError("Categoría no acordada: " + c)
    return dict(call_id=texto(r, "call_id"), version=int(v), categoria=c, tema=texto(r, "tema"))


def vigentes(filas):
    """Resuelve duplicados, detecta contradicciones y devuelve una fila vigente por call_id.
    Las filas que llegan aquí ya pertenecen a una única empresa y fecha.
    """
    versiones = {}
    for raw in filas:
        f = fila_valida(raw)
        k = (f["call_id"], f["version"])
        if k in versiones and versiones[k] != f:
            raise ValueError("Dos resultados diferentes para la misma llamada y versión: {!r}".format(k))
        versiones[k] = f
    finales = {}
    for (ident, _), f in sorted(versiones.items()):
        finales[ident] = f
    return list(finales.values())


def preparar(registros, empresa, fecha):
    revisar_particion(empresa, fecha)
    def filtrar():
        for raw in registros:
            if not isinstance(raw, dict):
                raise ValueError("Cada registro debe ser un objeto con campos del contrato.")
            if raw.get("tipo", "llamada") != "llamada":
                continue
            if raw.get("company_id") != empresa or raw.get("fecha") != fecha:
                continue
            estado = texto(raw, "estado").lower()
            if estado in PENDIENTES:
                continue
            if estado not in COMPLETOS:
                raise ValueError("Estado no acordado: " + estado)
            yield raw
    return vigentes(filtrar())


def resumen(filas):
    """Consulta local de contraste. Athena ejecuta el SQL de la demo contra Parquet."""
    with sqlite3.connect(":memory:") as con:
        con.execute("CREATE TABLE llamadas(call_id TEXT PRIMARY KEY, categoria TEXT)")
        con.executemany("INSERT INTO llamadas VALUES (?,?)", ((f["call_id"], f["categoria"]) for f in filas))
        total, reclamos = con.execute("SELECT COUNT(*), COUNT(CASE WHEN categoria='reclamo' THEN 1 END) FROM llamadas").fetchone()
        ids = [r[0] for r in con.execute("SELECT call_id FROM llamadas WHERE categoria='reclamo' ORDER BY call_id")]
    return total, reclamos, ids


def leer_dynamo(tabla, empresa, fecha):
    """Scan paginado filtrado en DynamoDB. Para el volumen acotado de la demo."""
    kw = {"FilterExpression": "#c = :c AND #f = :f",
          "ExpressionAttributeNames": {"#c": "company_id", "#f": "fecha"},
          "ExpressionAttributeValues": {":c": empresa, ":f": fecha},
          "ConsistentRead": True}
    while True:
        resp = tabla.scan(**kw)
        yield from resp.get("Items", [])
        key = resp.get("LastEvaluatedKey")
        if not key:
            return
        kw["ExclusiveStartKey"] = key


def flecha():
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("El modo Parquet requiere pyarrow; revisa la instalación en el README.") from exc
    return pa, pq


def serializar(filas):
    pa, pq = flecha()
    esquema = pa.schema([pa.field("call_id", pa.string()), pa.field("version", pa.int64()),
                         pa.field("categoria", pa.string()), pa.field("tema", pa.string())])
    tabla = pa.Table.from_pylist(filas, schema=esquema)
    buf = io.BytesIO()
    pq.write_table(tabla, buf, compression="snappy")
    return buf.getvalue()


def deserializar(data):
    pa, pq = flecha()
    tabla = pq.ParquetFile(pa.BufferReader(data)).read()
    if tuple(tabla.column_names) != CAMPOS:
        raise ValueError("El Parquet existente no corresponde al esquema acordado; no se sobrescribirá.")
    return tabla.to_pylist()


def publicar_local(carpeta, key, filas):
    destino = Path(carpeta) / key
    destino.parent.mkdir(parents=True, exist_ok=True)
    previas = deserializar(destino.read_bytes()) if destino.exists() else []
    final = vigentes(previas + filas)
    data = serializar(final)
    releidas = deserializar(data)
    if releidas != final:
        raise ValueError("La verificación local de Parquet falló.")
    name = None
    try:
        with NamedTemporaryFile(dir=destino.parent, delete=False) as temp:
            name = temp.name
            temp.write(data)
        os.replace(name, destino)
    finally:
        if name and os.path.exists(name):
            os.remove(name)
    return releidas


def publicar_s3(s3, bucket, key, filas):
    # list por la clave exacta: distingue un objeto ausente de AccessDenied y
    # permite acotar s3:ListBucket por el prefijo. Un error nunca se trata como "vacío".
    objetos = s3.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1).get("Contents", [])
    previas = []
    if any(o["Key"] == key for o in objetos):
        body = s3.get_object(Bucket=bucket, Key=key)["Body"]
        try:
            previas = deserializar(body.read())
        finally:
            body.close()
    final = vigentes(previas + filas)
    data = serializar(final)
    if deserializar(data) != final:
        raise ValueError("No se reemplazó la partición: no se pudo verificar el Parquet.")
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/octet-stream")
    return final


def sdk(endpoint, region=None):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("La lectura del backend requiere boto3; revisa el README.") from exc
    opts = {"region_name": region} if region else {}
    if endpoint:
        url = urlsplit(endpoint)
        if (url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password
                or url.query or url.fragment or url.hostname.endswith((".amazonaws.com", ".amazonaws.com.cn", ".api.aws"))):
            raise ValueError("--endpoint debe ser la URL HTTP(S) del simulador, sin usuario ni contraseña; para AWS omítelo.")
        # Las credenciales locales son de prueba; nunca reenviar credenciales AWS al simulador.
        opts = dict(endpoint_url=endpoint, aws_access_key_id="test", aws_secret_access_key="test",
                    region_name=region or os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1")
    dynamo = boto3.resource("dynamodb", **opts)
    s3 = boto3.client("s3", config=Config(s3={"addressing_style": "path"}) if endpoint else None, **opts)
    return dynamo, s3


def main(argv=None):
    parser = argparse.ArgumentParser(description="Materializa resultados por empresa y día.")
    origen = parser.add_mutually_exclusive_group(required=True)
    origen.add_argument("--entrada", help="Archivo JSON de desarrollo: lista o {registros:[...]}.")
    origen.add_argument("--tabla", help="Tabla DynamoDB de resultados, sin pasar por datos de ejemplo.")
    parser.add_argument("--empresa", required=True)
    parser.add_argument("--fecha", required=True)
    parser.add_argument("--bucket")
    parser.add_argument("--region", help="Región explícita; si se omite usa la configuración de AWS.")
    parser.add_argument("--en-glue", choices=["0", "1"], default="0", help=argparse.SUPPRESS)
    parser.add_argument("--endpoint", help="URL del endpoint de Ministack, solo en ejecución local real.")
    parser.add_argument("--salida-local", default="salida_local")
    parser.add_argument("--parquet", action="store_true", help="Escribe Parquet en el ensayo con JSON.")
    args, desconocidos = parser.parse_known_args(argv)
    # El trabajo Glue (nube o emulador) incluye --en-glue=1 como argumento por defecto.
    # Fuera de ese trabajo, detectamos errores tipográficos voluntariamente.
    if desconocidos and (args.entrada or args.en_glue != "1"):
        parser.error("argumentos no reconocidos: " + " ".join(desconocidos))
    key = clave_parquet(args.empresa, args.fecha)
    if args.entrada:
        if args.bucket or args.endpoint:
            parser.error("La entrada de ensayo no se mezcla con DynamoDB ni se publica en S3.")
        with open(args.entrada, encoding="utf-8-sig") as f:
            datos = json.load(f)
        if isinstance(datos, dict):
            datos = datos.get("registros")
        if not isinstance(datos, list):
            parser.error("El JSON debe ser una lista o un objeto con una lista 'registros'.")
        filas = preparar(datos, args.empresa, args.fecha)
        if args.parquet:
            filas = publicar_local(args.salida_local, key, filas)
            print("Parquet local:", Path(args.salida_local) / key)
        print("ENSAYO CON JSON; no es evidencia AWS/Ministack.")
    else:
        if not args.bucket:
            parser.error("--tabla exige --bucket.")
        if args.parquet:
            parser.error("En modo DynamoDB la salida siempre es Parquet en S3.")
        ddb, s3 = sdk(args.endpoint, args.region)
        filas = preparar(leer_dynamo(ddb.Table(args.tabla), args.empresa, args.fecha), args.empresa, args.fecha)
        filas = publicar_s3(s3, args.bucket, key, filas)
        print("Publicado:", "s3://{}/{}".format(args.bucket, key))
    total, reclamos, ids = resumen(filas)
    print(json.dumps(dict(company_id=args.empresa, fecha=args.fecha, llamadas=total,
                          reclamos=reclamos, ids_reclamos=ids), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as e:
        print("ETL: " + str(e), file=sys.stderr)
        raise SystemExit(1)
