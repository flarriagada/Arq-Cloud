"""Consumidores SQS y estado durable del procesamiento de llamadas."""

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import io
import json
import logging
import os
import re
from time import monotonic, time
from urllib.parse import unquote_plus, urlsplit
from uuid import UUID, uuid4
import wave

from botocore.exceptions import ClientError

from backend import audio, registro, reglas
from backend.resultados import ConflictoResultado, publicar_resultado


SCHEMA = 1
SEGMENTING = "SEGMENTING"
TRANSCRIBING = "TRANSCRIBING"
ANALYZING = "ANALYZING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
ETAPAS_TERMINALES = {COMPLETED, FAILED}
LISTO = "segment.ready"
TRANSCRITO = "segment.completed"
REPROCESO = "call.reprocess"
CONCESION_SEGUNDOS = 60
MAX_PARCIAL = 2 * 1024 * 1024
LOG = logging.getLogger(__name__)
LOG.setLevel(logging.INFO)


class ErrorFlujo(ValueError):
    """Código seguro de diagnóstico. La excepción deja disponible el reintento SQS."""


@dataclass(frozen=True)
class Llamada:
    empresa: str
    call_id: str
    version: int

    def __post_init__(self):
        if (not isinstance(self.empresa, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.empresa)
                or type(self.version) is not int or not 1 <= self.version <= 9223372036854775807):
            raise ErrorFlujo("IDENTIDAD_INVALIDA")
        try:
            if str(UUID(self.call_id)) != self.call_id:
                raise ValueError
        except (TypeError, ValueError, AttributeError):
            raise ErrorFlujo("IDENTIDAD_INVALIDA") from None

    @property
    def control(self):
        return f"CONTROL#{self.call_id}"

    @property
    def intento(self):
        return f"INTENTO#{self.call_id}#v{self.version}"

    def segmento(self, indice):
        return f"SEG#{self.call_id}#v{self.version}#{indice}"

    def objeto(self, prefijo, archivo):
        return f"{prefijo}/{self.empresa}/{self.call_id}/v{self.version}/{archivo}"

    def identidad(self):
        return dict(schema_version=SCHEMA, company_id=self.empresa, call_id=self.call_id,
                    version=self.version)


