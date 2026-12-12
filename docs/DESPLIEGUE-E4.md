# Fase 4 · Preparación y operación de la demo AWS

**Estado del 11 de diciembre de 2026.** Se validó 4A localmente. Tras confirmar el proyecto y el gasto, Terraform creó los 71 recursos de 4B en Ohio. Región seleccionada del proyecto `us-east-2` (Ohio). [Presupuesto y supuestos](COSTOS-E4.md).

## 4A · Repetir la preparación sin cuenta

Desde la raíz usar el entorno de Python 3.11 del proyecto, Terraform 1.9 o posterior de la rama 1.x y el proveedor 5.100.0. La prueba local usó Terraform 1.16.0 en macOS ARM64. Si la copia es nueva, seguir la [instalación de Ministack](../README.md) y ejecutar `python scripts/local.py init` para obtener el proveedor. La descarga de dependencias requiere internet. No se necesita levantar el servidor.

```sh
source .venv/bin/activate
python -m pip install -r requirements-aws.txt
python scripts/aws_e4.py preparar
python -m unittest scripts.test_aws_e4 scripts.test_recuperacion scripts.test_validar_audio tests.integracion.test_local
python -m unittest discover -s backend -p 'test_*.py'
```

El comando `preparar` crea `infra/aws/build/handlers.zip` con una lista explícita de módulos, el validador del ETL y las dependencias Python puras del SDK. Comprueba que los cinco handlers se importan en un directorio temporal sin paquetes externos. No incluye las muestras, estados, pesos de Whisper ni la instalación de FFmpeg. Esta prueba de importación usa Python local. La compatibilidad con el runtime administrado Python 3.12 se debe verificar en 4B.

Terraform utiliza el proveedor local, un estado independiente de Ministack, archivos de credenciales vacíos y planes de prueba con proveedor simulado. Los seis casos cubren integración del backend con analítica, rechazo de cuenta de emulador, región y prefijo inválidos, y eliminación del historial de Athena únicamente bajo configuración explícita. Un plan simulado no comprueba la existencia de una cuenta, permisos, cuotas o disponibilidad de nombres.

## Arquitectura preparada

```text
Cognito → API Gateway → Lambda registro → DynamoDB + URL de carga
Cliente → S3 raw/ → SQS ingesta → Lambda de validación del WAV
                                      ↓
                              SQS segmentos ← VERIFICAR
                                      ↓           ↑
                        Lambda transcripción → Transcribe
                                      ↓           ↓
                             S3 partials/ ← S3 transcribe/
                                      ↓
                        SQS cierre → Lambda clasificación
                                      ↓
                 S3 processed/ + DynamoDB → Glue → Parquet → Athena
Supervisor → Cognito → API Gateway → Lambda consulta → estado y resumen
```

- La [raíz integrada](../infra/aws/main.tf) usa los módulos del proyecto. No aplicar simultáneamente la raíz independiente de analítica. Dominio OAuth de Cognito y dos clientes de carga. La URL de consulta exige el usuario autorizado de su empresa. Los secretos residen en Cognito y el estado local.
- El motor de nube procesa un WAV completo de hasta cinco minutos y 20 MiB. Se conserva el [protocolo de SQS de E3](ENSAYO-E3.md). No desplegar el comparador de DOCX ni usar la llamada privada. Whisper sigue en el laboratorio.
- Las funciones consumidoras tienen hasta dos ejecuciones simultáneas por mapeo SQS. No se reserva concurrencia de la cuenta. Las tres DLQ tienen alarmas visibles en CloudWatch si hay mensajes. No se envían avisos por correo. La API usa logs de las funciones para evitar cambiar el rol regional compartido de API Gateway.
- El operador analítico utiliza los nombres de job, catálogo y grupo de trabajo de Terraform. `demo_operator_policy_json` es una política de ejemplo para el operador interno. No se adjunta automáticamente a usuarios. No concede permisos para aprovisionar el resto del entorno.
- Para este ensayo se proponen los endpoints públicos de los servicios sin VPC propia, NAT, QuickSight ni ECR. Los buckets bloquean el acceso público y se cifran con SSE-S3.

