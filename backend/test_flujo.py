import io
import json
import os
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote_plus, urlsplit
import wave

import boto3
from botocore.exceptions import ClientError
from moto import mock_aws

from analitica.src import etl
from backend.test_identidad import CONFIG, contexto
from backend import consulta, flujo, registro
from backend.resultados import ConflictoResultado, publicar_resultado


EMPRESA = "empresa_a"
FECHA = "2026-12-11"
BUCKET = "audio-local"
TABLA = "registro"
LOCAL = "http://localhost:4567"


def wav(frames, muestra=0):
    destino = io.BytesIO()
    with wave.open(destino, "wb") as archivo:
        archivo.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        archivo.writeframes(muestra.to_bytes(2, "little") * frames)
    return destino.getvalue()


def sqs(mensaje):
    return dict(Records=[dict(eventSource="aws:sqs", body=json.dumps(mensaje),
                              attributes={"ApproximateReceiveCount": "1"})])


@mock_aws
class FlujoTest(unittest.TestCase):
    def setUp(self):
        self.tabla = boto3.resource("dynamodb", region_name="us-east-1").create_table(
            TableName=TABLA,
            KeySchema=[{"AttributeName": "company_id", "KeyType": "HASH"},
                       {"AttributeName": "registro_id", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": campo, "AttributeType": "S"}
                                  for campo in ("company_id", "registro_id")],
            BillingMode="PAY_PER_REQUEST",
        )
        self.s3 = boto3.client("s3", region_name="us-east-1")
        self.s3.create_bucket(Bucket=BUCKET)
        self.dynamo = boto3.client("dynamodb", region_name="us-east-1")
        self.sqs = boto3.client("sqs", region_name="us-east-1")
        self.segmentos = self.sqs.create_queue(QueueName="segmentos")["QueueUrl"]
        self.cierres = self.sqs.create_queue(QueueName="cierre")["QueueUrl"]
        self.enterContext(patch.dict(os.environ, dict(
            TABLE_NAME=TABLA, AUDIO_BUCKET=BUCKET, **CONFIG, LOCAL_ENDPOINT=LOCAL,
            SEGMENTOS_URL=LOCAL + urlsplit(self.segmentos).path, CIERRE_URL=LOCAL + urlsplit(self.cierres).path,
        )))
        self.glue = Mock()
        clientes = dict(s3=self.s3, sqs=self.sqs, dynamodb=self.dynamo, glue=self.glue)
        self.enterContext(patch.object(registro, "cliente_local", side_effect=lambda s, _: clientes[s]))
        self.enterContext(patch.object(consulta, "cliente_local", side_effect=lambda s, _: clientes[s]))

    def reservar(self, datos, *, bytes_declarados=None, content_type="audio/wav"):
        cantidad = len(datos) if bytes_declarados is None else bytes_declarados
        control = registro.reservar(self.dynamo, TABLA, EMPRESA, BUCKET, "IDEMPOTENCIA#prueba",
                                    ("audio/wav", cantidad, FECHA, "huella"))
        self.call_id, clave = control["call_id"], control["audio_key"]
        objeto = self.s3.put_object(Bucket=BUCKET, Key=clave, Body=datos, ContentType=content_type)
        return dict(Records=[dict(eventSource="aws:s3", eventVersion="2.6", eventName="ObjectCreated:Put",
                                  s3=dict(s3SchemaVersion="1.0", bucket=dict(name=BUCKET),
                                          object=dict(key=quote_plus(clave), size=len(datos),
                                                      eTag=objeto["ETag"].strip('"'))))])

    def estado(self):
        return self.tabla.get_item(Key=dict(company_id=EMPRESA, registro_id=f"CONTROL#{self.call_id}"),
                                  ConsistentRead=True)["Item"]

    def mensajes(self, cola):
        recibidos = self.sqs.receive_message(QueueUrl=cola, MaxNumberOfMessages=10).get("Messages", [])
        for mensaje in recibidos:
            self.sqs.delete_message(QueueUrl=cola, ReceiptHandle=mensaje["ReceiptHandle"])
        return [json.loads(mensaje["Body"]) for mensaje in recibidos]

    def resultado(self, version=1):
        clave = f"processed/{EMPRESA}/{self.call_id}/v{version}/resultado.json"
        with self.s3.get_object(Bucket=BUCKET, Key=clave)["Body"] as cuerpo:
            return json.load(cuerpo)

    def filas(self):
        return [fila for fila in self.tabla.scan(ConsistentRead=True)["Items"] if fila["tipo"] == "llamada"]

    def vigentes(self):
        return etl.preparar(etl.leer_dynamo(self.tabla, EMPRESA, FECHA), EMPRESA, FECHA)

    def comenzar(self):
        datos = wav(8000)
        evento = self.reservar(datos)
        with patch.object(flujo.audio, "segmentar", return_value=[datos]):
            self.assertEqual(flujo.segmentacion(sqs(evento), None)["estado"], "TRANSCRIBING")
        return evento, self.mensajes(self.segmentos)[0]

    def transcribir(self, mensaje, texto):
        with patch.object(flujo.audio, "transcribir", return_value=texto):
            flujo.transcripcion(sqs(mensaje), None)
        return self.mensajes(self.cierres)[0]

    @patch.dict(os.environ, GLUE_JOB_NAME="demo-etl")
    def test_etl_automatico_duplicado(self):
        _, segmento = self.comenzar()
        evento = sqs(self.transcribir(segmento, "Me cobraron dos veces"))
        self.glue.start_job_run.return_value = {"JobRunId": "jr_1"}
        self.assertEqual(flujo.cierre(evento, None)["estado"], "COMPLETED")
        self.assertEqual(flujo.cierre(evento, None)["estado"], "DUPLICATE")
        self.glue.start_job_run.assert_called_once()
        args = self.glue.start_job_run.call_args.kwargs
        self.assertEqual(args["JobName"], "demo-etl")
        self.assertEqual(args["Arguments"]["--empresa"], EMPRESA)
        self.assertEqual(args["Arguments"]["--fecha"], FECHA)
        self.assertEqual(self.estado()["etl_job_run_id"], "jr_1")
        self.assertNotIn("etl_turno", self.estado())

    @patch.dict(os.environ, GLUE_JOB_NAME="demo-etl")
    def test_etl_ocupado_agrupa_cierres(self):
        _, segmento = self.comenzar()
        primero = sqs(self.transcribir(segmento, "Me cobraron dos veces"))
        ocupado = ClientError({"Error": {"Code": "ConcurrentRunsExceededException"}}, "StartJobRun")
        self.glue.start_job_run.side_effect = [ocupado, {"JobRunId": "jr_2"}]
        with self.assertRaisesRegex(flujo.ErrorFlujo, "ETL_OCUPADO"):
            flujo.cierre(primero, None)
        self.assertEqual(self.estado()["estado"], "COMPLETED")
        anterior = self.call_id
        self.tabla.delete_item(Key=dict(company_id=EMPRESA, registro_id="IDEMPOTENCIA#prueba"))
        _, segmento = self.comenzar()
        segundo = sqs(self.transcribir(segmento, "Necesito ayuda"))
        flujo.cierre(segundo, None)
        self.assertNotEqual(anterior, self.call_id)
        self.assertEqual(self.estado()["etl_job_run_id"], "jr_2")
        flujo.cierre(primero, None)
        self.call_id = anterior
        self.assertEqual(self.estado()["etl_job_run_id"], "jr_2")
        self.assertEqual(self.glue.start_job_run.call_count, 2)
        self.assertEqual(len(self.filas()), 2)

    @patch.dict(os.environ, GLUE_JOB_NAME="demo-etl")
    def test_etl_recupera_respuesta_perdida(self):
        _, segmento = self.comenzar()
        evento = sqs(self.transcribir(segmento, "Me cobraron dos veces"))
        self.glue.start_job_run.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            flujo.cierre(evento, None)
        with self.assertRaisesRegex(flujo.ErrorFlujo, "ETL_OCUPADO"):
            flujo.cierre(evento, None)
        args = self.glue.start_job_run.call_args.kwargs["Arguments"]
        self.glue.get_job_runs.return_value = {"JobRuns": [{"Id": "jr_3", "Arguments": args}]}
        with patch.object(flujo, "time", return_value=flujo.time() + 180):
            flujo.cierre(evento, None)
        self.glue.start_job_run.assert_called_once()
        self.assertEqual(self.estado()["etl_job_run_id"], "jr_3")

    def test_aviso_s3_sin_version_acepta_null(self):
        evento = self.reservar(wav(8000))["Records"][0]
        esperado = flujo.evento_s3(evento, BUCKET)
        evento["s3"]["object"]["versionId"] = None
        self.assertEqual(flujo.evento_s3(evento, BUCKET), esperado)
        evento["s3"]["object"]["versionId"] = ""
        with self.assertRaises(flujo.ErrorFlujo):
            flujo.evento_s3(evento, BUCKET)

    def test_b4_segmentos_fuera_de_orden_y_repetidos(self):
        fragmentos = [wav(480000, 1), wav(480000, 2), wav(8000, 3)]
        aviso = self.reservar(wav(968000, 4))
        with patch.object(flujo.audio, "segmentar", return_value=fragmentos):
            flujo.segmentacion(sqs(aviso), None)
        mensajes = {m["index"]: m for m in self.mensajes(self.segmentos)}
        self.assertEqual([(m["start_ms"], m["end_ms"]) for m in mensajes.values()],
                         [(0, 30000), (30000, 60000), (60000, 60500)])
        textos = {1: "Me", 2: "cobraron", 3: "dos veces"}

        def transcribir_fragmento(datos, antes=0, **_):
            with wave.open(io.BytesIO(datos), "rb") as archivo:
                archivo.setpos(antes)
                muestra = int.from_bytes(archivo.readframes(1), "little")
            return textos[muestra]

        with patch.object(flujo.audio, "transcribir", side_effect=transcribir_fragmento) as motor:
            for indice in (2, 0, 0, 1):
                flujo.transcripcion(sqs(mensajes[indice]), None)
                cierre = self.mensajes(self.cierres)[0]
                estado = flujo.cierre(sqs(cierre), None)["estado"]
                if indice != 1:
                    self.assertEqual(estado, "WAITING")
                    self.assertEqual(self.filas(), [])
                    self.assertNotIn("Contents", self.s3.list_objects_v2(Bucket=BUCKET, Prefix="processed/"))
            self.assertEqual(motor.call_count, 3)
        self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "DUPLICATE")
        self.assertEqual(len(self.filas()), 1)
        self.assertEqual(self.resultado()["texto"], "Me cobraron dos veces")
        self.assertEqual(self.resultado()["frecuencias"], {"cobraron dos veces": 1})
        self.assertEqual(self.resultado()["categoria"], "reclamo")
        self.assertEqual(self.resultado()["revision_catalogo"], "v1")

    def test_b5_reanuda_envio_interrumpido_de_segmentos(self):
        fragmentos = [wav(480000, 1), wav(4000, 2)]
        aviso = self.reservar(wav(484000))
        enviar = flujo.Flujo.enviar

        def interrumpir(servicios, mensaje):
            if mensaje["index"] == 1:
                raise RuntimeError("caída simulada antes de enviar")
            return enviar(servicios, mensaje)

        with patch.object(flujo.audio, "segmentar", return_value=fragmentos) as segmentar:
            with patch.object(flujo.Flujo, "enviar", new=interrumpir):
                with self.assertRaises(RuntimeError):
                    flujo.segmentacion(sqs(aviso), None)
            self.assertEqual([m["index"] for m in self.mensajes(self.segmentos)], [0])
            self.assertEqual(self.estado()["estado"], "TRANSCRIBING")
            flujo.segmentacion(sqs(aviso), None)
            segmentar.assert_called_once()
        self.assertEqual([m["index"] for m in self.mensajes(self.segmentos)], [1])
        self.assertEqual(self.estado()["version"], 1)

    def test_acepta_indice_10_tras_cortes_por_pausa(self):
        nucleo = wav(400000)
        fragmentos = [nucleo] * 11
        aviso = self.reservar(wav(400000 * len(fragmentos)))
        with patch.object(flujo.audio, "segmentar", return_value=fragmentos):
            flujo.segmentacion(sqs(aviso), None)
        mensajes = self.mensajes(self.segmentos) + self.mensajes(self.segmentos)
        segmento = next(mensaje for mensaje in mensajes if mensaje["index"] == 10)
        self.assertEqual((segmento["total"], segmento["start_ms"], segmento["end_ms"]), (11, 250000, 275000))
        cierre = self.transcribir(segmento, "Texto de cierre")
        self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "WAITING")

    def test_b5_reintenta_parcial_y_publicacion_sin_cambiar_version(self):
        aviso, segmento = self.comenzar()
        with patch.object(flujo.audio, "transcribir", return_value="Me cobraron doble") as transcribir:
            with patch.object(flujo.Flujo, "enviar", side_effect=RuntimeError("SQS interrumpido")):
                with self.assertRaises(RuntimeError):
                    flujo.transcripcion(sqs(segmento), None)
            self.assertEqual(self.mensajes(self.cierres), [])
            flujo.transcripcion(sqs(segmento), None)
            transcribir.assert_called_once()
        cierre = self.mensajes(self.cierres)[0]
        publicar = flujo.publicar_resultado

        def publicar_y_fallar(*args, **kwargs):
            publicar(*args, **kwargs)
            raise RuntimeError("caída simulada después de publicar")

        with patch.object(flujo, "publicar_resultado", side_effect=publicar_y_fallar):
            with self.assertRaises(RuntimeError):
                flujo.cierre(sqs(cierre), None)
        self.assertEqual(len(self.filas()), 1)
        self.assertEqual(self.estado()["estado"], "ANALYZING")
        self.assertNotIn("ultima_version_valida", self.estado())
        self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "COMPLETED")
        self.assertEqual(self.estado()["ultima_version_valida"], 1)
        self.assertEqual(len(self.filas()), 1)
        with self.assertLogs("backend.flujo", level="INFO") as salida:
            self.assertEqual(flujo.segmentacion(sqs(aviso), None)["estado"], "DUPLICATE")
        log = json.loads(salida.records[-1].getMessage())
        self.assertEqual((log["call_id"], log["estado"], log["intento"]), (self.call_id, "DUPLICATE", 1))
        self.assertEqual(self.mensajes(self.segmentos), [])

    def test_cierre_ocupado_y_recuperable_al_expirar(self):
        _, segmento = self.comenzar()
        cierre = self.transcribir(segmento, "Me cobraron doble")

        class ProcesoInterrumpido(BaseException):
            pass

        with patch.object(flujo, "time", return_value=1000):
            with patch.object(flujo, "publicar_resultado", side_effect=ProcesoInterrumpido):
                with self.assertRaises(ProcesoInterrumpido):
                    flujo.cierre(sqs(cierre), None)
            with self.assertRaisesRegex(flujo.ErrorFlujo, "CIERRE_OCUPADO"):
                flujo.cierre(sqs(cierre), None)
        self.assertEqual(self.filas(), [])
        self.assertEqual(self.resultado()["texto"], "Me cobraron doble")
        with patch.object(flujo, "time", return_value=1000 + flujo.CONCESION_SEGUNDOS):
            self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "COMPLETED")
        self.assertEqual(len(self.filas()), 1)

    def test_b6_v1_se_recupera_y_v2_fallida_deja_resultado_vigente(self):
        aviso, segmento = self.comenzar()
        with patch.object(flujo.audio, "transcribir", side_effect=RuntimeError("modelo no disponible")):
            with self.assertRaises(RuntimeError):
                flujo.transcripcion(sqs(segmento), None)
        self.assertEqual(self.estado()["estado"], "TRANSCRIBING")
        self.assertEqual(self.vigentes(), [])
        cierre = self.transcribir(segmento, "Me cobraron de más")
        flujo.cierre(sqs(cierre), None)

        reproceso = flujo.iniciar_reproceso(EMPRESA, self.call_id, version_vigente=1)
        self.assertEqual(flujo.iniciar_reproceso(EMPRESA, self.call_id, version_vigente=1), reproceso)
        with patch.object(flujo.audio, "segmentar", side_effect=flujo.audio.AudioInvalido("WAV_INVALIDO")):
            self.assertEqual(flujo.segmentacion(sqs(reproceso), None)["estado"], "FAILED")
        self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "STALE")
        self.assertEqual(flujo.segmentacion(sqs(aviso), None)["estado"], "STALE")
        api = consulta.handler(dict(httpMethod="GET", requestContext=contexto("consulta"), pathParameters=dict(call_id=self.call_id)), None)
        self.assertEqual(api["statusCode"], 200)
        self.assertEqual(json.loads(api["body"]), dict(call_id=self.call_id, version=2, estado="FAILED",
                         ultima_version_valida=1, categoria="reclamo", tema="facturación",
                         frecuencias={"cobraron de mas": 1}, motivo="WAV_INVALIDO"))
        self.assertEqual(etl.resumen(self.vigentes()), (1, 1, [self.call_id]))
        self.assertEqual(len(self.filas()), 1)

    def test_b7_reentrega_conflicto_y_version_superior(self):
        _, segmento = self.comenzar()
        cierre = self.transcribir(segmento, "Me cobraron dos veces")
        flujo.cierre(sqs(cierre), None)
        fila_v1 = self.resultado()
        argumentos = dict(empresa_autorizada=EMPRESA, call_id=self.call_id, fecha_llamada=FECHA, version=1)
        publicar_resultado(self.dynamo, TABLA, fila_v1, **argumentos)
        with self.assertRaises(ConflictoResultado):
            publicar_resultado(self.dynamo, TABLA, dict(fila_v1, categoria="consulta"), **argumentos)
        self.assertEqual(etl.resumen(self.vigentes()), (1, 1, [self.call_id]))

        reproceso = flujo.iniciar_reproceso(EMPRESA, self.call_id, version_vigente=1)
        with patch.object(flujo.audio, "segmentar", return_value=[wav(8000)]):
            flujo.segmentacion(sqs(reproceso), None)
        segmento_v2 = self.mensajes(self.segmentos)[0]
        cierre_v2 = self.transcribir(segmento_v2, "Consultar mi saldo")
        flujo.cierre(sqs(cierre_v2), None)
        self.assertEqual(flujo.cierre(sqs(cierre), None)["estado"], "STALE")
        self.assertEqual(flujo.cierre(sqs(cierre_v2), None)["estado"], "DUPLICATE")
        self.assertEqual({fila["version"] for fila in self.filas()}, {1, 2})
        self.assertEqual(etl.resumen(self.vigentes()), (1, 0, []))
        self.assertEqual(self.vigentes()[0]["version"], 2)
        self.assertEqual(self.estado()["ultima_version_valida"], 2)

    def test_b7_resultado_s3_contradictorio_de_distinto_tamano(self):
        _, segmento = self.comenzar()
        cierre = self.transcribir(segmento, "Me cobraron doble")
        clave = f"processed/{EMPRESA}/{self.call_id}/v1/resultado.json"
        previo = {"texto": "contenido contradictorio" * 100}
        self.s3.put_object(Bucket=BUCKET, Key=clave, Body=json.dumps(previo), ContentType="application/json")
        with self.assertLogs("backend.flujo", level="INFO") as salida:
            with self.assertRaises(ConflictoResultado):
                flujo.cierre(sqs(cierre), None)
        self.assertEqual(json.loads(salida.records[-1].getMessage())["codigo"], "CONFLICTO_RESULTADO")
        self.assertEqual(self.resultado(), previo)
        self.assertEqual(self.filas(), [])
        self.assertNotIn("ultima_version_valida", self.estado())

    def test_b8_wav_corrupto_o_duracion_excedida(self):
        for datos, motivo in ((b"No soy WAV", "WAV_INVALIDO"), (wav(4800001), "DURACION_EXCEDIDA")):
            with self.subTest(motivo=motivo):
                self.tabla.delete_item(Key=dict(company_id=EMPRESA, registro_id="IDEMPOTENCIA#prueba"))
                aviso = self.reservar(datos)
                self.assertEqual(flujo.segmentacion(sqs(aviso), None)["estado"], "FAILED")
                control = self.estado()
                self.assertEqual((control["estado"], control["motivo"]), ("FAILED", motivo))
                self.assertEqual(self.mensajes(self.segmentos), [])
                self.assertEqual(self.filas(), [])
                self.assertNotIn("Contents", self.s3.list_objects_v2(Bucket=BUCKET, Prefix="processed/"))

    def test_verifica_longitud_antes_de_descargar_o_decodificar(self):
        datos = wav(8000)
        aviso = self.reservar(datos, bytes_declarados=len(datos) + 1)
        with patch.object(self.s3, "get_object") as descargar, patch.object(flujo.audio, "segmentar") as segmentar:
            self.assertEqual(flujo.segmentacion(sqs(aviso), None)["estado"], "FAILED")
            descargar.assert_not_called()
            segmentar.assert_not_called()
        self.assertEqual(self.estado()["motivo"], "LONGITUD_INVALIDA")

    def test_eventos_con_huella_o_referencia_falsa_no_contaminan_la_reserva(self):
        datos = wav(8000)
        aviso = self.reservar(datos)
        falso = json.loads(json.dumps(aviso))
        falso["Records"][0]["s3"]["object"]["eTag"] = "0" * 32
        with self.assertRaises(ClientError):
            flujo.segmentacion(sqs(falso), None)
        self.assertEqual(self.estado()["estado"], "AWAITING_UPLOAD")
        test_event = dict(Event="s3:TestEvent", Service="Amazon S3", Bucket=BUCKET)
        self.assertEqual(flujo.segmentacion(sqs(test_event), None)["estado"], "TEST_EVENT")
        with patch.object(flujo.audio, "segmentar", return_value=[datos]):
            flujo.segmentacion(sqs(aviso), None)
        segmento = self.mensajes(self.segmentos)[0]
        for cambio in (dict(schema_version=2), dict(key="raw/otro.wav"), dict(index=True), dict(end_ms=2000)):
            with self.subTest(cambio=cambio), patch.object(flujo.audio, "transcribir") as transcribir:
                with self.assertRaises(flujo.ErrorFlujo):
                    flujo.transcripcion(sqs(dict(segmento, **cambio)), None)
                transcribir.assert_not_called()
        self.assertEqual(self.mensajes(self.cierres), [])

    def iniciar_remoto(self):
        self.enterContext(patch.dict(os.environ, TRANSCRIPTION_PROVIDER="transcribe",
                                     SEGMENTOS_URL=self.segmentos, CIERRE_URL=self.cierres))
        os.environ.pop("LOCAL_ENDPOINT")
        self.motor = Mock()
        clientes = dict(s3=self.s3, dynamodb=self.dynamo, sqs=self.sqs, transcribe=self.motor)
        self.enterContext(patch.object(registro, "cliente_rol", side_effect=clientes.__getitem__))
        with patch.object(flujo.audio, "segmentar", side_effect=AssertionError):
            flujo.segmentacion(sqs(self.reservar(wav(32*16000))), None)
        mensaje, = self.mensajes(self.segmentos)
        self.assertEqual(mensaje["event"], "INICIAR")
        self.assertEqual(mensaje["end_ms"], 32000)
        self.assertEqual(mensaje["key"], registro.clave_audio(EMPRESA, self.call_id))
        self.assertEqual(self.s3.list_objects_v2(Bucket=BUCKET, Prefix="segments/")["KeyCount"], 0)
        return mensaje

    def test_transcribe_una_cola_verificar_y_cerrar(self):
        mensaje = self.iniciar_remoto()
        motor = self.motor

        def iniciar(**job):
            self.job = job
            return {"TranscriptionJob": dict(job, TranscriptionJobStatus="IN_PROGRESS")}
        motor.start_transcription_job.side_effect = iniciar
        with patch.object(self.sqs, "send_message") as enviar:
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "WAITING")
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "DUPLICATE")
            enviar.assert_called_once()
            aviso = enviar.call_args.kwargs
            self.assertEqual(aviso["QueueUrl"], os.environ["SEGMENTOS_URL"])
            self.assertEqual(aviso["DelaySeconds"], 30)
            siguiente = json.loads(aviso["MessageBody"])
            self.assertEqual(siguiente, dict(mensaje, event="VERIFICAR", paso=1))
            for paso in (0, True, 10, 11, "1"):
                with self.assertRaises(flujo.ErrorFlujo):
                    flujo.transcripcion(sqs(dict(siguiente, paso=paso)), None)
        self.assertEqual(self.mensajes(self.cierres), [])
        motor.get_transcription_job.return_value = {
            "TranscriptionJob": dict(self.job, TranscriptionJobStatus="COMPLETED")}
        salida = dict(jobName=self.job["TranscriptionJobName"], status="COMPLETED",
                      results=dict(transcripts=[dict(transcript="Me cobraron dos veces.")]))
        self.s3.put_object(Bucket=BUCKET, Key=self.job["OutputKey"], Body=json.dumps(salida).encode())
        for _ in range(2):
            flujo.transcripcion(sqs(siguiente), None)
        motor.start_transcription_job.assert_called_once()
        motor.get_transcription_job.assert_called_once()
        for aviso in self.mensajes(self.cierres):
            flujo.cierre(sqs(aviso), None)
        self.assertEqual(self.resultado()["categoria"], "reclamo")
        self.assertEqual(len(self.filas()), 1)

    def test_transcribe_fallo_sin_publicacion(self):
        mensaje = self.iniciar_remoto()
        with patch.object(flujo.transcribe, "trabajo", return_value="FAILED"):
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "FAILED")
        self.assertEqual(self.estado()["motivo"], "TRANSCRIBE_FAILED")
        self.assertEqual(self.mensajes(self.cierres), [])
        self.assertEqual(self.filas(), [])

    def test_transcribe_limite_sin_bucle(self):
        mensaje = self.iniciar_remoto()
        with patch.object(flujo.transcribe, "trabajo", return_value="QUEUED"), \
                patch.object(self.sqs, "send_message") as enviar:
            for paso, espera in enumerate(flujo.transcribe.ESPERAS, 1):
                flujo.transcripcion(sqs(mensaje), None)
                aviso = enviar.call_args.kwargs
                self.assertEqual(aviso["DelaySeconds"], espera)
                mensaje = json.loads(aviso["MessageBody"])
                self.assertEqual(mensaje["paso"], paso)
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "FAILED")
            self.assertEqual(enviar.call_count, len(flujo.transcribe.ESPERAS))
        self.assertEqual(self.estado()["motivo"], "TRANSCRIBE_TIMEOUT")
        self.assertEqual(self.filas(), [])

    def test_transcribe_recupera_envio_interrumpido(self):
        mensaje = self.iniciar_remoto()
        with patch.object(flujo.transcribe, "trabajo", return_value="IN_PROGRESS") as iniciar, \
                patch.object(self.sqs, "send_message", side_effect=[TimeoutError(), {}]) as enviar:
            with self.assertRaises(TimeoutError):
                flujo.transcripcion(sqs(mensaje), None)
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "WAITING")
            iniciar.assert_called_once()
            self.assertEqual(enviar.call_args_list[0], enviar.call_args_list[1])
            self.assertEqual(flujo.transcripcion(sqs(mensaje), None)["estado"], "DUPLICATE")
            self.assertEqual(enviar.call_count, 2)

    def test_transcribe_decision_terminal_no_retrocede(self):
        mensaje = self.iniciar_remoto()
        llamada = flujo.identidad(mensaje)
        servicios = flujo.Flujo("CIERRE_URL")
        previo = servicios.leer(llamada, llamada.segmento(0))
        salida = llamada.objeto("transcribe", "resultado.json")
        nombre = flujo.transcribe.nombre_trabajo(BUCKET, salida)
        datos = dict(jobName=nombre, status="COMPLETED", results=dict(transcripts=[dict(transcript="Hola")]))
        self.s3.put_object(Bucket=BUCKET, Key=salida, Body=json.dumps(datos).encode())
        with patch.object(flujo.transcribe, "trabajo", side_effect=["COMPLETED", "IN_PROGRESS"]):
            self.assertEqual(flujo.avanzar_transcribe(servicios, llamada, previo, mensaje, 0, {}),
                             (None, "Hola"))
            # Otro consumidor había recibido la misma versión antes de terminar el primero.
            previo["limite"] = 0
            self.assertEqual(flujo.avanzar_transcribe(servicios, llamada, previo, mensaje, 0, {}),
                             ("DUPLICATE", None))
        self.assertEqual(self.estado()["estado"], "TRANSCRIBING")
        flujo.transcripcion(sqs(mensaje), None)
        flujo.cierre(sqs(self.mensajes(self.cierres)[0]), None)
        self.assertEqual(self.estado()["estado"], "COMPLETED")

    def test_transcribe_conflicto_recupera_solo_el_trabajo_propio(self):
        mensaje = self.iniciar_remoto()
        salida = flujo.identidad(mensaje).objeto("transcribe", "resultado.json")
        nombre = flujo.transcribe.nombre_trabajo(BUCKET, salida)
        self.motor.start_transcription_job.side_effect = ClientError(
            dict(Error=dict(Code="ConflictException")), "StartTranscriptionJob")
        job = dict(TranscriptionJobName=nombre, LanguageCode="es-US", TranscriptionJobStatus="COMPLETED",
                   Media=dict(MediaFileUri="s3://otro/otro.wav"))
        self.motor.get_transcription_job.return_value = {"TranscriptionJob": job}
        with self.assertRaises(flujo.transcribe.TrabajoInvalido):
            flujo.transcripcion(sqs(mensaje), None)
        job["Media"]["MediaFileUri"] = f"s3://{BUCKET}/{mensaje['key']}"
        self.s3.put_object(Bucket=BUCKET, Key=salida, Body=b'{"jobName":"otro"}')
        with self.assertRaises(flujo.transcribe.TrabajoInvalido):
            flujo.transcripcion(sqs(mensaje), None)
        self.motor.get_transcription_job.assert_called_with(TranscriptionJobName=nombre)
        self.assertEqual(self.mensajes(self.cierres), [])


if __name__ == "__main__":
    unittest.main()
