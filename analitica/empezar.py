"""Desde la carpeta analitica: py -3 empezar.py. Sin credenciales ni instalaciones."""
import argparse
import importlib.util
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent
def modulo(nombre, ruta):
    spec = importlib.util.spec_from_file_location(nombre, ruta)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--parquet", action="store_true", help="ensaya escritura, relectura y SQL sobre Parquet")
    args = p.parse_args()
    etl = modulo("etl", BASE / "src/etl.py")
    cli = modulo("consulta", BASE / "operacion/consultar.py")
    print("PRUEBA DE ANALÍTICA | datos ficticios | empresa_a | 2026-12-01", flush=True)
    with TemporaryDirectory() as tmp:
        for etapa, esperado in [("antes", (2,1,0,0)),("despues",(3,2,1,1))]:
            archivo = BASE / "ejemplos" / (etapa + ".json")
            a = SimpleNamespace(empresa="empresa_a", fecha="2026-12-01", call_id="C03")
            filas = etl.preparar(json.loads(archivo.read_text(encoding="utf-8")),a.empresa,a.fecha)
            with sqlite3.connect(":memory:") as db:
                db.execute("CREATE TABLE llamadas(company_id TEXT,fecha TEXT,call_id TEXT,categoria TEXT)")
                db.executemany("INSERT INTO llamadas VALUES(?,?,?,?)",[(a.empresa,a.fecha,f["call_id"],f["categoria"]) for f in filas])
                total = db.execute(cli.query(a,"llamadas")).fetchone()
            if total != esperado:
                raise SystemExit(f"ERROR {etapa}: calculado {total}, esperado {esperado}.")
            print(f"{etapa}: {total[0]} llamadas completadas | reclamos: {total[1]} | filas de C03: {total[2]}",flush=True)
            if args.parquet:
                raiz = Path(tmp) / etapa
                subprocess.run([sys.executable, str(BASE/"src/etl.py"), "--entrada", str(archivo),"--empresa",a.empresa,"--fecha",a.fecha,"--parquet","--salida-local",str(raiz)],check=True)
                path = raiz / etl.clave_parquet(a.empresa,a.fecha)
                consulta=[sys.executable, str(BASE/"operacion/consultar.py"), "--modo","parquet","--archivo",str(path),"--empresa",a.empresa,"--fecha",a.fecha]
                if etapa=="despues":
                    consulta += ["--call-id","C03","--esperar-reclamo"]
                subprocess.run(consulta,check=True)
    print("OK. Una llamada nueva cambió el conteo de reclamos de 1 a 2. C03 aparece una vez.")
    print("Se probó el bloque de analítica con ejemplos; aún no intervino el backend.")

if __name__=="__main__":
    main()
