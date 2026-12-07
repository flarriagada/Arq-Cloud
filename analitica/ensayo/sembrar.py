"""Solo agrega registros ficticios a la tabla aislada de ensayo en el simulador local."""
import argparse
import ipaddress
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
TABLA_ENSAYO = "h3-ensayo-resultados"


def preparar_lote(etapa, prefijo, fecha):
    items = json.loads((ROOT / "ejemplos" / (etapa + ".json")).read_text(encoding="utf-8"))
    # La misma copia se escribe con la misma PK/SK: repetir la siembra es idempotente.
    return [dict(r, company_id=prefijo + ("_b" if r["company_id"] == "empresa_b" else ""),
                 fecha=fecha, registro_id=r["call_id"] + "-v" + str(r["version"])) for r in items]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--endpoint", required=True)
    p.add_argument("--empresa", required=True, help="usar ensayo_ y un sufijo distinto por sesión")
    p.add_argument("--fecha", required=True)
    p.add_argument("--etapa", required=True, choices=["antes", "despues"])
    p.add_argument("--region", default="us-east-1")
    a = p.parse_args()
    from datetime import date
    u = urlsplit(a.endpoint)
    try:
        local = ipaddress.ip_address(u.hostname or "").is_loopback
    except ValueError:
        local = u.hostname == "localhost"
    if not local or u.scheme not in ("http","https") or u.username or u.password or u.path not in ("","/") or u.query or u.fragment:
        p.error("La siembra solo acepta una URL base localhost/loopback.")
    if not re.fullmatch(r"ensayo_[a-z0-9_-]{1,48}", a.empresa):
        p.error("Usa una empresa de ensayo nueva: ensayo_ seguido de letras minúsculas, dígitos, _ o -.")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", a.fecha):
        p.error("Fecha esperada: AAAA-MM-DD")
    date.fromisoformat(a.fecha)
    try:
        import boto3
    except ImportError:
        p.error("Instala requirements-local.txt en tu entorno de Python.")
    t = boto3.resource("dynamodb", endpoint_url=a.endpoint, region_name=a.region,
                       aws_access_key_id="test", aws_secret_access_key="test").Table(TABLA_ENSAYO)
    expected = {"company_id":"HASH", "registro_id":"RANGE"}
    if {v["AttributeName"]:v["KeyType"] for v in t.key_schema} != expected:
        p.error("El esquema de la tabla de ensayo no coincide. No se modificó nada.")
    for row in preparar_lote(a.etapa, a.empresa, a.fecha):
        t.put_item(Item=row)
    print(f"Ensayo ficticio: {a.etapa}; tabla local {TABLA_ENSAYO}; empresa {a.empresa}; fecha {a.fecha}.")


if __name__ == "__main__":
    main()
