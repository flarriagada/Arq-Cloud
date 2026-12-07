"""Operar la analítica de la demo con el backend integrado. No siembra datos ni crea recursos."""
import argparse
from datetime import date
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace
import consultar

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--modo", required=True, choices=["ministack","aws"])
    p.add_argument("--endpoint",help="Obligatorio en el simulador")
    p.add_argument("--tabla-origen", help="Tabla de resultados del backend; Ministack")
    p.add_argument("--bucket",help="Bucket analítico de destino; Ministack")
    p.add_argument("--job",help="Nombre del Glue job; AWS")
    p.add_argument("--base",help="Base de Glue; AWS")
    p.add_argument("--tabla-catalogo",help="Tabla de Glue; AWS")
    p.add_argument("--workgroup",help="Grupo de trabajo Athena; AWS")
    p.add_argument("--empresa",required=True)
    p.add_argument("--fecha",required=True)
    p.add_argument("--region",default="us-east-1")
    p.add_argument("--perfil",help="Solo AWS")
    p.add_argument("--call-id",help="Verifica que hay exactamente una fila para esa llamada")
    p.add_argument("--esperar-reclamo",action="store_true")
    p.add_argument("--solo-consulta",action="store_true",help="Consulta la última publicación; sin volver a ejecutar el ETL")
    a=p.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",a.empresa) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",a.fecha):
        p.error("Empresa o fecha no válidas.")
    date.fromisoformat(a.fecha)
    if a.esperar_reclamo and not a.call_id: p.error("--esperar-reclamo necesita --call-id.")
    filtro=["--empresa",a.empresa,"--fecha",a.fecha]
    if a.modo=="ministack":
        if a.perfil or not a.endpoint or not a.tabla_origen or not a.bucket:
            p.error("Ministack requiere --endpoint --tabla-origen --bucket y no utiliza --perfil.")
        consultar.local_url(a.endpoint)
        if not a.solo_consulta:
            subprocess.run([sys.executable,str(ROOT/"src/etl.py"),"--endpoint",a.endpoint,"--region",a.region,
                            "--tabla",a.tabla_origen,"--bucket",a.bucket,*filtro],check=True)
        opts=["--modo","ministack-parquet","--endpoint",a.endpoint,"--region",a.region,"--bucket",a.bucket]
    else:
        if a.endpoint or not all([a.job,a.base,a.tabla_catalogo,a.workgroup]):
            p.error("AWS requiere --job --base --tabla-catalogo --workgroup y no usa --endpoint.")
        if not a.solo_consulta:
            from botocore.config import Config
            import boto3
            glue=boto3.session.Session(profile_name=a.perfil,region_name=a.region).client("glue",config=Config(ignore_configured_endpoint_urls=True))
            run=glue.start_job_run(JobName=a.job,Arguments={"--empresa":a.empresa,"--fecha":a.fecha})["JobRunId"]
            print("Glue JobRunId:",run,flush=True)
            fin=time.monotonic()+960
            while time.monotonic()<fin:
                info=glue.get_job_run(JobName=a.job,RunId=run,PredecessorsIncluded=False)["JobRun"]
                estado=info["JobRunState"]
                if estado=="SUCCEEDED": break
                if estado in {"STOPPED","FAILED","TIMEOUT","ERROR","EXPIRED"}:
                    raise RuntimeError(f"Glue {estado}: {info.get('ErrorMessage','ver el JobRunId')}")
                time.sleep(4)
            else: raise RuntimeError("Se agotó la espera del operador; revisar el JobRunId antes de repetir.")
        opts=["--modo","aws","--region",a.region,"--base",a.base,"--tabla",a.tabla_catalogo,"--workgroup",a.workgroup]
        if a.perfil: opts+=["--perfil",a.perfil]
    if a.call_id: opts+=["--call-id",a.call_id]
    if a.esperar_reclamo: opts+=["--esperar-reclamo"]
    subprocess.run([sys.executable,str(ROOT/"operacion/consultar.py"),*opts,*filtro],check=True)


if __name__=="__main__":
    try: main()
    except Exception as e:
        sys.exit(f"No se completó el bloque analítico: {e}")