## 4B · Solo después de aprobar la cuenta y el presupuesto

La identidad y el plan son comprobaciones previas al despliegue. Seguir [preparación de cuenta](PREPARAR-AWS.md). Usar un perfil temporal del operador con permisos de despliegue revisados. No pegar las claves en el repositorio ni en el chat. El script de despliegue usa por defecto `arq-terraform`, que obtiene las credenciales temporales de la sesión `arq-cloud`. Se puede elegir otro perfil con `--perfil`. Los ejemplos usan una terminal bash o zsh.

```sh
export CUENTA='REEMPLAZAR_POR_12_DIGITOS'
export PREFIJO='h3-demo-sufijo-unico'
python scripts/aws_e4.py identidad --cuenta "$CUENTA" --prefijo "$PREFIJO"
python scripts/aws_e4.py plan --cuenta "$CUENTA" --prefijo "$PREFIJO"
```

Escoger un prefijo propio disponible en S3 y Cognito, sin datos personales. Mantenerlo hasta retirar el despliegue. El programa contrasta la identidad STS, la cuenta y la región del perfil, rechaza credenciales de prueba y endpoints personalizados, y comprueba las salidas del estado. El proveedor limita las cuentas admitidas. Usar una sola copia de trabajo protegida y un operador a la vez. Respaldar el estado de forma privada. No subir a Git ni compartir el directorio build, planes, estado o salida completa de Terraform.

Revisar la lista de recursos nuevos, etiquetas, políticas, almacenamiento y posibles cargos. El flujo de alta rechaza eliminaciones y reemplazos. El plan guardado, el ZIP y el ETL determinan la huella. Copiar la huella de alta únicamente tras revisar y aprobar el plan. **Aplicar crea recursos facturables**.

```sh
python scripts/aws_e4.py aplicar --cuenta "$CUENTA" --prefijo "$PREFIJO" --confirmar HUELLA_DE_ALTA
python scripts/aws_e4.py plan --cuenta "$CUENTA" --prefijo "$PREFIJO"
```

El plan posterior debe indicar que no hay cambios. Verificar los permisos de las funciones, dominio OAuth, roles de usuario, cola reutilizada, S3 y alertas. Si AWS rechaza una cuota o permiso, detener las cargas y revisar el estado antes de reintentar.

## Glue automático en AWS

La Lambda de cierre guarda el resultado y marca la llamada COMPLETED con un turno de ETL pendiente. Una fila de DynamoDB por empresa y día (`ETL#AAAA-MM-DD`) lleva la revisión del lote. El cierre inicia Glue para esa empresa y fecha, registra `etl_job_run_id` en el control y termina. El job vuelve a leer los resúmenes vigentes y reemplaza el Parquet de esa partición.

- Si Glue está ocupado, SQS vuelve a entregar el mensaje de cierre tras la visibilidad de 180 segundos. Hay hasta diez recepciones antes de la DLQ. Una ejecución puede cubrir varios cierres pendientes del mismo día y empresa. Los duplicados ya atendidos conservan el resultado.
- La reserva de inicio vence en 60 segundos. Si se pierde la respuesta, se busca la solicitud entre las 50 ejecuciones más recientes del job antes de volver a iniciarlo. Esto reduce duplicados, sin garantía de ejecución única.
- COMPLETED confirma el resultado de la llamada. Para verificar la publicación, buscar el identificador del log de cierre en AWS Glue → ETL jobs → Runs. Si el job aceptado falla o expira, revisar sus logs y repetir manualmente la publicación de esa empresa y día con el cliente analítico. La alarma de la DLQ cubre fallos al solicitar el inicio. El job tiene un máximo de 15 minutos, una ejecución simultánea y cero reintentos internos.
- En Ministack se mantiene el ETL local explícito.

## 4C · Comprobar la publicación

En el primer despliegue se detectaron dos diferencias con Ministack.

