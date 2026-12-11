"""C1 y C2. Ensayo de autorización Cognito y particiones con dos WAV de silencio."""
import argparse
import os
import sys
from uuid import uuid4

import demo
import ingesta as api
from local import entorno, verificar


def ensayo(endpoint):
    origen = api.origen_url(api.destino(endpoint))
    verificar(endpoint)
    recursos = api.salidas_terraform(("consulta_url", "analytics_bucket"))
    url = recursos["api_url"]
    plantilla = recursos["consulta_url"]
    fecha = "2025-01-15"
    audio = api.cargar_audio(None)
    meta = dict(content_type=api.WAV, bytes=len(audio), fecha_llamada=fecha)
    carga = {empresa: api.token_carga(endpoint, origen, recursos, empresa) for empresa in api.EMPRESAS}

    def consulta(token, ident):
        return api.peticion(origen, plantilla.replace("{call_id}", ident), "GET",
                            cabeceras=api.autorizacion(token), max_json=65536)

    def denegado(respuesta, descripcion):
        codigo, datos = respuesta
        api.comprobar(codigo in (401, 403) and "upload_url" not in datos and "call_id" not in datos,
                      f"Falló {descripcion} (HTTP {codigo}).")

    with api.supervisor(endpoint, origen, recursos, "empresa_a") as a, \
            api.supervisor(endpoint, origen, recursos, "empresa_b") as b:
        lectura = dict(empresa_a=a, empresa_b=b)
        prefijo, firma = a.rsplit(".", 1)
        alterado = prefijo + "." + ("B" if firma[0] == "A" else "A") + firma[1:]
        ausente = str(uuid4())
        denegado(consulta(None, ausente), "GET anónimo")
        denegado(consulta(alterado, ausente), "firma alterada")
        denegado(consulta(carga["empresa_a"], ausente), "GET con cliente de carga")
        denegado(api.registrar(origen, url, uuid4().hex, meta, None), "POST anónimo")
        denegado(api.registrar(origen, url, uuid4().hex, meta, a), "POST con supervisor")

        # Token válido del mismo pool y grupo, emitido para otro cliente.
        with api.cognito(endpoint, origen) as sdk:
            pool = recursos["pool_id"]
            ajeno = sdk.create_user_pool_client(
                UserPoolId=pool, ClientName="ensayo-" + uuid4().hex, GenerateSecret=False,
                ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
            )["UserPoolClient"]["ClientId"]
            try:
                with api.supervisor(endpoint, origen, dict(recursos, lectura_client_id=ajeno), "empresa_a") as otro:
                    denegado(consulta(otro, ausente), "cliente no autorizado")
            finally:
                sdk.delete_user_pool_client(UserPoolId=pool, ClientId=ajeno)
        print("C1. Rechazados token ausente, firma alterada, cliente ajeno y roles cruzados.", flush=True)

        api.verificar_rechazo(origen, url, uuid4().hex, dict(meta, company_id="empresa_b"),
                              400, "empresa en cuerpo", carga["empresa_a"])
        clave = uuid4().hex
        ids = {}
        for empresa in api.EMPRESAS:
            codigo, datos = api.registrar(origen, url, clave, meta, carga[empresa])
            bucket = recursos["audio_bucket"]
            ident, propietario, ruta, firma_url, cabeceras = api.reserva(codigo, datos, origen, bucket, len(audio))
            api.comprobar(propietario == empresa and ident not in ids.values(), "Reserva de otra empresa.")
            ids[empresa] = ident
            api.subir_audio(origen, firma_url, audio, cabeceras, ident, bucket, ruta)
            demo.seguimiento(origen, plantilla, ident, 90, lectura[empresa])
        for empresa, otra in (("empresa_a", "empresa_b"), ("empresa_b", "empresa_a")):
            extraña = consulta(lectura[empresa], ids[otra])
            api.comprobar(extraña[0] == 404 and extraña == consulta(lectura[empresa], ausente),
                          "Una consulta cruzada revela información.")
            # Solo el operador local realiza este contraste administrativo.
            api.comprobar(demo.contar(endpoint, recursos, empresa, fecha, ids[empresa])[2] == 1
                          and demo.contar(endpoint, recursos, empresa, fecha, ids[otra])[2] == 0,
                          "La partición no aísla los resultados.")
        print("C2. Misma clave, dos reservas. GET cruzado 404 indistinguible y particiones aisladas.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:4567")
    args = parser.parse_args()
    limpio = entorno()
    os.environ.clear()
    os.environ.update(limpio)
    try:
        ensayo(args.endpoint)
    except (api.ErrorIngesta, RuntimeError, ValueError, OSError) as exc:
        sys.exit(f"Ensayo de identidad interrumpido: {exc}")
