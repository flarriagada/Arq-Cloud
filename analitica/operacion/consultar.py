"""CLI del equipo (no exponer a clientes); consultar la partición publicada por el ETL."""
import argparse
import datetime
import ipaddress
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

SQL_PATH = Path(__file__).resolve().parents[1] / "sql" / "resumen.sql"
OUTPUT_COLUMNS = ["llamadas", "reclamos", "coincidencias_id", "reclamos_id"]


def opciones():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--modo", required=True, choices=["aws", "ministack", "parquet", "ministack-parquet"])
    p.add_argument("--empresa", required=True, help="Empresa del caso, según el contrato de analítica.")
    p.add_argument("--fecha", required=True, help="Fecha de la llamada en UTC, AAAA-MM-DD.")
    p.add_argument("--base", help="Base en Glue Data Catalog (no es la tabla DynamoDB).")
    p.add_argument("--tabla", help="Tabla analítica de Glue, utilizada por Athena.")
    p.add_argument("--workgroup", help="Grupo Athena con ubicación de resultados configurada.")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--perfil", help="Perfil de credenciales del equipo. Solo AWS.")
    p.add_argument("--endpoint", help="URL explícita de Ministack. Requerida en modos ministack.")
    p.add_argument("--archivo", type=Path, help="Ruta local completa de la partición Parquet.")
    p.add_argument("--bucket", help="Bucket analítico del ETL. Solo ministack-parquet.")
    p.add_argument("--call-id", help="Si se especifica, exige exactamente una fila con ese identificador.")
    p.add_argument("--esperar-reclamo", action="store_true", help="Exige además que el ID solicitado sea un reclamo.")
    p.add_argument("--timeout", type=int, default=90, help="Espera máxima del cliente por Athena, en segundos.")
    return p


def local_url(url):
    try:
        partes = urlsplit(url or "")
        host = (partes.hostname or "").lower()
        _ = partes.port
    except ValueError as e:
        raise ValueError("URL de Ministack inválida.") from e
    try:
        valido = ipaddress.ip_address(host).is_loopback
    except ValueError:
        valido = host in ("localhost", "ministack", "host.docker.internal")
    if not valido or partes.scheme not in ("http", "https") or partes.path not in ("", "/") or partes.query or partes.fragment or partes.netloc.count("@") or not host:
        raise ValueError("--endpoint debe ser la URL base del simulador local (localhost, loopback, ministack o host.docker.internal).")


def validar(a):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", a.empresa):
        raise ValueError("--empresa: usar letras ASCII, números, guion o guion bajo (1–128).")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.fecha) or datetime.date.fromisoformat(a.fecha).isoformat() != a.fecha:
        raise ValueError("--fecha debe ser una fecha real en formato AAAA-MM-DD.")
    if a.call_id is not None and (not 1 <= len(a.call_id) <= 256 or not a.call_id.isprintable()):
        raise ValueError("--call-id debe tener entre 1 y 256 caracteres imprimibles.")
    if a.esperar_reclamo and not a.call_id:
        raise ValueError("--esperar-reclamo requiere --call-id.")
    if a.timeout < 1:
        raise ValueError("--timeout debe ser positivo.")
    if a.modo in ("aws", "ministack"):
        if not a.base or not a.tabla or not a.workgroup:
            raise ValueError("Athena necesita --base, --tabla y --workgroup (nombres de Terraform).")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,254}", a.tabla):
            raise ValueError("--tabla: identificador SQL con letras, números o guiones bajos.")
    if a.modo.startswith("ministack"):
        if a.perfil:
            raise ValueError("--perfil solo corresponde a AWS; para Ministack se usan credenciales locales.")
        local_url(a.endpoint)
    elif a.endpoint:
        raise ValueError("--endpoint solo se acepta en los modos de Ministack.")
    if a.modo == "parquet" and not a.archivo:
        raise ValueError("Indica --archivo para el modo parquet.")
    if a.modo == "ministack-parquet" and not a.bucket:
        raise ValueError("Indica --bucket para el modo ministack-parquet.")


def query(a, tabla):
    def valor(s):
        return "NULL" if s is None else "'" + s.replace("'", "''") + "'"
    mapa = {"TABLA": '"' + tabla + '"', "EMPRESA": valor(a.empresa), "FECHA": valor(a.fecha), "CALL_ID": valor(a.call_id)}
    return re.sub(r"\[\[([A-Z_]+)\]\]", lambda m: mapa[m.group(1)], SQL_PATH.read_text(encoding="utf-8"))