def cuerpo_json(objeto):
    return json.dumps(objeto, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def leer_json(bruto, codigo):
    try:
        objeto = json.loads(bruto, object_pairs_hook=registro.objeto_json)
    except (TypeError, ValueError, RecursionError):
        raise ErrorFlujo(codigo) from None
    if not isinstance(objeto, dict):
        raise ErrorFlujo(codigo)
    return objeto


class Flujo:
    def __init__(self, cola=None):
        local = registro.endpoint("LOCAL_ENDPOINT", registro.HOSTS_LAMBDA)
        self.tabla = os.environ["TABLE_NAME"]
        self.bucket = os.environ["AUDIO_BUCKET"]
        if not self.tabla or not self.bucket:
            raise ErrorFlujo("CONFIGURACION_INVALIDA")
        if cola:
            url = os.environ[cola]
            destino = urlsplit(url)
            if (re.search(r"[\x00-\x20\x7f\\]", url) or destino.scheme not in {"http", "https"}
                    or destino.hostname not in registro.HOSTS_LAMBDA or destino.port == 0
                    or destino.username is not None or destino.password is not None
                    or destino.query or destino.fragment or not destino.path.strip("/")):
                raise ErrorFlujo("CONFIGURACION_COLA_INVALIDA")
            self.cola = local + destino.path
            self.sqs = registro.cliente_local("sqs", local)
        self.dynamo = registro.cliente_local("dynamodb", local)
        self.s3 = registro.cliente_local("s3", local)

    def leer(self, llamada, sk):
        return registro.leer(self.dynamo, self.tabla, llamada.empresa, sk)

    def control(self, llamada):
        control = self.leer(llamada, llamada.control)
        if (not control or control.get("tipo") != "control" or control.get("call_id") != llamada.call_id
                or control.get("audio_bucket") != self.bucket
                or control.get("audio_key") != registro.clave_audio(llamada.empresa, llamada.call_id)):
            raise ErrorFlujo("RESERVA_INVALIDA")
        if control["version"] < llamada.version:
            raise ErrorFlujo("VERSION_NO_RESERVADA")
        return control

    def crear(self, llamada, sk, campos):
        item = dict(company_id=llamada.empresa, registro_id=sk, **campos)
        try:
            self.dynamo.put_item(TableName=self.tabla, Item=registro.atributos(item),
                                 ConditionExpression="attribute_not_exists(company_id)")
        except self.dynamo.exceptions.ConditionalCheckFailedException:
            return self.leer(llamada, sk)
        return item

    def actualizar(self, llamada, sk, cambios, esperado, *, ausentes=(), quitar=()):
        nombres, valores = {}, {}

        def campo(nombre):
            alias = f"#n{len(nombres)}"
            nombres[alias] = nombre
            return alias

        def valor(dato):
            alias = f":v{len(valores)}"
            valores[alias] = dato
            return alias

        actualizacion = "SET " + ", ".join(f"{campo(k)} = {valor(v)}" for k, v in cambios.items())
        if quitar:
            actualizacion += " REMOVE " + ", ".join(campo(k) for k in quitar)
        condiciones = [f"{campo(k)} = {valor(v)}" for k, v in esperado.items()]
        condiciones.extend(f"attribute_not_exists({campo(k)})" for k in ausentes)
        try:
            self.dynamo.update_item(
                TableName=self.tabla, Key=registro.atributos(dict(company_id=llamada.empresa, registro_id=sk)),
                UpdateExpression=actualizacion, ConditionExpression=" AND ".join(condiciones),
                ExpressionAttributeNames=nombres, ExpressionAttributeValues=registro.atributos(valores),
            )
        except self.dynamo.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def estado(self, llamada, anterior, nuevo, **campos):
        return self.actualizar(llamada, llamada.control, dict(estado=nuevo, **campos),
                               dict(version=llamada.version, estado=anterior))

    def obtener(self, clave, maximo, *, opcional=False, **opciones):
        try:
            respuesta = self.s3.get_object(Bucket=self.bucket, Key=clave, **opciones)
        except ClientError as error:
            if opcional and error.response["Error"]["Code"] in {"NoSuchKey", "404"}:
                return None
            raise
        with closing(respuesta["Body"]) as cuerpo:
            longitud = respuesta["ContentLength"]
            if longitud > maximo:
                raise ErrorFlujo("OBJETO_DEMASIADO_GRANDE")
            datos = cuerpo.read(maximo + 1)
            if len(datos) != longitud:
                raise ErrorFlujo("LONGITUD_OBJETO_INCONSISTENTE")
        return datos

    def guardar(self, clave, datos, content_type):
        try:
            self.s3.put_object(Bucket=self.bucket, Key=clave, Body=datos, ContentType=content_type,
                               IfNoneMatch="*")
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"PreconditionFailed", "412"}:
                raise
            previo = self.s3.head_object(Bucket=self.bucket, Key=clave)
            if previo["ContentLength"] != len(datos) or self.obtener(clave, len(datos)) != datos:
                raise ConflictoResultado("Contenido contradictorio para el objeto inmutable de la versión.") from None

    def enviar(self, mensaje):
        self.sqs.send_message(QueueUrl=self.cola, MessageBody=cuerpo_json(mensaje).decode("utf-8"))


def identidad(mensaje):
    if type(mensaje.get("schema_version")) is not int or mensaje["schema_version"] != SCHEMA:
        raise ErrorFlujo("ESQUEMA_DESCONOCIDO")
    return Llamada(mensaje.get("company_id"), mensaje.get("call_id"), mensaje.get("version"))


def evento_s3(aviso, bucket):
    try:
        s3 = aviso["s3"]
        if (aviso["eventSource"] != "aws:s3" or not aviso["eventName"].startswith("ObjectCreated:")
                or not re.fullmatch(r"2\.[0-9]+", aviso["eventVersion"])
                or s3["s3SchemaVersion"] != "1.0" or s3["bucket"]["name"] != bucket):
            raise ValueError
        objeto = s3["object"]
        clave = unquote_plus(objeto["key"], errors="strict")
        prefijo = re.fullmatch(r"raw/([^/]+)/([^/]+)/original\.wav", clave)
        etag, longitud = objeto["eTag"], objeto["size"]
        if (not prefijo or not re.fullmatch(r"[0-9a-fA-F]{32}(-[0-9]+)?", etag)
                or type(longitud) is not int or longitud < 0):
            raise ValueError
        huella = dict(etag=etag, bytes=longitud)
        if "versionId" in objeto:
            ver = objeto["versionId"]
            if not isinstance(ver, str) or not re.fullmatch(r"[!-~]{1,1024}", ver):
                raise ValueError
            huella["version_id"] = ver
        return Llamada(prefijo[1], prefijo[2], 1), huella
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ErrorFlujo("EVENTO_S3_INVALIDO") from None


