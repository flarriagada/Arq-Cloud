"""Publicación transaccional de resultados completos; no transcribe ni autentica."""
from datetime import date, datetime, timezone
from hashlib import sha256

from analitica.src.etl import COMPLETOS, PENDIENTES, fila_valida, revisar_particion


class ConflictoResultado(ValueError):
    """La identidad o una versión ya publicada no coinciden con la entrega."""


def fecha_utc(valor):
    """Acepta día UTC o timestamp con zona; nunca supone la zona del servidor."""
    if isinstance(valor, str):
        if len(valor) == 10:
            return date.fromisoformat(valor).isoformat()
        valor = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    if not isinstance(valor, datetime) or valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError("La fecha con hora debe incluir su zona horaria.")
    return valor.astimezone(timezone.utc).date().isoformat()


def normalizar(resultado, *, empresa_autorizada, call_id, fecha_llamada, version):
    """Identidad y versión vienen del backend, no del cuerpo enviado por el usuario."""
    fecha = fecha_utc(fecha_llamada)
    revisar_particion(empresa_autorizada, fecha)
    if not isinstance(call_id, str) or not call_id.strip() or call_id != call_id.strip():
        raise ValueError("call_id debe ser un identificador estable no vacío, sin espacios exteriores.")
    if not isinstance(resultado, dict):
        raise ValueError("El resultado debe ser un objeto.")
    for campo in ("company_id", "tenant_id"):
        if campo in resultado and resultado[campo] != empresa_autorizada:
            raise ValueError("La empresa del resultado no coincide con la identidad autorizada.")
    if "call_id" in resultado and resultado["call_id"] != call_id:
        raise ValueError("El identificador del resultado no coincide con la llamada.")
    if "fecha" in resultado and fecha_utc(resultado["fecha"]) != fecha:
        raise ValueError("La fecha del resultado no coincide con la llamada.")
    if "version" in resultado and (isinstance(resultado["version"], bool) or resultado["version"] != version):
        raise ValueError("La versión del resultado no coincide con la asignada.")
    if resultado.get("tipo", "llamada") != "llamada":
        raise ValueError("Solo se publican resúmenes completos de llamada.")
    estado = resultado.get("estado", "")
    if not isinstance(estado, str):
        raise ValueError("Estado inválido.")
    estado = estado.strip().lower()
    if estado in PENDIENTES:
        return None
    if estado not in COMPLETOS:
        raise ValueError("Se requiere un estado COMPLETED o completada.")
    categoria = resultado.get("categoria", resultado.get("category"))
    if "categoria" in resultado and "category" in resultado:
        if not isinstance(categoria, str) or not isinstance(resultado["category"], str) or categoria.strip().lower() != resultado["category"].strip().lower():
            raise ValueError("categoria y category se contradicen.")
    tema = resultado.get("tema")
    if tema is None or (isinstance(tema, str) and not tema.strip()):
        tema = "Tema no identificado"
    fila = fila_valida(dict(call_id=call_id, version=version, categoria=categoria, tema=tema))
    return dict(tipo="llamada", company_id=empresa_autorizada, fecha=fecha,
                estado="COMPLETED", **fila)


def publicar_resultado(cliente, tabla, resultado, *, empresa_autorizada, call_id,
                       fecha_llamada, version):
    """Usa un cliente boto3 de bajo nivel y una tabla company_id/registro_id (String).

    Devuelve la fila publicada, o None para pendientes/fallos. Los reintentos deben
    reutilizar la versión asignada por el backend. No calcula versiones al recibir.
    """
    from boto3.dynamodb.types import TypeSerializer
    from botocore.exceptions import ClientError

    fila = normalizar(resultado, empresa_autorizada=empresa_autorizada,
                      call_id=call_id, fecha_llamada=fecha_llamada, version=version)
    if fila is None:
        return None
    identificador = sha256(call_id.encode("utf-8")).hexdigest()
    # El prefijo con # no es un company_id válido, por lo que no colisiona con empresas.
    identidad = dict(company_id="IDENTIDAD#" + identificador, registro_id="IDENTIDAD",
                     tipo="identidad_llamada", call_id=call_id,
                     empresa=empresa_autorizada, fecha=fila["fecha"])
    fila["registro_id"] = "LLAMADA#{}#v{}".format(identificador, fila["version"])
    serializador = TypeSerializer()

    def atributos(obj):
        return {k: serializador.serialize(v) for k, v in obj.items()}

    def put_inmutable(item, permitir_nuevo=True):
        campos = [k for k in item if k not in {"company_id", "registro_id"}]
        nombres = {"#pk": "company_id"}
        valores = {}
        iguales = []
        for i, campo in enumerate(campos):
            nombres[f"#a{i}"] = campo
            valores[f":v{i}"] = item[campo]
            iguales.append(f"#a{i} = :v{i}")
        condicion = "(" + " AND ".join(iguales) + ")"
        if permitir_nuevo:
            condicion = "attribute_not_exists(#pk) OR " + condicion
        else:
            condicion = "attribute_exists(#pk) AND " + condicion
        return {"Put": dict(TableName=tabla, Item=atributos(item),
                            ConditionExpression=condicion,
                            ExpressionAttributeNames=nombres,
                            ExpressionAttributeValues=atributos(valores))}

    try:
        cliente.transact_write_items(TransactItems=[
            put_inmutable(identidad, permitir_nuevo=fila["version"] == 1),
            put_inmutable(fila),
        ])
    except ClientError as exc:
        razones = exc.response.get("CancellationReasons", [])
        if exc.response["Error"]["Code"] == "TransactionCanceledException" and any(
                r.get("Code") == "ConditionalCheckFailed" for r in razones):
            raise ConflictoResultado(
                "Identidad/fecha inmutable, primera versión distinta de 1 o contenido "
                "contradictorio para una versión publicada.") from exc
        # Permisos, throttling, conflictos transitorios y fallos del servicio no son éxito.
        raise
    return fila