def client(a, servicio):
    try:
        import boto3
        from botocore.config import Config
    except ImportError as e:
        raise RuntimeError("Falta boto3. Instálalo en el entorno de Python de analítica.") from e
    config = Config(connect_timeout=5, read_timeout=20, retries={"total_max_attempts": 2},
                    ignore_configured_endpoint_urls=True,
                    s3={"addressing_style": "path"} if servicio == "s3" else None)
    if a.modo.startswith("ministack"):
        return boto3.session.Session(aws_access_key_id="test", aws_secret_access_key="test",
                                     region_name=a.region).client(servicio, endpoint_url=a.endpoint, config=config)
    return boto3.session.Session(profile_name=a.perfil, region_name=a.region).client(servicio, config=config)


def ejecutar_athena(a, ath):
    run = ath.start_query_execution(QueryString=query(a, a.tabla), QueryExecutionContext={"Database": a.base},
                                    WorkGroup=a.workgroup, ResultReuseConfiguration={"ResultReuseByAgeConfiguration":{"Enabled":False}})
    qid = run["QueryExecutionId"]
    print(f"Motor: Athena ({'AWS' if a.modo == 'aws' else 'endpoint de Ministack'}) | QueryExecutionId: {qid}", flush=True)
    deadline = time.monotonic() + a.timeout
    while True:
        status = ath.get_query_execution(QueryExecutionId=qid)["QueryExecution"]["Status"]
        state = status["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            raise RuntimeError(f"Athena: {state}: {status.get('StateChangeReason', 'sin detalle')}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"Se agotó la espera local. Revisa esta ejecución en el workgroup: {qid}.")
        time.sleep(min(1, remaining))
    res = ath.get_query_results(QueryExecutionId=qid, MaxResults=10)["ResultSet"]
    rows = [[c.get("VarCharValue") for c in r.get("Data", [])] for r in res.get("Rows", [])]
    if rows and rows[0] == OUTPUT_COLUMNS:
        rows = rows[1:]
    if len(rows) != 1 or len(rows[0]) != len(OUTPUT_COLUMNS):
        raise RuntimeError("La consulta no devolvió exactamente una fila con los cuatro conteos esperados.")
    return tuple(int(n) for n in rows[0])


def key(a):
    return f"curated/company_id={a.empresa}/fecha={a.fecha}/llamadas.parquet"


def ejecutar_parquet(a):
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as e:
        raise RuntimeError("Falta pyarrow. Instálalo en el entorno de Python de analítica.") from e
    if a.modo == "parquet":
        origen = a.archivo.resolve()
        if tuple(origen.parts[-3:]) != (f"company_id={a.empresa}", f"fecha={a.fecha}", "llamadas.parquet"):
            raise ValueError("--archivo debe ser la partición .../company_id=EMPRESA/fecha=FECHA/llamadas.parquet.")
        lugar = str(origen)
    else:
        s3 = client(a, "s3")
        lugar = f"s3://{a.bucket}/{key(a)}"
        body = s3.get_object(Bucket=a.bucket, Key=key(a))["Body"]
        try:
            origen = pa.BufferReader(body.read())
        finally:
            body.close()
    print(f"Motor: SQLite local sobre Parquet | Archivo: {lugar}", flush=True)
    # Los campos de partición están en la ruta exacta, no en los datos físicos.
    pf = pq.ParquetFile(origen)
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE TABLE llamadas (company_id TEXT, fecha TEXT, call_id TEXT, categoria TEXT)")
        for lote in pf.iter_batches(columns=["call_id", "categoria"]):
            vals = lote.to_pydict()
            db.executemany("INSERT INTO llamadas VALUES (?,?,?,?)",
                           ((a.empresa, a.fecha, i, c) for i, c in zip(vals["call_id"], vals["categoria"])))
        return db.execute(query(a, "llamadas")).fetchone()


def main():
    a = opciones().parse_args()
    try:
        validar(a)
        if a.modo in ("aws", "ministack"):
            result = ejecutar_athena(a, client(a, "athena"))
        else:
            result = ejecutar_parquet(a)
        llamadas, reclamos, matches, hit = result
        print(f"Empresa: {a.empresa} | Fecha: {a.fecha} | Llamadas completadas: {llamadas} | Reclamos: {reclamos}")
        if a.call_id:
            print(f"call_id: {a.call_id} | Filas presentes: {matches} | De ellas, reclamos: {hit}")
            if matches != 1 or (a.esperar_reclamo and hit != 1):
                raise ValueError("El ID debe aparecer una vez en la partición" + (" y ser un reclamo." if a.esperar_reclamo else "."))
    except (Exception, KeyboardInterrupt) as e:
        print(f"No se completó la consulta: {str(e) or type(e).__name__}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