def mensaje_segmento(llamada, manifiesto, indice, evento):
    fragmento = manifiesto[indice]
    clave = fragmento["key"] if evento == LISTO else llamada.objeto("partials", f"{indice}.json")
    return dict(llamada.identidad(), event=evento, index=indice, total=len(manifiesto), key=clave,
                start_ms=int(fragmento["start_ms"]), end_ms=int(fragmento["end_ms"]))


def metadatos_original(flujo, control, objeto):
    opciones = {"IfMatch": f'"{objeto["etag"]}"'}
    if "version_id" in objeto:
        opciones["VersionId"] = objeto["version_id"]
    clave = control["audio_key"]
    meta = flujo.s3.head_object(Bucket=flujo.bucket, Key=clave, **opciones)
    if (meta["ETag"].strip('"') != objeto["etag"] or meta["ContentLength"] != objeto["bytes"]
            or ("version_id" in objeto and meta.get("VersionId") != objeto["version_id"])):
        raise ErrorFlujo("HUELLA_AUDIO_INCONSISTENTE")
    return meta, opciones


def obtener_original(flujo, control, metadatos):
    meta, opciones = metadatos or metadatos_original(flujo, control, control["objeto"])
    cantidad = meta["ContentLength"]
    if not 0 < cantidad <= registro.MAX_BYTES or cantidad != control["bytes"]:
        raise audio.AudioInvalido("LONGITUD_INVALIDA")
    if meta["ContentType"] != control["content_type"] or meta["ContentType"] != "audio/wav":
        raise audio.AudioInvalido("TIPO_AUDIO_INVALIDO")
    datos = flujo.obtener(control["audio_key"], cantidad, **opciones)
    if len(datos) != cantidad:
        raise ErrorFlujo("LONGITUD_AUDIO_INCONSISTENTE")
    return datos


def describir_fragmentos(llamada, fragmentos, ventanas):
    manifiesto, inicio = [], 0
    for indice, datos in enumerate(fragmentos):
        with wave.open(io.BytesIO(datos), "rb") as wav:
            frames = wav.getnframes()
            if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, 16000, 2):
                raise ErrorFlujo("SEGMENTO_INVALIDO")
        fin = inicio + frames
        if not 0 < frames <= 480000 or fin > 4800000:
            raise ErrorFlujo("SEGMENTO_INVALIDO")
        ampliado, antes, despues = ventanas[indice]
        manifiesto.append(dict(inicio=inicio, fin=fin, antes=antes, despues=despues, key=llamada.objeto("segments", f"{indice}.wav"),
                               start_ms=inicio // 16, end_ms=(fin + 15) // 16 if indice == len(fragmentos)-1 else fin // 16,
                               sha256=sha256(ampliado).hexdigest()))
        inicio = fin
    if not manifiesto:
        raise ErrorFlujo("MANIFIESTO_VACIO")
    return manifiesto


