"""Inventario y retiro explícito de objetos de la demo. Terraform retira la infraestructura."""
from collections import Counter
from hashlib import sha256
import json
import re
from botocore.config import Config

UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
LLAMADA = rf"empresa_[ab]/{UUID}"
AUDIO = re.compile(rf"(?:raw/{LLAMADA}/original\.wav|(?:processed|transcribe)/{LLAMADA}/v[1-9][0-9]*/resultado\.json|partials/{LLAMADA}/v[1-9][0-9]*/0\.json)")
ANALITICA = re.compile(rf"(?:curated/company_id=empresa_[ab]/fecha=\d{{4}}-\d{{2}}-\d{{2}}/llamadas\.parquet|resultados-athena/{UUID}\.(?:csv|txt)(?:\.metadata)?)")


def inventario(s3, datos):
    objetos = []
    for campo, sufijo, patron in (("audio_bucket", "audio", AUDIO),
                                   ("analytics_bucket", "analitica", ANALITICA)):
        if campo not in datos:  # La dirección ya no está en el estado de Terraform.
            continue
        bucket = datos[campo]
        if bucket != datos["prefijo"] + "-" + sufijo:
            raise ValueError("El nombre del bucket no coincide con el estado esperado.")
        destino = dict(Bucket=bucket, ExpectedBucketOwner=datos["cuenta"])
        tags = {t["Key"]: t["Value"] for t in s3.get_bucket_tagging(**destino)["TagSet"]}
        if tags.get("Proyecto") != "ArqCloud" or tags.get("Entorno") != datos["prefijo"]:
            raise ValueError("Etiquetas del bucket inesperadas.")
        if s3.get_bucket_versioning(**destino).get("Status"):
            raise ValueError("Bucket con historial de versiones. Requiere revisión individual.")
        paginas = s3.get_paginator("list_objects_v2").paginate(**destino)
        for pagina in paginas:
            for obj in pagina.get("Contents", []):
                clave = obj["Key"]
                if campo == "analytics_bucket" and clave == "scripts/etl.py":
                    continue  # Objeto administrado directamente por Terraform.
                if not patron.fullmatch(clave):
                    raise ValueError("Objeto fuera del esquema de la demo. Revisar manualmente ambos buckets.")
                objetos.append((bucket, clave, obj["ETag"], obj["Size"]))
    return sorted(objetos)


def gestionar(sesion, datos, accion, confirmar=None):
    s3 = sesion.create_client("s3", region_name=datos["region"],
                              config=Config(ignore_configured_endpoint_urls=True))
    objetos = inventario(s3, datos)
    base = [datos["cuenta"], datos["region"], datos["prefijo"], objetos]
    codigo = sha256(json.dumps(base).encode()).hexdigest()[:16]
    print("Objetos por prefijo", dict(Counter(o[1].split("/")[0] for o in objetos)))
    print("Total de bytes", sum(o[3] for o in objetos))
    if accion == "inventario":
        print("Huella del inventario", codigo)
        return
    if accion == "destruir":
        if objetos:
            raise ValueError("Quedan objetos. Revisa el inventario antes de destruir.")
        return
    if accion != "vaciar" or confirmar != codigo:
        raise ValueError("No se confirmó el inventario actual.")
    for bucket, clave, etag, _ in objetos:
        s3.delete_object(Bucket=bucket, Key=clave, ExpectedBucketOwner=datos["cuenta"], IfMatch=etag)
    if inventario(s3, datos):
        raise ValueError("Aparecieron objetos. Revisar el inventario otra vez.")
    print("Vaciado verificado. Terraform conserva el script del ETL hasta destruir.")