- API Gateway REST puede convertir `iat` y `exp` al formato de fecha UTC. El backend acepta también segundos Unix y sigue rechazando tokens fuera de vigencia. Si el registro devuelve 401, revisar el emisor, el cliente, el alcance y las fechas. Nunca imprimir el JWT.
- Para un bucket recién creado, el dominio global de S3 devolvió HTTP 307. La Lambda ahora firma el host regional. No modificar la URL tras firmarla. Ante una carga fallida, repetir el registro con los mismos metadatos e `Idempotency-Key` para recuperar la reserva y obtener una nueva firma.


1. Usar el perfil interno para ejecutar Glue y Athena con [el cliente analítico](../analitica/operacion/README.md) en modo AWS. Tomar los nombres de las salidas de la nueva raíz. Registrar empresa, fecha UTC y conteos iniciales.
2. Solicitar un token de carga en `token_url` con `client_credentials` y scope `llamadas/carga`. Hacer POST de metadatos a `api_url`, subir el audio sintético a la URL temporal con las cabeceras devueltas y consultar el ID mediante un supervisor del grupo correcto. Los scripts de cliente de Ministack son solo locales.
3. Esperar COMPLETED y comprobar que el job automático llegó a SUCCEEDED. Repetir el comando analítico con `--solo-consulta --call-id UUID` y validar un incremento de una llamada. Conservar identificadores de ambas ejecuciones y consultas, duración, categoría y conteos. Verificar 404 cruzado, rechazo de roles incorrectos y reintentos. No registrar tokens, URL firmada ni contenido de la grabación.

## 4D · Retirada controlada

Detener nuevas cargas y esperar a que no haya procesos en vuelo en SQS, Transcribe, Glue o Athena. Guardar las evidencias saneadas y revisar manualmente los trabajos de Transcribe del proyecto. Fuera del estado Terraform pueden quedar trabajos y registros compartidos de Glue. No borrar grupos de logs regionales de otros proyectos.

```sh
python scripts/aws_e4.py inventario --cuenta "$CUENTA" --prefijo "$PREFIJO"
python scripts/aws_e4.py plan-destruir --cuenta "$CUENTA" --prefijo "$PREFIJO"
```

El inventario lee nombres, tamaños y ETags. Solo muestra totales y una huella. Revisar las claves en S3 antes de aceptar. El vaciado comprueba propietario, etiquetas, nombres, ausencia de versiones, formato de objetos y huella del inventario. Elimina cada objeto admitido con [If-Match](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-deletes.html). El script de Glue queda para Terraform. Un objeto imprevisto o bucket con versiones exige revisión individual. Una interrupción del vaciado puede dejar trabajo parcial. Volver a inventariar.

**Los siguientes pasos eliminan datos.** Acordar el momento de retirada. Usar primero la huella del inventario. Generar un plan actualizado tras vaciar y revisar la lista completa antes de confirmar la destrucción.

```sh
python scripts/aws_e4.py vaciar --cuenta "$CUENTA" --prefijo "$PREFIJO" --confirmar HUELLA_DEL_INVENTARIO
python scripts/aws_e4.py plan-destruir --cuenta "$CUENTA" --prefijo "$PREFIJO"
python scripts/aws_e4.py destruir --cuenta "$CUENTA" --prefijo "$PREFIJO" --confirmar HUELLA_DE_CIERRE
```