def preparar(flujo, llamada, control, huella, log):
    if control["version"] != llamada.version:
        return "STALE"
    metadatos = None
    if control["estado"] == registro.PENDIENTE:
        metadatos = metadatos_original(flujo, control, huella)
        flujo.estado(llamada, registro.PENDIENTE, SEGMENTING, objeto=huella)
        control = flujo.control(llamada)
    if control["version"] != llamada.version:
        return "STALE"
    if control.get("objeto") != huella:
        raise ErrorFlujo("HUELLA_AUDIO_CONTRADICTORIA")
    if control["estado"] not in {SEGMENTING, TRANSCRIBING}:
        return "DUPLICATE"

    intento = flujo.leer(llamada, llamada.intento)
    if intento is None:
        intento = flujo.crear(llamada, llamada.intento, dict(tipo="intento", call_id=llamada.call_id,
                              version=llamada.version, fecha=control["fecha"], objeto=huella,
                              modelo=audio.MODELO, revision_catalogo=reglas.revision(llamada.empresa)))
    manifiesto = intento.get("manifiesto")
    if manifiesto is None:
        try:
            fragmentos = audio.segmentar(obtener_original(flujo, control, metadatos))
        except audio.AudioInvalido as error:
            if flujo.estado(llamada, SEGMENTING, FAILED, motivo=error.codigo):
                log["codigo"] = error.codigo
            return FAILED
        ventanas = list(audio.con_contexto(fragmentos))
        manifiesto = describir_fragmentos(llamada, fragmentos, ventanas)
        for fragmento, (datos, _, _) in zip(manifiesto, ventanas):
            flujo.guardar(fragmento["key"], datos, "audio/wav")
        if not flujo.actualizar(llamada, llamada.intento, dict(manifiesto=manifiesto), dict(tipo="intento"),
                                  ausentes=("manifiesto",)):
            if flujo.leer(llamada, llamada.intento).get("manifiesto") != manifiesto:
                raise ErrorFlujo("MANIFIESTO_CONTRADICTORIO")
    if not flujo.estado(llamada, SEGMENTING, TRANSCRIBING):
        actual = flujo.control(llamada)
        if actual["version"] != llamada.version or actual["estado"] != TRANSCRIBING:
            return "DUPLICATE"
    for indice in range(len(manifiesto)):
        sk = llamada.segmento(indice)
        segmento = flujo.crear(llamada, sk, dict(tipo="segmento", call_id=llamada.call_id,
                               version=llamada.version, index=indice, fecha=control["fecha"]))
        if not segmento.get("enviado"):
            flujo.enviar(mensaje_segmento(llamada, manifiesto, indice, LISTO))
            flujo.actualizar(llamada, sk, dict(enviado=True), dict(tipo="segmento"))
    return TRANSCRIBING


def procesar_ingesta(flujo, mensaje, log):
    if mensaje.get("Event") == "s3:TestEvent" and mensaje.get("Service") == "Amazon S3" and mensaje.get("Bucket") == flujo.bucket:
        return "TEST_EVENT"
    if mensaje.get("event") == REPROCESO:
        llamada = identidad(mensaje)
        log.update(call_id=llamada.call_id, version=llamada.version)
        if llamada.version < 2 or mensaje != dict(llamada.identidad(), event=REPROCESO):
            raise ErrorFlujo("REPROCESO_INVALIDO")
        control = flujo.control(llamada)
        return preparar(flujo, llamada, control, control["objeto"], log)
    avisos = mensaje.get("Records")
    if not isinstance(avisos, list) or not avisos:
        raise ErrorFlujo("EVENTO_S3_INVALIDO")
    estado = None
    for aviso in avisos:
        llamada, huella = evento_s3(aviso, flujo.bucket)
        log.update(call_id=llamada.call_id, version=llamada.version)
        estado = preparar(flujo, llamada, flujo.control(llamada), huella, log)
    return estado


def iniciar_reproceso(empresa, call_id, *, version_vigente):
    """Reserva un intento en backend y devuelve el cuerpo que el operador envía a ingesta."""
    vigente = Llamada(empresa, call_id, version_vigente)
    nueva = Llamada(empresa, call_id, version_vigente + 1)
    flujo = Flujo()
    control = flujo.control(vigente)
    if control["version"] == vigente.version and control.get("ultima_version_valida"):
        if control["estado"] in ETAPAS_TERMINALES:
            flujo.actualizar(vigente, vigente.control, dict(version=nueva.version, estado=registro.PENDIENTE),
                             dict(version=vigente.version, estado=control["estado"]),
                             quitar=("motivo", "concesion_id", "concesion_hasta"))
            control = flujo.control(vigente)
    if control["version"] != nueva.version or not control.get("ultima_version_valida"):
        raise ErrorFlujo("REPROCESO_NO_DISPONIBLE")
    return dict(nueva.identidad(), event=REPROCESO)


def contexto_segmento(flujo, mensaje, evento, log):
    llamada = identidad(mensaje)
    indice = mensaje.get("index")
    if type(indice) is not int or indice < 0 or mensaje.get("event") != evento:
        raise ErrorFlujo("REFERENCIA_SEGMENTO_INVALIDA")
    log.update(call_id=llamada.call_id, version=llamada.version, indice=indice)
    control = flujo.control(llamada)
    if control["version"] != llamada.version:
        return llamada, control, None
    intento = flujo.leer(llamada, llamada.intento)
    manifiesto = intento.get("manifiesto", []) if intento else []
    if (not isinstance(manifiesto, list) or indice >= len(manifiesto)
            or any(type(mensaje.get(campo)) is not int for campo in ("start_ms", "end_ms", "total"))
            or mensaje != mensaje_segmento(llamada, manifiesto, indice, evento)):
        raise ErrorFlujo("REFERENCIA_SEGMENTO_INVALIDA")
    return llamada, control, intento


