# Arq-Cloud · Análisis de llamadas de call center

Arq-Cloud procesa grabaciones una vez terminada la llamada. El sistema transcribe el audio, identifica la categoría y el tema mediante reglas por empresa y cuenta las expresiones relevantes. Por ejemplo, «me cobraron dos veces» se clasifica como **reclamo de facturación**.

Un supervisor puede consultar una llamada por su identificador. Para analizar el conjunto de llamadas, la plataforma prepara archivos Parquet por empresa y día y calcula indicadores como el porcentaje de reclamos.

[Ejecutar en local](#ejecutar-en-local) · [Cómo funciona](#cómo-funciona) · [Ejecutar en AWS](#ejecutar-en-aws) · [Estructura del proyecto](#estructura-del-proyecto) · [Pruebas](#pruebas-complementarias)

## Ejecutar en local

La demo usa **Ministack** para emular los servicios de AWS en tu equipo. Incluye una [grabación pública de 60 segundos de AxonData](muestras/README.md) con licencia CC BY-NC 4.0. Puedes completar todo el recorrido local sin cuenta AWS, AWS CLI ni Docker.

**Requisitos** · Git, Python 3.11, FFmpeg y Terraform 1.9 o posterior de la rama 1.x. Los ejecutables deben estar en el PATH. La primera instalación necesita internet para descargar dependencias, el proveedor de Terraform y Whisper Base (unos 148 MiB).

### 1. Preparar el entorno y arrancar Ministack

Si ya tienes el repositorio, abre una terminal en su raíz. Para obtener una copia nueva, ejecuta lo siguiente.

```sh
git clone https://github.com/jqn1/Arq-Cloud.git
cd Arq-Cloud
```

**Terminal 1 · macOS o Linux**

```sh
python3.11 -m venv .venv
source .venv/bin/activate
```

**Terminal 1 · Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

En la misma terminal, instala las dependencias y arranca el servidor. Estos comandos son comunes a los tres sistemas.

```sh
python -m pip install -r requirements-ministack.txt -r backend/requirements-test.txt
python scripts/modelo.py
python scripts/local.py iniciar
```

Deja **la terminal 1 abierta**. Ministack escucha en `http://127.0.0.1:4567`. El script activa la validación de firmas y la corrección de los permisos de Cognito para Ministack 1.5.36.

### 2. Crear los recursos con Terraform

Abre **una segunda terminal en la raíz**. Activa el entorno con `source .venv/bin/activate` en macOS o Linux, o con `.\.venv\Scripts\Activate.ps1` en PowerShell.

```sh
python scripts/local.py verificar
python scripts/local.py init
python scripts/local.py validate
python scripts/local.py plan
python scripts/local.py apply
```

El script empaqueta las funciones y ejecuta Terraform en `infra/ministack/`. Revisa el plan y escribe `yes` cuando Terraform pida confirmación. Al terminar deberías ver `Apply complete!`. Puedes repetir `python scripts/local.py plan` para comprobar que el entorno coincide con la configuración.

### 3. Procesar la grabación incluida

En la **terminal 2**, ejecuta una vez el siguiente comando.

```sh
python scripts/demo.py --audio muestras/llamada-60s.wav
```

La demo usa `empresa_a` por defecto. Muestra el conteo inicial, registra la llamada, sube el WAV y sigue el procesamiento. Después genera el Parquet y ejecuta la [consulta SQL](analitica/sql/resumen.sql) automáticamente. Por último, reenvía el aviso de carga para comprobar que el resultado se contabiliza una sola vez.

**Cómo interpretar el resultado** · La grabación trata sobre el envío de un comprobante. Puede quedar como `indeterminada` si el catálogo no reconoce una intención. En ese caso, un ejemplo de los conteos del día sería el siguiente.

| Momento | Llamadas | Reclamos | Filas del ID nuevo | Reclamos del ID |
|---|---:|---:|---:|---:|
| Antes de subir el audio | 3 | 1 | 0 | 0 |
| Tras procesarlo | 4 | 1 | 1 | 0 |
| Tras repetir el aviso | 4 | 1 | 1 | 0 |

La señal de éxito es **«Verificado: una sola llamada vigente tras la reentrega.»** El total de reclamos aumenta únicamente si la categoría es `reclamo`. Evita otras cargas para la misma empresa y fecha durante esta comprobación.

### 4. Consultar la llamada y cerrar la sesión

Sustituye `UUID` por el identificador que imprimió la demo. El primer comando consulta el estado y el segundo muestra también la transcripción almacenada en S3 local.

```sh
python scripts/demo.py --estado UUID
python scripts/demo.py --inspeccionar UUID
```

Para otra empresa añade `--empresa empresa_b` tanto al cargar como al consultar. Si cambias el puerto, usa el mismo `--endpoint http://127.0.0.1:PUERTO` en los comandos de inicio, Terraform y demo.

Para detener el servidor pulsa **Ctrl+C** en la terminal 1. Ministack guarda los recursos en memoria y Terraform conserva su estado en disco. Para volver a ejecutar la demo, activa los entornos, inicia el servidor y repite los pasos 2 y 3.

## Cómo funciona

1. **Registro y almacenamiento.** Cognito identifica a la empresa. API Gateway invoca una Lambda que reserva el ID en DynamoDB y devuelve un enlace de carga válido por cinco minutos. El cliente sube el WAV directamente a S3.
2. **Mensajería.** S3 avisa a SQS cuando se crea un objeto en `raw/`. Las colas coordinan la ingesta, transcripción y cierre. Cada etapa tiene una cola de errores.
3. **Procesamiento.** Las funciones Lambda validan el archivo, coordinan la transcripción y aplican el [catálogo de reglas](backend/reglas.py) de la empresa.
4. **Persistencia.** DynamoDB mantiene el estado y el resultado de cada llamada. S3 conserva la transcripción y las frecuencias. La API comprueba la empresa del supervisor antes de entregar el resumen.
5. **Analítica.** El ETL conserva la última versión válida por llamada y genera Parquet. La consulta SQL permite comprobar los totales y localizar el ID recién procesado.

| Componente | Ministack | AWS en Ohio |
|---|---|---|
| Transcripción | Whisper en CPU, por segmentos | Amazon Transcribe con el WAV completo |
| Publicación de Parquet | La demo ejecuta el ETL en Python | La Lambda de cierre inicia AWS Glue |
| Consulta | SQLite sobre los datos de Parquet | Athena y tablero privado de QuickSight |

[Permisos IAM](infra/IAM.md) · [Publicación en DynamoDB](backend/README.md) · [Consultas analíticas](analitica/operacion/README.md) · [Especificación](SPEC.md)

## Ejecutar en AWS

El despliegue en Ohio (`us-east-2`) usa un estado de Terraform independiente. **Crear recursos y procesar llamadas en AWS puede generar cargos.** Usa únicamente grabaciones autorizadas para la nube.

### Preparar y revisar el despliegue

Desde la raíz, con el entorno Python activo, instala las dependencias de AWS. El paso `init` del apartado local descarga el proveedor que necesita `preparar`. Si ya lo ejecutaste, puedes omitir esa línea.

```sh
python -m pip install -r requirements-aws.txt
python scripts/local.py init
python scripts/aws_e4.py preparar
```

La preparación construye el ZIP de Lambda y valida Terraform con un proveedor simulado. Para desplegar, configura una sesión vigente con el perfil `arq-terraform` o añade `--perfil NOMBRE`. Sustituye `CUENTA` por los 12 dígitos de tu proyecto y `PREFIJO` por un nombre único en minúsculas.

```sh
python scripts/aws_e4.py identidad --cuenta CUENTA --prefijo PREFIJO
python scripts/aws_e4.py plan --cuenta CUENTA --prefijo PREFIJO
```

Revisa los recursos y el presupuesto. Para aplicar ese plan, reemplaza `HUELLA` por el valor impreso al final del comando anterior.

```sh
python scripts/aws_e4.py aplicar --cuenta CUENTA --prefijo PREFIJO --confirmar HUELLA
```

### Probar una llamada en un entorno ya desplegado

Ejecuta la demo desde la copia que conserva el estado de `infra/aws/` y con la sesión de AWS activa.

```sh
python scripts/demo_aws.py --audio muestras/llamada-60s.wav
```

El script consulta Athena, registra la llamada y comprueba el acceso con dos supervisores. Espera a que Glue publique el Parquet y vuelve a consultar Athena. La última línea debe confirmar una fila para el nuevo ID. El [tablero de QuickSight](infra/quicksight/README.md) se configura por separado.

Para revisar los recursos al terminar, ejecuta `python scripts/aws_e4.py inventario --cuenta CUENTA --prefijo PREFIJO`. Consulta las operaciones de retirada con `python scripts/aws_e4.py --help`.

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

## Pruebas y ejemplos adicionales

### Probar un reclamo de facturación

En macOS, crear dos WAV con la voz sintética Paulina. El largo repite cinco veces el mismo reclamo de facturación. El primer comando también mide el tiempo en frío y caliente.

```sh
python scripts/ensayo_audio.py
python scripts/demo.py --audio infra/ministack/build/varios.wav --esperar-reclamo
```

En otros equipos usar un WAV propio de prueba en español con `python scripts/demo.py --audio ruta.wav`. Para exigir una clasificación positiva, usar `--esperar-reclamo` y usar un reclamo conocido. Formato admitido en esta etapa: WAV PCM de 16 bits, mono, 16 kHz, hasta 5 min y 20 MiB. Para convertir un archivo propio:

```sh
ffmpeg -i entrada.m4a -ac 1 -ar 16000 -c:a pcm_s16le llamada.wav
```

### Pruebas complementarias

```sh
python scripts/ingesta.py --verificar
python -m unittest discover -s tests/integracion -v
python -m unittest scripts.test_recuperacion scripts.test_validar_audio
python -m unittest discover -s backend -p "test_*.py" -v
```

La primera orden genera un WAV en memoria, repite el registro para comprobar el ID, carga el archivo y compara bytes y metadatos. Inspecciona el evento con la API local de Ministack sin consumir mensajes o verifica el avance de la llamada si Lambda ya lo recibió. También intenta una sobrescritura, carga un objeto de prueba fuera de `raw/` para verificar el filtro y comprueba respuestas 400, 403, 409, 412, 413 y 415. Cada ejecución usa una clave de idempotencia nueva y deja datos en el simulador. Las otras órdenes comprueban el aislamiento del entorno y el backend con Moto.

Para una carga individual usar `python scripts/ingesta.py --audio ruta.wav`. La URL firmada dura 300 segundos. No compartirla ni guardar los logs completos del simulador. El registro valida metadatos. La función de segmentación valida el contenido y la duración al recibir la carga.

### Procesamiento local del audio

**Cómo se unen los segmentos.** Cerca del límite se busca una pausa. Cada ventana incorpora hasta dos segundos anteriores y dos posteriores al intervalo central sin exceder 30 segundos. El manifiesto fija límites en muestras a 16 kHz. El cierre compara términos y posiciones de las palabras vecinas al corte, conserva las repeticiones reales y corrige pequeñas diferencias de tiempo entre ambos lados. El reconocimiento es aproximado y puede equivocarse.

**Detección de voz.** Antes de transcribir cada ventana, Silero VAD filtra tramos sin voz con pausas de al menos 650 ms y deja 250 ms de margen. Whisper restaura las marcas en el audio original. La penalización de repetición es 1,1 y se bloquean secuencias repetidas de seis tokens en la decodificación de cada ventana. Esto puede omitir repeticiones reales. La música de espera con voces puede pasar el filtro.

### Comparar una llamada con una referencia local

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