Los buckets conservan `force_destroy=false`. El grupo Athena dedicado permite [eliminar su contenido](https://docs.aws.amazon.com/cli/latest/reference/athena/delete-work-group.html) al destruirlo, incluido historial de consultas. No guardar consultas ni notebooks ajenos allí. La destrucción también retira la tabla, el pool de usuarios, colas, funciones y demás recursos administrados por este estado. Verificar después el estado, inventario por prefijo y etiquetas, historial de trabajos y facturación cuando se actualice. Conservar una lista explícita de residuos y costos pendientes.

### Recuperar una operación incompleta

Conservar juntos el estado privado y `infra/aws/build/objetivo.json`, que registra cuenta, región y prefijo antes de aplicar. Ante una interrupción, revisar el inventario y generar un plan nuevo en la misma copia. Si faltan salidas de Terraform y hay recursos, se exige que coincida ese registro. Solo se omite un bucket cuya dirección no aparezca en el estado. Si el estado aún lo identifica y S3 devuelve un error, detenerse y conciliar el inventario con Terraform. No fabricar la marca, borrar estado ni forzar el vaciado. Si faltan ambos registros, auditar los recursos en la cuenta por sus etiquetas antes de decidir cómo recuperarlos.

## Evidencia de la prueba del 11 de diciembre de 2026

En Ohio se procesó un recorte autorizado de 60 segundos del conjunto público, de 02:35 a 03:35. El audio completo y la referencia permanecieron en local. La prueba usa la fecha de ensayo y la empresa de demostración `empresa_a`.

| Paso | Resultado |
|---|---|
| Consulta inicial de Athena | 0 llamadas, consulta `e03a4d3d-c835-4e20-806b-5dde1ac331be` |
| Publicación inicial Glue | 28 s de ejecución, `jr_8e098b2d5badc37c1050629342236832ea821378ef6d873907ba42428d3ef7dd` |
| Registro y PUT | HTTP 202 y 200, llamada `318d52ee-0f30-4ecd-a3fa-d72845971da4` |
| Amazon Transcribe | COMPLETED en 11,1 s entre inicio y fin del trabajo |
| Resultado procesado | Aproximadamente 42,5 s desde el inicio del PUT, incluido el sondeo por SQS |
| Glue automático | SUCCEEDED a los 69,6 s desde el PUT, 20 s de ejecución, `jr_b8b68cf392dd5e26cdb301815e62b0faa9835c79bf10c2fe71a11ff726b195b1` |
| Consulta final de Athena | A los 77 s, una fila para el ID, 1 llamada y 0 reclamos, consulta `5aa72ad0-9718-4d4d-b2d4-6bf30a0f91e9` |

El DOCX aportó 116 palabras de referencia en español según las marcas de inicio de cada intervención. Tras quitar tildes y puntuación y convertir a minúsculas, la distancia de edición por palabras fue 27 para Transcribe (WER 23,3 %) y 75 para Whisper base local (WER 64,7 %). Whisper tardó 3,5 s en CPU. Los límites del recorte, los números y la redacción del documento afectan el resultado. Esta muestra no permite generalizar a todas las llamadas.

Se verificaron ambos buckets con bloqueo público y AES256, cinco funciones activas con el ZIP final, cinco grupos de logs de Lambda con retención de siete días, tres disparadores SQS habilitados y tres DLQ vacías. El plan final de Terraform no mostró diferencias. Sigue pendiente probar el acceso cruzado con supervisores reales, provocar la recuperación de un fallo controlado y validar un ejemplo positivo de reclamo. Ver [costos medidos y estimados](COSTOS-E4.md).

## Segundo ensayo con reclamo sintético

El 11 de diciembre en Chile, ya 12 de diciembre de 2026 en UTC, se ejecutó desde la raíz con la sesión temporal del operador y el estado de Ohio disponible.

```sh
python scripts/demo_aws.py --audio infra/ministack/build/varios.wav --esperar-reclamo
```

El comando usa dos supervisores de ensayo que se eliminan al salir del bloque de prueba. La consulta de A devolvió 200, la de B devolvió 404 y la consulta sin sesión devolvió 401. Se obtuvo un reclamo de facturación. La llamada llegó a COMPLETED a los 42 segundos del seguimiento y Glue a SUCCEEDED a los 73 segundos. El tiempo de seguimiento excluye la preparación y la consulta final.

| Evidencia | Identificador |
|---|---|
| Athena inicial, 0 llamadas y 0 reclamos | `401530fe-000d-4402-9fd5-31009f684ca0` |
| Llamada registrada y cargada, 202 y 200 | `5611067c-007e-432e-a581-ed2da2ca3927` |
| Glue automático | `jr_bf2c92e35883c10aa321fca9b52f7fd82a8f734d6c03b6d9a4799e2f20c0071c` |
| Athena final, 1 llamada, 1 reclamo y 1 fila del ID | `bb330eb3-dede-4d7e-acce-a7bf78163e68` |
