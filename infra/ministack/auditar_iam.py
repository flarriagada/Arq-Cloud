"""Contrasta las políticas instaladas con SimulatePrincipalPolicy de Ministack."""
import argparse

import boto3
from botocore.config import Config


def auditar(puerto, prefijo):
    if not 1 <= puerto <= 65535:
        raise ValueError("Puerto local inválido")
    iam = boto3.client(
        "iam", endpoint_url=f"http://127.0.0.1:{puerto}", region_name="us-east-1",
        aws_access_key_id="test", aws_secret_access_key="test",
        config=Config(proxies={}, retries={"max_attempts": 0}),
    )
    # Un ARN por petición, para verificar cada decisión de recurso por separado.
    permisos = {
        "registro": {"raw": {"s3:PutObject"}},
        "segmentacion": {"raw": {"s3:GetObject"}, "segments": {"s3:GetObject", "s3:PutObject"}},
        "transcripcion": {"segments": {"s3:GetObject"}, "partials": {"s3:GetObject", "s3:PutObject"}},
        "cierre": {"partials": {"s3:GetObject"}, "processed": {"s3:GetObject", "s3:PutObject"}},
        "consulta": {"processed": {"s3:GetObject"}},
    }
    acciones = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    for nombre, permitidos in permisos.items():
        arn = iam.get_role(RoleName=f"{prefijo}-{nombre}")["Role"]["Arn"]
        denegados = 0
        for carpeta in ("raw", "segments", "partials", "processed", "transcribe"):
            recurso = f"arn:aws:s3:::{prefijo}-audio/{carpeta}/prueba"
            respuesta = iam.simulate_principal_policy(
                PolicySourceArn=arn, ResourceArns=[recurso], ActionNames=acciones)
            decisiones = {x["EvalActionName"]: x["EvalDecision"]
                          for x in respuesta["EvaluationResults"]}
            for accion in acciones:
                valor = decisiones.get(accion)
                debe_permitir = accion in permitidos.get(carpeta, set())
                if valor not in {"allowed", "explicitDeny", "implicitDeny"} or (valor == "allowed") != debe_permitir:
                    raise RuntimeError(f"Decisión inesperada para {nombre} {carpeta}/ {accion}: {valor}")
                denegados += int(not debe_permitir)
        print(f"{nombre}: {denegados} denegaciones simuladas de 15 decisiones S3")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--puerto", type=int, default=4567)
    parser.add_argument("--prefijo", default="h3-integrado")
    args = parser.parse_args()
    auditar(args.puerto, args.prefijo)
