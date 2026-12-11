"""Autorización de claims ya verificados por el autorizador Cognito de API Gateway REST."""
import json
import os
import re
import time


class AccesoDenegado(Exception):
    def __init__(self, estado=401):
        self.estado = estado
        super().__init__("Acceso denegado.")


def empresa_autorizada(evento, operacion):
    # Solo Gateway puede invocar estas funciones. Nunca interpretar el JWT sin
    # firma ni usar datos del cuerpo, query o cabeceras como fuente de identidad.
    pool = os.environ["POOL_ID"]
    region = os.getenv("AWS_REGION", "us-east-1")
    cargas = json.loads(os.environ["CARGA_CLIENT_IDS"])
    lectura = os.environ["LECTURA_CLIENT_ID"]
    if (not pool or not lectura or not isinstance(cargas, dict) or not cargas
            or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", empresa)
                   or not isinstance(cliente, str) or not cliente for empresa, cliente in cargas.items())
            or len(set(cargas.values())) != len(cargas) or lectura in cargas.values()):
        raise ValueError("Configuración de identidades inválida.")

    try:
        claims = evento["requestContext"]["authorizer"]["claims"]
        if (claims["iss"] != f"https://cognito-idp.{region}.amazonaws.com/{pool}"
                or claims["token_use"] != "access" or not claims["sub"]
                or not int(claims["iat"]) <= time.time() < int(claims["exp"])
                or int(claims.get("nbf", 0)) > time.time()):
            raise AccesoDenegado()
        cliente = claims["client_id"]
        if cliente not in cargas.values() and cliente != lectura:
            raise AccesoDenegado()
        scopes = claims["scope"].split()
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise AccesoDenegado() from None

    if operacion == "carga" and "llamadas/carga" in scopes and claims["sub"] == cliente:
        for empresa, autorizado in cargas.items():
            if cliente == autorizado:
                return empresa
    if operacion == "consulta" and cliente == lectura and "aws.cognito.signin.user.admin" in scopes:
        # Gateway REST convierte la lista de grupos a texto. Una identidad con
        # grupos de varias empresas es ambigua y se rechaza.
        grupos = claims.get("cognito:groups")
        for empresa in cargas:
            for rol in ("supervisor", "analista"):
                grupo = f"{rol}_{empresa}"
                if grupos in (grupo, f"[{grupo}]", [grupo]):
                    return empresa
    raise AccesoDenegado(403)
