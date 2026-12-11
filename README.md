# Arq-Cloud · Procesamiento post-llamada

[Especificación y estado de las etapas](SPEC.md) · [Publicador DynamoDB](backend/README.md) · [Analítica](analitica/README.md) · [Integración analítica](analitica/docs/TRASPASO.md)

[Preparar la cuenta AWS sin desplegar](docs/PREPARAR-AWS.md)

## E2 · De una grabación a la consulta SQL en Ministack

El POST de API Gateway invoca Lambda, reserva la llamada en DynamoDB y entrega una URL temporal. El cliente hace PUT a S3 y la notificación de `raw/` llega a SQS. Tres funciones Lambda consumen las colas de ingesta, segmentos y cierre. FFmpeg detecta pausas y faster-whisper transcribe en CPU. El cierre clasifica y publica el resultado en DynamoDB. Un operador lanza el ETL por lotes y consulta el Parquet con SQLite. La identidad local fija es `empresa_a` hasta incorporar autenticación en E3. Usar solo audios sintéticos o propios sin datos personales.

### 1. Preparar el proyecto

Desde la raíz, con Python 3.11, FFmpeg en el PATH (probado con 8.1.2) y Terraform 1.5 o posterior de la rama 1.x. En macOS o Linux:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-ministack.txt -r backend/requirements-test.txt
python scripts/modelo.py
python scripts/local.py iniciar
```

En Windows PowerShell crear el entorno con `py -3.11 -m venv .venv` y activarlo con `.\.venv\Scripts\Activate.ps1`. Usar los mismos comandos de instalación e inicio. Si vienes de E1, activa la .venv ya creada, instala los requisitos actualizados y prepara el modelo antes de repetir plan y apply.

Mantener esa terminal abierta. El servidor escucha solo en `http://127.0.0.1:4567`. El servidor se inicia con `AUTH=true` para validar firmas de carga y sin acceso al daemon de Docker. El ejecutor local de Lambda usa Python de la propia instalación. Esta demo no necesita Docker activo, AWS CLI, claves reales ni la instalación de otro laboratorio. La instalación inicial requiere internet. El script de modelo descarga una revisión fija de Whisper Base multilingüe (~148 MiB), valida SHA-256 y reutiliza la copia local. Los handlers no descargan modelos ni envían audios a terceros.

### 2. Crear la infraestructura local

Activar la misma .venv en una segunda terminal desde la raíz y ejecutar:

```sh
python scripts/local.py verificar
python scripts/local.py init
python scripts/local.py validate
python scripts/local.py plan
python scripts/local.py apply
python scripts/local.py output
python scripts/local.py plan
```

El script empaqueta los handlers y el código del ETL en `infra/ministack/build/registro.zip` y ejecuta Terraform en `infra/ministack`. Revisar el plan y escribir `yes` en apply. Los nombres llevan el prefijo `h3-integrado`. El primer apply crea la tabla, dos buckets, tres colas con sus DLQ, API, cinco funciones Lambda, permisos y notificaciones. El segundo plan comprueba la estabilidad del despliegue. No usar las raíces de ensayo de analítica para gestionar estos recursos.

El cliente usa las salidas `api_url`, `audio_bucket`, `ingest_queue_url` y `source_table`. También se exponen `consulta_url`, `ingest_dlq_url` y `analytics_bucket`. La URL de acceso del host y la de Lambda coinciden con el ejecutor local. Si se cambia el puerto, pasar el mismo `--endpoint http://127.0.0.1:PUERTO` a todos los comandos.
El ZIP local utiliza el intérprete de la .venv del simulador, los pesos y el ejecutable de FFmpeg del host. La imagen Linux para ECR se prepara en E4.

### 3. Demostrar las cinco capas

En macOS, crear dos WAV con la voz sintética Paulina. El largo repite cinco veces el mismo reclamo de facturación. El primer comando también mide el tiempo en frío y caliente.

```sh
python scripts/ensayo_audio.py
python scripts/demo.py --audio infra/ministack/build/varios.wav --esperar-reclamo
```

En otros equipos usar un WAV propio de prueba en español con `python scripts/demo.py --audio ruta.wav`. Para B9 mantener `--esperar-reclamo` y usar un reclamo conocido. Formato admitido en esta etapa: WAV PCM de 16 bits, mono, 16 kHz, hasta 5 min y 20 MiB. Para convertir un archivo propio:

```sh
ffmpeg -i entrada.m4a -ac 1 -ar 16000 -c:a pcm_s16le llamada.wav
```

El comando muestra el conteo inicial, registra y carga el audio, espera el resultado mediante GET, publica el Parquet y muestra la consulta. Después reenvía un aviso equivalente a SQS, comprueba que no quede en vuelo ni en DLQ y vuelve a verificar GET y SQL. Debe aumentar en uno el número de llamadas y en uno el de reclamos, con un único ID vigente incluso tras la reentrega. Evitar cargas paralelas para la misma empresa y fecha. El bloqueo del comando solo coordina sesiones de esta copia local.

Para seguir una llamada ya registrada: `python scripts/demo.py --estado UUID`. El parámetro `--timeout` limita la espera en segundos. GET devuelve estado, versión, categoría, tema y frecuencias. La transcripción completa se conserva en el bucket privado bajo `processed/empresa_a/UUID/v1/resultado.json`. No exponer el contenido en logs.

**Cómo se unen los segmentos.** Cerca del límite se busca una pausa. Cada ventana incorpora hasta dos segundos anteriores y dos posteriores al intervalo central sin exceder 30 segundos. El manifiesto fija límites en muestras a 16 kHz. El cierre compara términos y posiciones de las palabras vecinas al corte, conserva las repeticiones reales y corrige pequeñas diferencias de tiempo entre ambos lados. El reconocimiento es aproximado y puede equivocarse.

### 4. Pruebas complementarias

```sh
python scripts/ingesta.py --verificar
python -m unittest discover -s tests/integracion -v
python -m unittest discover -s backend -p "test_*.py" -v
```

La primera orden genera un WAV en memoria, repite el registro para comprobar el ID, carga el archivo y compara bytes y metadatos. Inspecciona el evento con la API local de Ministack sin consumir mensajes o verifica el avance de la llamada si Lambda ya lo recibió. También intenta una sobrescritura, carga un objeto de prueba fuera de `raw/` para verificar el filtro y comprueba respuestas 400, 403, 409, 412, 413 y 415. Cada ejecución usa una clave de idempotencia nueva y deja datos en el simulador. Las otras dos órdenes comprueban el aislamiento del entorno y el backend con Moto.

Para una carga individual usar `python scripts/ingesta.py --audio ruta.wav`. La URL firmada dura 300 segundos. No compartirla ni guardar los logs completos del simulador. El registro valida metadatos. La función de segmentación valida el contenido y la duración al recibir la carga.

### 5. Terminar la sesión

Usar Ctrl+C en la terminal del servidor para detenerlo. La instancia de desarrollo usa memoria y Terraform conserva su estado local en disco. Tras reiniciar, repetir verificar, plan y apply para reconciliar el estado antes de cargar otro audio. No ejecutar un reset global ni compartir los archivos de estado. Esta demo no acredita IAM, Cognito, Glue ni ejecución en AWS real.
