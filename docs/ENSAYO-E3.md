# E3 · Guion y evidencia local

## Preparar una sesión

Usar una copia de trabajo sin estado Terraform previo y un puerto libre. No copiar audios privados, credenciales ni estados de otro entorno. Instalar las dependencias del [README](../README.md) y activar Python 3.11. En macOS, desde la raíz, estos comandos usan una sola terminal. Si se trabaja en el puerto habitual con el servidor iniciado, omitir el arranque y ajustar la URL.

```sh
export URL_E3=http://127.0.0.1:4697
python scripts/modelo.py
python scripts/ensayo_audio.py
python scripts/local.py iniciar --endpoint "$URL_E3" &
```

Esperar a que el servidor anuncie el puerto. En esa misma sesión ejecutar lo siguiente.

```sh
python scripts/local.py verificar --endpoint "$URL_E3"
python scripts/local.py init --endpoint "$URL_E3"
python scripts/local.py validate --endpoint "$URL_E3"
python scripts/local.py plan --endpoint "$URL_E3"
python scripts/local.py apply --endpoint "$URL_E3"
python scripts/local.py plan --endpoint "$URL_E3"
python scripts/ensayo_e3.py --endpoint "$URL_E3"
```

Revisar el plan antes de aceptar el apply local. El último plan debe quedar sin cambios. Para usar un reclamo ficticio propio añadir `--audio ruta.wav` al ensayo. En otros sistemas preparar ese WAV en lugar de usar la voz de macOS. Al terminar, con el servidor como único proceso en segundo plano de esta sesión, usar `fg` y Ctrl+C. No publicar el estado, el ZIP, logs completos ni salidas de depuración. Cada ejecución deja llamadas sintéticas en el emulador. C3 retira solo sus recursos temporales.

## Qué mostrar

| Paso | Qué comprobar | Tiempo medido |
|---|---|---:|
| C5 · Infraestructura | Estado y servidor nuevos, 61 recursos de Terraform, ninguna destrucción | 81,78 s de apply inicial |
| C1 y C2 · Acceso | Autenticación, roles, empresa y particiones independientes | 5,22 s |
| C3 · Recuperación | Alerta por DLQ, dos cierres concurrentes y una publicación | 0,51 s |
| C4 · IAM | 75 decisiones simuladas sobre cinco prefijos S3 | 0,18 s |
| C4 · B9 | El reclamo nuevo cambia SQL una sola vez tras la reentrega | 7,14 s |

Mediciones del 11 de diciembre de 2026. El ensayo automatizado duró 13,05 s con la infraestructura lista. Se usó Ministack 1.5.36 con AUTH habilitado, puerto 4697 y una copia temporal del código sin estado anterior. Se reutilizaron el entorno Python, el proveedor AWS 5.100.0 instalado, Whisper Base y las muestras sintéticas del proyecto. No se cronometraron instalación ni descargas. Tras integrar las últimas correcciones se actualizaron cinco funciones y Terraform devolvió `No changes`.

- **C1.** API Gateway con Cognito emulado rechazó solicitudes sin token, firma alterada, cliente ajeno y roles cruzados. Las funciones vuelven a comprobar los claims autorizados. El token expirado se cubrió en pruebas unitarias. Los clientes del laboratorio son herramientas administrativas locales.
- **C2.** Con idéntica clave de idempotencia se obtuvieron dos reservas independientes. GET de la otra empresa devolvió el mismo 404 que un ID inexistente. Cada consulta SQL encontró una vez el ID propio y cero veces el ajeno. La prueba de reglas por empresa cubre las diferencias del catálogo. Se repitió A2–A4 para empresa B con rechazo de una carga alterada, sobrescritura y empresa elegida por el cliente.
- **C3.** [Procedimiento de recuperación](RECUPERACION.md). SQS, DynamoDB y S3 son emulados. El ensayo invoca los handlers en Python para inyectar fallos, acelerar la reentrega y controlar concurrencia. La alerta se imprime en la consola.
- **C4.** [Auditoría IAM](../infra/IAM.md). Se observaron 64 denegaciones y 11 permisos en SimulatePrincipalPolicy. Esto no acredita aplicación efectiva de IAM en el runtime. El primer B9 pasó de cero llamadas y reclamos a uno de cada uno. En la repetición pasó de uno a dos. El ID nuevo siguió contando una vez después de reenviar el evento. El flujo B9 usa disparadores del simulador, Whisper real en CPU y un operador Python que escribe Parquet y consulta con SQLite. En las salidas del servidor y ensayos se buscó presencia de tokens, secretos y firmas de URL sin coincidencias.

