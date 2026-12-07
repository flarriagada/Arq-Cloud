"""Prueba independiente en el Ministack encendido. No inicia/instala el simulador ni opera AWS."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

BASE = Path(__file__).resolve().parent
REGION = "us-east-1"

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--endpoint",required=True,help="por ejemplo http://127.0.0.1:4566 si corresponde a tu instalación")
    p.add_argument("--solo-plan",action="store_true",help="prepara el plan del ensayo, no crea recursos ni siembra")
    a = p.parse_args()
    if not re.fullmatch(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?/?",a.endpoint):
        p.error("Esta prueba solo se ejecuta en un endpoint localhost o loopback explícito.")
    if not shutil.which("terraform"):
        p.error("Instala Terraform o agrégalo al PATH antes de continuar.")
    if not a.solo_plan:
        try:
            import pyarrow, boto3  # noqa: F401
        except ImportError:
            p.error("Primero instala requirements-local.txt en este mismo Python.")
    def run(argv, capture=False):
        return subprocess.run(list(map(str,argv)),cwd=BASE,check=True,text=True,stdout=subprocess.PIPE if capture else None)
    tf=["terraform","-chdir=infra/ministack"]
    opts=[f"-var=endpoint={a.endpoint}",f"-var=region={REGION}"]
    run(tf + ["init","-input=false"])
    if a.solo_plan:
        run(tf+["plan","-input=false",*opts])
        return
    print("Terraform mostrará el plan local. Escribe yes solo si tabla y bucket son los del ensayo.",flush=True)
    run(tf+["apply",*opts])
    bucket = run(tf+["output","-raw","analytics_bucket"],True).stdout.strip()
    tabla = run(tf+["output","-raw","source_table"],True).stdout.strip()
    if tabla!="h3-ensayo-resultados":
        raise SystemExit("El output no es la tabla de ensayo esperada; siembra cancelada.")
    empresa = "ensayo_"+uuid4().hex[:12]
    fecha = datetime.now(timezone.utc).date().isoformat()
    base=["--empresa",empresa,"--fecha",fecha,"--endpoint",a.endpoint,"--region",REGION]
    print(f"Datos ficticios; empresa exclusiva del ensayo: {empresa}, fecha {fecha}.",flush=True)
    for etapa in ("antes","despues"):
        run([sys.executable,"ensayo/sembrar.py","--etapa",etapa,*base])
        print(f"ETL y consulta en la etapa {etapa}",flush=True)
        run([sys.executable,"src/etl.py","--tabla",tabla,"--bucket",bucket,*base])
        lineas=run([sys.executable,"operacion/consultar.py","--modo","ministack-parquet","--bucket",bucket,*base]+(["--call-id","C03","--esperar-reclamo"] if etapa=="despues" else []),True).stdout
        print(lineas, end="")
        numeros = re.search(r"Llamadas completadas: ([0-9]+) \| Reclamos: ([0-9]+)", lineas)
        esperado = ("2","1") if etapa=="antes" else ("3","2")
        if not numeros or numeros.groups()!=esperado:
            raise SystemExit(f"Verificación fallida ({etapa}): se esperaba llamadas/reclamos={esperado}.")
    print("Verificado: 2 llamadas/1 reclamo antes; 3 llamadas/2 reclamos después, con C03 presente una sola vez.")
    print("Lo observado usa S3/DynamoDB de Ministack y SQL local sobre el Parquet; no es una ejecución de Athena.")

if __name__=="__main__":
    try: main()
    except subprocess.CalledProcessError as exc:
        sys.exit(f"El paso anterior terminó con código {exc.returncode}. No se continuó.")
