"""Preparación sin cuenta y operación explícita de la raíz Terraform de E4."""
import argparse
from hashlib import sha256
import json
import os
import re
import subprocess
import sys

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.session import Session

if __package__:
    from .paquete_aws import ROOT, BUILD, INFRA, ZIP, construir
else:
    from paquete_aws import ROOT, BUILD, INFRA, ZIP, construir

REGION = "us-east-2"
SDK = Config(ignore_configured_endpoint_urls=True)
OPERACIONES = ("identidad", "plan", "aplicar", "inventario", "vaciar", "plan-destruir", "destruir")


def exigir(condicion, motivo):
    if not condicion:
        raise ValueError(motivo)


def validar(cuenta, prefijo):
    exigir(re.fullmatch(r"[0-9]{12}", cuenta) and cuenta not in ("000000000000", "123456789012"),
           "Indica la cuenta real de 12 dígitos.")
    exigir(re.fullmatch(r"[a-z][a-z0-9-]{1,33}[a-z0-9]", prefijo)
           and not re.search("aws|amazon|cognito", prefijo) and prefijo != "h3-integrado",
           "Prefijo inválido o reservado.")


def entorno(perfil=None):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("TF_", "AWS_", "MINISTACK_", "LOCALSTACK_"))}
    env.update(CHECKPOINT_DISABLE="1", AWS_EC2_METADATA_DISABLED="true",
               AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true", TF_WORKSPACE="default")
    if perfil:
        env.update(AWS_PROFILE=perfil, AWS_REGION=REGION, AWS_DEFAULT_REGION=REGION)
    else:
        env.update(AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull)
    return env


def identificar(cuenta, perfil):
    exigir(re.fullmatch(r"[a-zA-Z0-9_.-]+", perfil), "Nombre de perfil inválido.")
    exigir(not any(k.startswith(("AWS_ENDPOINT_URL", "MINISTACK_", "LOCALSTACK_")) or
                   k in {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                         "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "AWS_WEB_IDENTITY_TOKEN_FILE",
                         "AWS_ROLE_ARN", "AWS_DATA_PATH"} for k in os.environ),
           "Abre una sesión limpia, sin claves exportadas ni endpoints personalizados.")
    sesion = Session(profile=perfil)
    config = sesion.get_scoped_config()
    exigir(config.get("region") == REGION and not ({"endpoint_url", "services"} & config.keys()),
           "El perfil debe usar us-east-2 sin endpoints personalizados.")
    cred = sesion.get_credentials()
    exigir(cred and cred.token and cred.access_key not in ("test", "testing", "dummy", "ministack"),
           "Usa un perfil de credenciales temporales reales.")
    sts = sesion.create_client("sts", region_name=REGION, config=SDK)
    identidad = sts.get_caller_identity()
    exigir(identidad["Account"] == cuenta and not identidad["Arn"].endswith(":root"),
           "Cuenta inesperada o sesión root.")
    print(f"Cuenta terminada en {cuenta[-4:]} verificada en {REGION}.", flush=True)
    return sesion


def terraform(env, *args, leer=False):
    resultado = subprocess.run(["terraform", *args], cwd=INFRA, env=env, check=True,
                               stdout=subprocess.PIPE if leer else None)
    if leer:
        return json.loads(resultado.stdout)


def preparar():
    construir()
    env = entorno()
    cache = ROOT / "infra/ministack/.terraform/providers"
    exigir(cache.is_dir(), "Falta el proveedor local. Inicializa primero la raíz de Ministack.")
    terraform(env, "init", "-backend=false", "-input=false", "-lockfile=readonly", f"-plugin-dir={cache}")
    terraform(env, "fmt", "-check", "-recursive")
    terraform(env, "validate")
    terraform(env, "test")
    print(f"Preparación local completa. ZIP de {ZIP.stat().st_size} bytes. Sin sesión AWS.")


def recursos(modulo):
    yield from modulo.get("resources", [])
    for hijo in modulo.get("child_modules", []):
        yield from recursos(hijo)


def estado(env, objetivo, obligatorio=False):
    if not (INFRA / "terraform.tfstate").exists():
        exigir(not obligatorio, "Falta el estado local de E4.")
        return {}
    valores = terraform(env, "show", "-json", leer=True).get("values", {})
    salidas = {k: v["value"] for k, v in valores.get("outputs", {}).items()}
    activos = {r["address"]: r["values"] for r in recursos(valores.get("root_module", {}))
               if r.get("mode") == "managed"}
    if not activos and not salidas:
        exigir(not obligatorio, "Estado vacío.")
        return {}
    exigir(all(k not in salidas or salidas[k] == v for k, v in objetivo.items()),
           "Estado de otra cuenta, región o prefijo. No se puede reutilizar.")
    if not objetivo.keys() <= salidas.keys():
        # Un apply interrumpido puede dejar recursos sin outputs. La identidad
        # se registra antes de aplicar y debe coincidir en cualquier reanudación.
        marca = BUILD / "objetivo.json"
        exigir(marca.is_file() and json.loads(marca.read_text()) == objetivo,
               "Estado parcial sin identidad corroborada. Revisar antes de continuar.")
    datos = dict(objetivo)
    for campo, direccion, sufijo in (
        ("audio_bucket", "module.llamadas.aws_s3_bucket.audio", "audio"),
        ("analytics_bucket", "module.analitica.aws_s3_bucket.analitica", "analitica"),
    ):
        if direccion in activos:
            nombre = objetivo["prefijo"] + "-" + sufijo
            exigir(activos[direccion].get("id") == nombre and salidas.get(campo, nombre) == nombre,
                   "Bucket inesperado en el estado.")
            datos[campo] = nombre
    return datos


def firma(objeto):
    return sha256(json.dumps(objeto, sort_keys=True).encode()).hexdigest()[:16]


def huella_plan(plan, objetivo, destruir):
    datos = {"objetivo": objetivo, "destruir": destruir,
             "plan": sha256(plan.read_bytes()).hexdigest()}
    if not destruir:
        for ruta in (ZIP, ROOT / "analitica/src/etl.py"):
            datos[ruta.name] = sha256(ruta.read_bytes()).hexdigest()
    return firma(datos)


def validar_plan(documento, objetivo, destruir):
    valores = {k: d["value"] for k, d in documento["variables"].items()}
    exigir(all(valores.get(k) == v for k, v in objetivo.items()), "Plan de otro entorno.")
    exigir(valores.get("lambda_zip") == "build/handlers.zip", "ZIP inesperado.")
    for cambio in documento.get("resource_changes", []):
        acciones = cambio["change"]["actions"]
        if destruir:
            exigir(acciones in (["delete"], ["no-op"], ["read"]), "El plan de cierre no es de destrucción.")
        else:
            exigir("delete" not in acciones, "El plan eliminaría o reemplazaría recursos. Revisar por separado.")


def operar(args):
    objetivo = dict(cuenta=args.cuenta, prefijo=args.prefijo, region=REGION)
    validar(args.cuenta, args.prefijo)
    sesion = identificar(args.cuenta, args.perfil)
    if args.accion == "identidad":
        return
    env = entorno(args.perfil)
    exigir(not any(INFRA.glob("*.tfvars*")), "Retira los archivos tfvars de infra/aws.")
    destruir = args.accion in ("plan-destruir", "destruir")
    datos = estado(env, objetivo, obligatorio=destruir or args.accion in ("inventario", "vaciar"))
    if args.accion in ("inventario", "vaciar", "destruir"):
        if __package__:
            from .limpieza_aws import gestionar
        else:
            from limpieza_aws import gestionar
        gestionar(sesion, datos, args.accion, getattr(args, "confirmar", None))
        if not destruir:
            return
    plan = BUILD / ("cierre.tfplan" if destruir else "alta.tfplan")
    aplicar = args.accion in ("aplicar", "destruir")
    if not aplicar:
        if not destruir:
            construir()
        BUILD.mkdir(exist_ok=True)
        opciones = ["-destroy"] if destruir else []
        terraform(env, "plan", "-input=false", *opciones, f"-out={plan}",
                  *(f"-var={k}={v}" for k, v in objetivo.items()))
    validar_plan(terraform(env, "show", "-json", str(plan), leer=True), objetivo, destruir)
    codigo = huella_plan(plan, objetivo, destruir)
    if aplicar:
        exigir(args.confirmar == codigo, "Falta la huella del plan revisado o cambió un artefacto.")
        (BUILD / "objetivo.json").write_text(json.dumps(objetivo))
        terraform(env, "apply", "-input=false", str(plan))
    else:
        print(f"Revisa el plan antes de continuar. Huella {codigo}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    comandos = parser.add_subparsers(dest="accion", required=True)
    comandos.add_parser("preparar", help="ZIP, init offline, validate y pruebas con proveedor simulado")
    for accion in OPERACIONES:
        p = comandos.add_parser(accion)
        p.add_argument("--cuenta", required=True)
        p.add_argument("--prefijo", required=True)
        p.add_argument("--perfil", default="arq-terraform")
        if accion in ("aplicar", "vaciar", "destruir"):
            p.add_argument("--confirmar", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if args.accion == "preparar":
        preparar()
    else:
        operar(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, BotoCoreError, ClientError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else f"E4 interrumpida ({type(exc).__name__}).")
