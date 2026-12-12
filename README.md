# Arq-Cloud · Procesamiento post-llamada

La plataforma recibe grabaciones de call centers, las transcribe y clasifica por empresa. Cada llamada se puede consultar por su identificador. Los resultados se agrupan por empresa y fecha para calcular indicadores de atención.

[Especificación y estado de las etapas](SPEC.md) · [Publicador DynamoDB](backend/README.md) · [Consultas analíticas](analitica/operacion/README.md)

[Despliegue AWS](scripts/aws_e4.py) · [Demo en AWS](scripts/demo_aws.py) · [QuickSight](infra/quicksight/README.md)

## Estructura del proyecto

```text
Arq-Cloud/
├── backend/                 Funciones Lambda, autorización y reglas por empresa
│   ├── registro.py          Registra la llamada y genera el enlace de carga
│   ├── flujo.py             Coordina las etapas de procesamiento mediante SQS
│   ├── audio.py             Valida el WAV y ejecuta Whisper en local
│   ├── transcribe.py        Gestiona la transcripción en AWS
│   ├── reglas.py            Clasifica el texto y cuenta expresiones del catálogo
│   ├── resultados.py        Publica resultados en DynamoDB
│   └── consulta.py          Devuelve el estado y el resultado de una llamada
├── analitica/               Prepara y consulta los resultados de las llamadas
│   ├── src/etl.py           Selecciona la versión vigente y genera Parquet
│   ├── sql/resumen.sql      Cuenta llamadas y reclamos por empresa y día
│   ├── operacion/           Ejecuta consultas con SQLite o Athena
│   ├── infra/               Módulo Terraform de analítica y despliegues aislados
│   ├── ejemplos/            Datos ficticios para comparar el antes y el después
│   └── ensayo/              Prepara datos para pruebas de analítica
├── infra/                   Infraestructura del servicio completo en Terraform
│   ├── ministack/           Despliegue local en el emulador
│   ├── aws/                 Despliegue en AWS, región de Ohio
│   ├── modulos/llamadas/    Recursos compartidos por ambos entornos
│   └── quicksight/          Tablero privado conectado a Athena
├── scripts/                 Preparación, demostración y recuperación del servicio
│   ├── local.py             Inicia Ministack y ejecuta Terraform local
│   ├── demo.py              Procesa un audio y comprueba la reentrega en local
│   ├── aws_e4.py            Prepara y despliega la infraestructura de AWS
│   └── demo_aws.py          Sigue la llamada hasta Glue y verifica el resultado en Athena
├── muestras/                Audio público de 60 segundos y su atribución
├── tests/integracion/       Pruebas del flujo local
├── requirements-ministack.txt
├── requirements-aws.txt
└── SPEC.md                  Contratos y criterios de aceptación por etapa
```

Para desplegar el servicio completo, usa `infra/ministack/` o `infra/aws/`. Ambos entornos reutilizan el módulo de llamadas y el módulo de `analitica/infra/modulo/`.

## E4A · Preparación sin acceso a la cuenta

En el entorno del proyecto con Terraform 1.9 o superior de la rama 1.x y el proveedor obtenido por `python scripts/local.py init`, ejecutar desde la raíz lo siguiente.

```sh
python -m pip install -r requirements-aws.txt
python scripts/aws_e4.py preparar
```

Este comando comprueba el ZIP y los planes simulados de la [raíz integrada](infra/aws/main.tf). El despliegue real requiere una cuenta y un presupuesto aprobados.

En AWS, la Lambda de cierre inicia Glue al completar una llamada. El resumen se puede consultar antes de que termine la publicación en Parquet.

## E3 · Llamadas autenticadas en Ministack

[Ensayo local](scripts/ensayo_e3.py) · [Permisos IAM](infra/IAM.md) · [Recuperación](scripts/recuperacion.py)

Para repetir C1–C4 con el entorno local actualizado y el reclamo sintético preparado, ejecutar `python scripts/ensayo_e3.py`. Si vienes de E2, repetir plan y apply antes del ensayo para incorporar Cognito y los nuevos handlers. C5 se realiza con un servidor y estado nuevos según el guion.

El POST de API Gateway invoca Lambda, reserva la llamada en DynamoDB y entrega una URL temporal. El cliente hace PUT a S3 y la notificación de `raw/` llega a SQS. Tres funciones Lambda consumen las colas de ingesta, segmentos y cierre. FFmpeg detecta pausas y faster-whisper transcribe en CPU. El cierre clasifica y publica el resultado en DynamoDB. Un operador lanza el ETL por lotes y consulta el Parquet con SQLite. Cognito y API Gateway validan el acceso. Cada empresa usa su propio cliente de carga y sus supervisores solo pueden leer resultados de esa empresa. Los comandos de demo admiten `--empresa empresa_b` y usan `empresa_a` por defecto. Usar la muestra pública incluida o audios sintéticos o propios sin datos personales.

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

El script empaqueta los handlers y el código del ETL en `infra/ministack/build/registro.zip` y ejecuta Terraform en `infra/ministack`. Revisar el plan y escribir `yes` en apply. Los nombres llevan el prefijo `h3-integrado`. El primer apply crea la tabla, dos buckets, tres colas con sus DLQ, API, cinco funciones Lambda, Cognito, autorizador, permisos y notificaciones. El segundo plan comprueba la estabilidad del despliegue. No usar las raíces de ensayo de analítica para gestionar estos recursos.