def verificar_parcial(bruto, mensaje, modelo):
    parcial = leer_json(bruto, "PARCIAL_INVALIDO")
    texto = parcial.get("texto")
    marcas = parcial.get("palabras", [])
    if not isinstance(marcas, list) or any(
            not isinstance(m, list) or len(m) != 2 or type(m[0]) is not int or not isinstance(m[1], str)
            for m in marcas):
        raise ErrorFlujo("MARCAS_INVALIDAS")
    campos = {"palabras": marcas} if "palabras" in parcial else {}
    if not isinstance(texto, str) or bruto != cuerpo_json(dict(mensaje, modelo=modelo, texto=texto, **campos)):
        raise ErrorFlujo("PARCIAL_INCONSISTENTE")
    return dict(parcial, palabras=marcas)


def procesar_segmento(flujo, mensaje, log):
    llamada, control, intento = contexto_segmento(flujo, mensaje, LISTO, log)
    if intento is None:
        return "STALE"
    if control["estado"] in ETAPAS_TERMINALES:
        return "DUPLICATE"
    if control["estado"] not in {TRANSCRIBING, ANALYZING}:
        raise ErrorFlujo("ESTADO_SEGMENTO_INVALIDO")
    indice = mensaje["index"]
    sk = llamada.segmento(indice)
    segmento = flujo.leer(llamada, sk)
    if not segmento or segmento.get("tipo") != "segmento":
        raise ErrorFlujo("SEGMENTO_NO_RESERVADO")
    manifiesto, modelo = intento["manifiesto"], intento["modelo"]
    siguiente = mensaje_segmento(llamada, manifiesto, indice, TRANSCRITO)
    clave = siguiente["key"]
    bruto = flujo.obtener(clave, MAX_PARCIAL, opcional="parcial_sha256" not in segmento)
    if bruto is None:
        if modelo != audio.MODELO:
            raise ErrorFlujo("MODELO_INCOMPATIBLE")
        datos = flujo.obtener(mensaje["key"], registro.MAX_BYTES)
        if sha256(datos).hexdigest() != manifiesto[indice]["sha256"]:
            raise ErrorFlujo("SEGMENTO_INCONSISTENTE")
        palabras = []
        texto = audio.transcribir(datos, palabras=palabras, antes=int(manifiesto[indice]["antes"]),
                                  despues=int(manifiesto[indice]["despues"]))
        if not isinstance(texto, str):
            raise ErrorFlujo("TRANSCRIPCION_INVALIDA")
        bruto = cuerpo_json(dict(siguiente, modelo=modelo, texto=texto, palabras=palabras))
        if len(bruto) > MAX_PARCIAL:
            raise ErrorFlujo("PARCIAL_DEMASIADO_GRANDE")
        flujo.guardar(clave, bruto, "application/json")
    verificar_parcial(bruto, siguiente, modelo)
    huella = sha256(bruto).hexdigest()
    if "parcial_sha256" not in segmento:
        if not flujo.actualizar(llamada, sk, dict(parcial_sha256=huella), dict(tipo="segmento"),
                                  ausentes=("parcial_sha256",)):
            segmento = flujo.leer(llamada, sk)
        else:
            segmento["parcial_sha256"] = huella
    if segmento.get("parcial_sha256") != huella:
        raise ConflictoResultado("Parcial contradictorio para la versión e índice reservados.")
    flujo.enviar(siguiente)
    return "TRANSCRIBED"


def tomar_concesion(flujo, llamada, control):
    token, ahora = uuid4().hex, int(time())
    estado = control["estado"]
    esperado = dict(version=llamada.version, estado=estado)
    if estado == ANALYZING:
        if control["concesion_hasta"] > ahora:
            raise ErrorFlujo("CIERRE_OCUPADO")
        esperado.update(concesion_id=control["concesion_id"], concesion_hasta=control["concesion_hasta"])
    if not flujo.actualizar(llamada, llamada.control,
                           dict(estado=ANALYZING, concesion_id=token, concesion_hasta=ahora + CONCESION_SEGUNDOS),
                           esperado):
        raise ErrorFlujo("CIERRE_OCUPADO")
    return token