## Dos motores de transcripción

```text
Local
S3 raw/ → ingesta → validar y segmentar → SQS segmentos → Whisper → SQS cierre

AWS propuesto
S3 raw/ → ingesta → validar WAV completo → SQS segmentos (INICIAR)
                                               ↓
                                     Lambda transcripción
                                      ├─ inicia un trabajo por versión
                                      ├─ pendiente → misma SQS (VERIFICAR) → misma Lambda
                                      ├─ fallo o límite → FAILED en DynamoDB
                                      └─ listo → leer S3 transcribe/ → parcial → SQS cierre

Ambos
SQS cierre → clasificar → S3 processed/ y resumen DynamoDB → ETL → Parquet → SQL
```

El módulo común usa `transcription_provider = "whisper"` por defecto. Para E4 se selecciona `"transcribe"` con `entorno_registro = {}` desde una raíz AWS separada. Nunca apuntar la raíz de Ministack a la nube. El motor remoto usa `es-US` como hipótesis para español latinoamericano. Validar el dialecto en E4. Solo se acepta WAV PCM16 mono de 16 kHz, hasta 300 s y 20 MiB. La comparación local de audios largos es independiente.

Transcribe procesa el original sin FFmpeg ni pesos de Whisper. Se conserva un manifiesto de una entrada para reutilizar el cierre. El nombre del trabajo deriva del bucket, empresa, ID y versión. Ante un conflicto se comprueba la identidad del trabajo existente. La Lambda lee únicamente la clave de salida prevista. No sigue enlaces entregados en el mensaje.

La misma cola estándar entrega hasta diez verificaciones con pausas de 30, 30, 30, 30, 60, 60, 60, 120, 120 y 120 segundos. Son 11 minutos de espera programada. En cada respuesta pendiente se comprueba además un límite de 15 minutos desde la primera espera. La entrega efectiva puede demorarse. Se conserva la [protección de Lambda contra bucles](https://docs.aws.amazon.com/lambda/latest/dg/invocation-recursion.html). No hay EventBridge, cola nueva ni espera activa en la función.

DynamoDB reserva el siguiente paso antes del envío y registra su notificación después. Si se pierde el envío, repetir el padre permite recuperarlo. Un salto de paso se rechaza. Solo una decisión terminal puede persistir. Si vence primero el límite, cualquier resultado tardío requiere revisión manual. No se inicia automáticamente otro trabajo facturable. Los errores transitorios de infraestructura conservan la ruta de reintento hacia la DLQ.

## Qué queda para E4

- Verificar en cuenta y región aprobadas el dominio OAuth de Cognito para M2M, la entrega SQS, los roles efectivos, alarmas y los permisos de entrada y salida de Transcribe. El motor remoto se probó con respuestas simuladas. Falta medir su calidad y tiempo reales.
- Propuesta de red para la demo con Lambda fuera de una VPC propia al no requerir destinos privados. Una VPC propia exigiría evaluar rutas, endpoints o NAT y sus costos. Revisar la decisión con el equipo.
- El ETL parte del resumen DynamoDB. AWS usará Glue y Athena. Una imagen ECR para Whisper deja de ser necesaria en la ruta gestionada. Evaluar el tablero por separado.
- Antes del despliegue, presentar región, presupuesto para una cuenta personal, política de retención, plan de limpieza y obtener acuerdo del equipo. No usar la llamada privada del laboratorio.