El cliente usa las salidas `api_url`, `audio_bucket`, `ingest_queue_url` y `source_table`. También se exponen `consulta_url`, `ingest_dlq_url` y `analytics_bucket`. La URL de acceso del host y la de Lambda coinciden con el ejecutor local. Si se cambia el puerto, pasar el mismo `--endpoint http://127.0.0.1:PUERTO` a todos los comandos.
El ZIP local utiliza el intérprete de la .venv del simulador, los pesos y el ejecutable de FFmpeg del host. El módulo común también admite Amazon Transcribe en E4 con una sola cola para iniciar y verificar cada trabajo.

### 3. Demostrar las cinco capas

**Opción con audio real incluido en Git.** En cualquier sistema, con el entorno local listo, procesar este [fragmento de 60 segundos de AxonData](muestras/README.md) bajo licencia CC BY-NC 4.0.

```sh
python scripts/demo.py --audio muestras/llamada-60s.wav
```

Verificar una llamada nueva y una sola fila para su ID tras la reentrega. El minuto trata del envío de un comprobante y puede quedar sin clasificar. Para demostrar un reclamo positivo se usa el ejemplo siguiente.

**Opción con reclamo sintético.**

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

**Detección de voz.** Antes de transcribir cada ventana, Silero VAD filtra tramos sin voz con pausas de al menos 650 ms y deja 250 ms de margen. Whisper restaura las marcas en el audio original. La penalización de repetición es 1,1 y se bloquean secuencias repetidas de seis tokens en la decodificación de cada ventana. Esto puede omitir repeticiones reales. La música de espera con voces puede pasar el filtro.

#### Comparar una llamada con una referencia local

Desde la raíz, con el entorno activo, preparar Base con `python scripts/modelo.py`. Para probar también Small y Medium, descargar una vez sus revisiones fijas a la caché de Hugging Face (unos 2 GB entre ambos). Este paso solo descarga pesos y archivos de configuración.

```sh
python -c "from scripts.validar_audio import pesos; pesos('small', descargar=True); pesos('medium', descargar=True)"
```

Usar archivos locales de confianza fuera de Git. El DOCX debe tener un párrafo `ES Transcription` y marcas `HH:MM:SS` seguidas cada una por un párrafo de texto. Ejecutar cada modelo en un proceso nuevo para medir su propio pico de memoria.

```sh
python -m scripts.validar_audio llamada.mp3 referencia.docx --modelo base
python -m scripts.validar_audio llamada.mp3 referencia.docx --modelo small
python -m scripts.validar_audio llamada.mp3 referencia.docx --modelo medium
python -m unittest scripts.test_validar_audio
```

La evaluación funciona sin conexión y solo imprime métricas y etiquetas de los catálogos. El audio se convierte en memoria en bloques de cuatro minutos antes de segmentar y añadir contexto entre todos los segmentos. Esto permite evaluar llamadas largas localmente. La API mantiene sus límites de formato, duración y tamaño. La selección de modelo solo afecta al ensayo.

El WER divide las sustituciones, omisiones e inserciones por el total de palabras de referencia. Puede superar el 100 %. Se ignoran puntuación, mayúsculas y tildes, se conserva la ñ y se distinguen cifras de números escritos con palabras. El tiempo incluye conversión, segmentación, carga del modelo y reconocimiento. El pico de memoria corresponde al proceso Python en macOS o Linux. Las etiquetas se muestran en orden de categoría y tema. Dos resultados indeterminados indican falta de cobertura, sin confirmar que la clasificación sea correcta.

### 4. Pruebas complementarias

```sh
python scripts/ingesta.py --verificar
python -m unittest discover -s tests/integracion -v
python -m unittest scripts.test_recuperacion scripts.test_validar_audio
python -m unittest discover -s backend -p "test_*.py" -v
```

La primera orden genera un WAV en memoria, repite el registro para comprobar el ID, carga el archivo y compara bytes y metadatos. Inspecciona el evento con la API local de Ministack sin consumir mensajes o verifica el avance de la llamada si Lambda ya lo recibió. También intenta una sobrescritura, carga un objeto de prueba fuera de `raw/` para verificar el filtro y comprueba respuestas 400, 403, 409, 412, 413 y 415. Cada ejecución usa una clave de idempotencia nueva y deja datos en el simulador. Las otras órdenes comprueban el aislamiento del entorno y el backend con Moto.

Para una carga individual usar `python scripts/ingesta.py --audio ruta.wav`. La URL firmada dura 300 segundos. No compartirla ni guardar los logs completos del simulador. El registro valida metadatos. La función de segmentación valida el contenido y la duración al recibir la carga.

### 5. Terminar la sesión

Usar Ctrl+C en la terminal del servidor para detenerlo. La instancia de desarrollo usa memoria y Terraform conserva su estado local en disco. Tras reiniciar, repetir verificar, plan y apply para reconciliar el estado antes de cargar otro audio. No ejecutar un reset global ni compartir los archivos de estado. Esta demo no acredita IAM, Cognito, Glue ni ejecución en AWS real.