def procesar_cierre(flujo, mensaje, log):
    llamada, control, intento = contexto_segmento(flujo, mensaje, TRANSCRITO, log)
    if intento is None:
        return "STALE"
    if control["estado"] in ETAPAS_TERMINALES:
        return "DUPLICATE"
    if control["estado"] not in {TRANSCRIBING, ANALYZING}:
        raise ErrorFlujo("ESTADO_CIERRE_INVALIDO")
    manifiesto = intento["manifiesto"]
    parciales = [flujo.leer(llamada, llamada.segmento(i)) for i in range(len(manifiesto))]
    if any(not fila or fila.get("tipo") != "segmento" or not fila.get("parcial_sha256") for fila in parciales):
        return "WAITING"
    token = tomar_concesion(flujo, llamada, control)
    esperado = dict(version=llamada.version, estado=ANALYZING, concesion_id=token)
    try:
        partes = []
        for indice, fila in enumerate(parciales):
            parcial = mensaje_segmento(llamada, manifiesto, indice, TRANSCRITO)
            bruto = flujo.obtener(parcial["key"], MAX_PARCIAL)
            if sha256(bruto).hexdigest() != fila["parcial_sha256"]:
                raise ConflictoResultado("El objeto parcial no coincide con la huella persistida.")
            datos = verificar_parcial(bruto, parcial, intento["modelo"])
            entrada = manifiesto[indice]
            datos.update(inicio=int(entrada.get("inicio", 16*entrada["start_ms"])),
                         fin=int(entrada.get("fin", 16*entrada["end_ms"])))
            partes.append(datos)
        texto = audio.recomponer(partes)
        revision = intento["revision_catalogo"]
        clasificacion = reglas.clasificar(texto, llamada.empresa, revision)
        resultado = dict(llamada.identidad(), estado=COMPLETED, fecha=control["fecha"], texto=texto,
                         modelo=intento["modelo"], revision_catalogo=revision, **clasificacion)
        bruto = cuerpo_json(resultado)
        flujo.guardar(llamada.objeto("processed", "resultado.json"), bruto, "application/json")
        publicar_resultado(flujo.dynamo, flujo.tabla, resultado, empresa_autorizada=llamada.empresa,
                           call_id=llamada.call_id, fecha_llamada=control["fecha"], version=llamada.version)
        cambios = dict(estado=COMPLETED, ultima_version_valida=llamada.version)
        if not flujo.actualizar(llamada, llamada.control, cambios, esperado,
                                  quitar=("concesion_id", "concesion_hasta")):
            raise ErrorFlujo("CONCESION_PERDIDA")
    except Exception:
        # Un error normal libera la concesión. Si el proceso muere, expira por tiempo.
        try:
            flujo.actualizar(llamada, llamada.control, dict(concesion_hasta=0), esperado)
        except ClientError:
            LOG.warning("No fue posible liberar la concesión del cierre; expirará automáticamente.")
        raise
    return COMPLETED


def despachar(evento, etapa, procesar, cola=None):
    inicio = monotonic()
    log = dict(etapa=etapa, estado="ERROR")
    try:
        registros = evento.get("Records")
        if (not isinstance(registros, list) or len(registros) != 1 or not isinstance(registros[0], dict)
                or registros[0].get("eventSource") != "aws:sqs"):
            raise ErrorFlujo("EVENTO_SQS_INVALIDO")
        sqs = registros[0]
        intento = (sqs.get("attributes") or {}).get("ApproximateReceiveCount", "1")
        if isinstance(intento, str) and re.fullmatch(r"[0-9]{1,9}", intento):
            log["intento"] = int(intento)
        mensaje = leer_json(sqs.get("body"), "CUERPO_SQS_INVALIDO")
        log["estado"] = procesar(Flujo(cola), mensaje, log)
        return dict(estado=log["estado"])
    except Exception as error:
        if isinstance(error, ErrorFlujo):
            log["codigo"] = str(error)
        elif isinstance(error, ConflictoResultado):
            log["codigo"] = "CONFLICTO_RESULTADO"
        else:
            log["codigo"] = type(error).__name__
        raise
    finally:
        log["duracion_ms"] = round((monotonic() - inicio) * 1000)
        LOG.info(json.dumps(log))


def segmentacion(event, context):
    return despachar(event, "segmentacion", procesar_ingesta, "SEGMENTOS_URL")


def transcripcion(event, context):
    return despachar(event, "transcripcion", procesar_segmento, "CIERRE_URL")


def cierre(event, context):
    return despachar(event, "cierre", procesar_cierre)
