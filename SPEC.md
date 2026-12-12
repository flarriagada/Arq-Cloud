# Arq-Cloud · Especificación de implementación del hito 3

**Versión 1 · 11 de diciembre de 2026 · Base revisada `9710ac2`**
**Etapa actual** — E3 verificada en local, a la espera de feedback del equipo. Ver el registro de entregas al final del archivo antes de continuar.

## 1. Cómo usar este archivo

La unidad de entrega es una capacidad observable de extremo a extremo. Cada etapa reúne varias tareas pequeñas con entradas, salidas y pruebas. Implementar una etapa por vez. La revisión técnica la hace un agente independiente y la decisión de avanzar la toma el equipo.

| Etapa | Demostración que recibe el equipo | Estado inicial |
|---|---|---|
| E1 · Ingesta | Una petición registra la llamada y un PUT real genera un mensaje en la cola | Verificada en local |
| E2 · Procesamiento | Una grabación en español cambia la consulta SQL exactamente una vez | Integración verificada en Ministack |
| E3 · Seguridad y ensayo | Dos empresas aisladas, recuperación de errores y demo local reproducible | Verificada en local |
| E4 · AWS y examen | Mismo recorrido en AWS, costos revisados y evidencia de limpieza | Sin ejecución acreditada |

**Reglas de trabajo**

1. Leer esta especificación, el estado de Git, los archivos afectados y las instrucciones aplicables. Preservar cambios ajenos. Comparar la base indicada arriba con el código actual antes de decidir qué falta. No reinstalar el entorno ni reescribir módulos funcionales como tarea inicial.
2. Resolver primero los contratos compartidos. Ejecutar en paralelo solo tareas independientes. Para cada tarea, escribir o identificar la prueba de aceptación, implementar el cambio mínimo completo, ejecutar la prueba y registrar el resultado. No inventar salidas ni marcar una casilla por la mera existencia de código.
3. E1–E3 usan exclusivamente Ministack y procesos locales. Sin llamadas a cuentas AWS, perfiles reales, publicaciones en ECR ni infraestructura facturable. Los SDK y el proveedor Terraform de AWS pueden usarse contra el simulador. AWS CLI es opcional.
4. Entregar el resumen y **detenerse al final de cada etapa para feedback**. Si el equipo pide ajustes, corregir y repetir las pruebas afectadas antes de avanzar. Una etapa revisada técnicamente sigue pendiente de aceptación humana.
5. Actualizar al final de este archivo el registro de entregas y las decisiones que cambien el alcance. Guardar aquí el estado del trabajo para que otro agente pueda retomarlo sin necesitar el historial del chat.

### Fuentes y prioridades

- **Pauta del curso** — TICS400_Proyecto-2.pdf, pp. 2–5. Hito 3, 40 % del curso. Repositorio Git y demo técnica de 20 minutos el día del examen con defensa. Cinco capas obligatorias, infraestructura local declarativa en Terraform, apply en vivo, ejecución en nube, transacción completa y consulta sobre datos nuevos.
- **Diseño del equipo** — P2 Arquitectura Cloud.pdf, láminas 3–6, 8 y 10–15. AWS, procesamiento post-llamada, Lambda por segmentos, Whisper, reglas por empresa, recuperación e identidad. Las pruebas aisladas del hito 2 sirven de antecedente. Las dos presentaciones originales pueden estar fuera del repositorio.
- **Acuerdos de desarrollo** — cuatro etapas, AWS al final, agentes Sol, revisión independiente y feedback por etapa. Mantener Whisper en local. En AWS procesar la llamada completa con Amazon Transcribe y reutilizar la cola de segmentos para INICIAR y VERIFICAR, sin EventBridge. No se solicita frontend.
- **Decisiones propuestas en esta versión** — rutas, formatos iniciales, límites, disposición de módulos y nombres de colas. Se pueden ajustar con pruebas y justificación. Registrar diferencias con el diseño presentado. La pauta no exige un servicio concreto para cada capa.

## 2. Base reutilizable y límites de propiedad

| Referencia | Qué se conserva | Qué falta conectar |
|---|---|---|
| [Publicador](backend/resultados.py) y [pruebas](backend/test_resultados.py) | Transacción DynamoDB de identidad y versión, validación y reintentos idénticos | Identidad confiable, asignación de versión, invocación desde el cierre |
| [Contrato](backend/README.md) y [traspaso](analitica/docs/TRASPASO.md) | Esquema de resultados y operación de demo | Registro de la llamada, objetos y estado del procesamiento |
| [Módulo Terraform](analitica/infra/modulo/main.tf) y [salidas](analitica/infra/modulo/outputs.tf) | Bucket analítico, Glue, catálogo, Athena y políticas según entorno | Inyectar nombre y ARN de la tabla integrada |
| [ETL](analitica/src/etl.py), [SQL](analitica/sql/resumen.sql) y [operación](analitica/operacion/demostrar.py) | Última versión válida, Parquet, consulta por empresa, día e ID | Usar llamadas reales del flujo, serializar escrituras por partición |
| [Evidencia local](analitica/docs/Evidencia-Ministack.txt) | Dos recursos aplicados y consulta de datos ficticios con SQLite | Verificar la cadena real en ambos entornos |

Conservar las raíces aisladas de [ensayo y AWS](analitica/infra/LEEME.md). No administrar un recurso desde dos estados de Terraform. No mezclar datos sembrados con la tabla integrada. No modificar el contrato del publicador para evitar un error de integración.

**Disposición propuesta para archivos nuevos** — `infra/ministack/` para la raíz integrada local, `infra/modulos/` para recursos comunes, `infra/aws/` solo en E4, `backend/` para funciones y contratos Python, `tests/integracion/` para casos reales del simulador, `scripts/` para operar la demo. Reutilizar `analitica/infra/modulo` por referencia, sin copiarlo. Mantener nombres y convenciones del repositorio cuando ya exista un equivalente.

## 3. Contratos compartidos

### 3.1 Recorrido local y responsabilidades

La variante gestionada de E4 se describe en el [contrato de motores](docs/ENSAYO-E3.md).

```text
Cliente → API Gateway → registro Lambda → DynamoDB + URL firmada
Cliente → PUT S3 raw/ → ObjectCreated → SQS ingesta → Lambda segmentación
        → S3 segments/ + SQS segmentos → Lambda faster-whisper
        → S3 partials/ + SQS cierre → Lambda recomposición y clasificación
        → S3 processed/ + publicar_resultado en DynamoDB
Operador → ETL de la partición → S3 curated/ → SQL → conteo e ID
```

Cada cola de trabajo tiene su propia DLQ. Los mensajes llevan referencias. El audio, el texto completo y los archivos intermedios viven en almacenamiento privado. La API de consulta del cliente y el operador interno de la demo tienen permisos distintos.

### 3.2 API propuesta

- `POST /llamadas` con cabecera `Idempotency-Key` y cuerpo como el siguiente. Para la primera demostración usar WAV PCM mono de 16 kHz en español. Tamaño inicial máximo de 20 MiB y duración máxima de 5 minutos. Validar el formato real al recibir el objeto. Los límites se ajustan tras medir E2.
- Resolver la empresa y el rol desde el contexto validado de la solicitud. Usar el contexto de Cognito validado por API Gateway. Rechazar campos de identidad, versión, ruta o estado enviados por el cliente. Una fecha con hora requiere zona. Normalizar a día UTC mediante el publicador.
- Asignar un UUID global, guardar la asociación entre empresa, clave de idempotencia, huella de la solicitud y llamada mediante condición atómica. Repetir la misma solicitud devuelve el mismo ID. Otra carga con la misma clave y contenido contradictorio devuelve 409. No registrar el valor de la URL en logs.

```json
{"content_type":"audio/wav","bytes":320044,"fecha_llamada":"2026-12-11T13:00:00Z"}
```

Respuesta 202 de ejemplo. La aceptación acredita registro, la finalización se comprueba por separado.

```json
{"call_id":"acc1fcf2-0104-47f6-9e81-00dd6122d867","estado":"AWAITING_UPLOAD","upload_url":"<URL temporal>","expires_in":300,"headers":{"Content-Type":"audio/wav","Content-Length":"320044","If-None-Match":"*"}}
```

- Firmar solo el PUT de la clave reservada con caducidad breve. Probar una segunda escritura. Si el simulador carece de escritura condicional, documentarlo y fijar una versión inmutable verificable del objeto antes de procesar. Reemitir URL solo para registro pendiente y autorizado. Verificar longitud declarada y real antes de descargar y decodificar.
- `GET /llamadas/{call_id}` devuelve estado del intento, versión solicitada y última versión válida con categoría y tema si existe. Para el supervisor autorizado incluir términos y frecuencias desde el resultado procesado. No exponer ubicaciones internas ni objetos de otra empresa.
- Errores esperados — 400 metadatos inválidos, 401 sin identidad válida, 403 rol insuficiente, 404 llamada inexistente o ajena, 409 conflicto, 413 tamaño excedido, 415 tipo incompatible. Fallos posteriores al PUT se reflejan en el estado asíncrono con motivo seguro.

### 3.3 Objetos y mensajes

- Bucket de audio y trabajo separado del analítico. Claves propuestas `raw/{empresa}/{call_id}/original.wav`, `segments/{empresa}/{call_id}/v{version}/{indice}.wav`, `partials/{empresa}/{call_id}/v{version}/{indice}.json`, `processed/{empresa}/{call_id}/v{version}/resultado.json`. Ninguna clave incorpora el nombre original del usuario.
- Ingesta consume el evento nativo S3 dentro del cuerpo de SQS. Decodificar la clave, reconocer eventos de prueba por separado y validar origen, bucket, prefijo, registro reservado y huella o versión del objeto. Filtrar notificaciones a `raw/` para evitar ciclos. Conservar el vínculo con el objeto original durante los reintentos.
- Mensaje de segmento v1 de ejemplo. Índices desde cero, intervalo en milisegundos con fin exclusivo. El manifiesto persistido es la autoridad sobre cantidad, orden y referencias. Verificar cada mensaje contra ese manifiesto.

```json
{
  "schema_version": 1,
  "event": "segment.ready",
  "company_id": "empresa_a",
  "call_id": "acc1fcf2-0104-47f6-9e81-00dd6122d867",
  "version": 1,
  "index": 0,
  "total": 2,
  "start_ms": 0,
  "end_ms": 30000,
  "key": "segments/empresa_a/acc1fcf2-0104-47f6-9e81-00dd6122d867/v1/0.wav"
}
```

- Para cierre usar el mismo identificador compuesto, `event=segment.completed` y `key` del parcial. Cada parcial conserva índice, intervalo, texto y revisión del modelo. El artefacto final conserva texto ordenado, categoría, tema, frecuencias, revisión del catálogo y modelo. Rechazar esquemas desconocidos y referencias inconsistentes. No confiar exclusivamente en el mensaje para autorizar.
- Logs estructurados con etapa, ID, versión, índice cuando corresponda, intento, duración, resultado y código de error. Nunca incluir contenido de audio, transcripción, tokens, secretos o URL firmadas.

### 3.4 Estado, consistencia y recuperación

| Registro | Claves y comportamiento |
|---|---|
| Tabla integrada | PK `company_id` y SK `registro_id`, ambas String. Empresa válida según `revisar_particion`. Día UTC inmutable |
| Control de llamada | PK empresa, SK `CONTROL#{call_id}`, `tipo=control`. Intento actual, fecha, objeto, estado y última versión válida |
| Intento y segmento | SK `INTENTO#{call_id}#v{version}` y `SEG#{call_id}#v{version}#{index}`. Tipos `intento` y `segmento`. Congelar manifiesto, modelo y catálogo por intento |
| Identidad y resumen | Exclusivos de `publicar_resultado`. PK de identidad `IDENTIDAD#{sha256(call_id)}`, resumen en PK empresa y SK `LLAMADA#{sha256(call_id)}#v{version}`. No duplicar la lógica de escritura |
| Analítica | `curated/company_id={empresa}/fecha={AAAA-MM-DD}/llamadas.parquet` con `call_id, version, categoria, tema`. Un escritor por partición |

Todo registro auxiliar debe tener un `tipo` explícito distinto de `llamada`. El ETL interpreta su ausencia como posible resumen. Publicar únicamente una fila completa con el contrato existente.

```json
{"tipo":"llamada","company_id":"empresa_a","call_id":"acc1fcf2-0104-47f6-9e81-00dd6122d867","fecha":"2026-12-11","version":1,"estado":"COMPLETED","categoria":"reclamo","tema":"facturación"}
```

1. Flujo de control propuesto — `AWAITING_UPLOAD → SEGMENTING → TRANSCRIBING → ANALYZING → COMPLETED`. Un fallo definitivo permite `FAILED`. Un error recuperable no se presenta como éxito. Las escrituras condicionales comprueban estado y versión para impedir regresiones por mensajes tardíos.
2. La primera publicación debe ser v1. Si falla antes de publicar, reanudar v1. Una llamada ya publicada puede iniciar un análisis nuevo con versión superior asignada por el backend. Un reintento técnico reutiliza versión e insumos. Un intento fallido nunca borra la última publicación válida.
3. Persistir manifiesto y segmentos antes de encolarlos. Si se interrumpe un envío, reanudar lo pendiente sin crear otra versión. Guardar cada parcial una vez, enviar continuación y solo entonces confirmar el mensaje. Si el parcial ya existe, verificarlo y reenviar la continuación. No basar el cierre solo en un contador de mensajes.
4. Cerrar al comprobar todos los índices únicos previstos con lecturas consistentes. Ordenar numéricamente y excluir duplicados. Coordinar cierres concurrentes mediante condición y concesión recuperable al expirar. Si el proceso muere tras publicar y antes de actualizar el control, reintentar la misma publicación y reconciliar el estado. Un `ConflictoResultado` requiere diagnóstico.
5. Configurar visibilidad de SQS según el tiempo medido de cada función, límite de intentos y DLQ por cola. Empezar con un mensaje por invocación. Ante fallo devolver error al origen. Alertar y registrar el paso a DLQ con un mecanismo de conciliación que identifique el intento fallido. Reenvío manual tras diagnóstico, conservando identidad y versión. No descartar tareas ni reprocesar indefinidamente.

## 4. Ejecución por etapas

### E1 · Registrar una llamada y observar su evento

**Entrada** — repositorio actual y una grabación de prueba propia o sintética sin datos personales. No requiere una cuenta AWS.

- [x] **E1.1 · Verificar el entorno existente.** Detectar versiones disponibles de Docker, Terraform, Python y Ministack. Consultar el endpoint configurado y distinguir host, red de contenedores y URL alcanzable por el cliente. Reutilizar el entorno del curso. Documentar el arranque mínimo si está detenido. Configurar credenciales ficticias, lista explícita de destinos locales permitidos, endpoints para todos los servicios usados y fallo inmediato si falta alguno. Probar que una configuración incompleta no intenta llegar a AWS.
- [x] **E1.2 · Crear la raíz integrada.** Declarar buckets privados, tabla, cola de ingesta y DLQ, política acotada por origen, notificación filtrada, roles, registro Lambda y API. Reutilizar el módulo analítico con `servicios_gestionados=false`. Conservar las protecciones de bucket que soporte el simulador y documentar cualquier excepción local. Separar nombres y estado del ensayo. Versionar dependencias y excluir archivos de estado, planes, credenciales, audios e imágenes de compilación.
- [x] **E1.3 · Registrar y cargar.** Implementar el POST del contrato, el PUT con sus cabeceras y un cliente automatizable en Python. Comprobar el registro y el mensaje real generado por S3. Durante E1 mantener sin consumidor la cola de ingesta para inspeccionarla en un entorno aislado. La inspección no debe eliminar el mensaje de la demo.
- [x] **E1.4 · Reproducir.** Documentar desde la raíz del proyecto cómo inicializar, validar, planificar y aplicar en Ministack, obtener salidas y lanzar una prueba sin editar fuentes. Entregar salidas `api_url`, `audio_bucket`, `ingest_queue_url`, `ingest_dlq_url`, `source_table` y `analytics_bucket`. Un segundo plan sin cambios debe quedar limpio o explicar la diferencia observada.

**Pruebas de aceptación**

| ID | Acción | Resultado verificable |
|---|---|---|
| A1 | Aplicar sobre un entorno local aislado | Recursos creados por Terraform sin pasos manuales de consola |
| A2 | Registrar, repetir con la misma clave y subir un WAV | Un ID estable, registro reservado, objeto y evento de la misma clave. Se toleran reentregas |
| A3 | Cambiar metadatos con igual clave, intentar sobrescribir y escribir fuera de raw/ | Conflicto, original protegido y ningún evento de ingesta por el objeto fuera del prefijo |
| A4 | Enviar empresa ajena en el cuerpo, tamaño excesivo o formato inválido | Rechazo sin emisión de URL válida para esa solicitud |

**Feedback E1** — mostrar llamada HTTP, respuesta saneada, claves y mensaje. Confirmar que otro integrante puede reproducir la carga y que el alcance de formatos es adecuado. Esperar su respuesta.

### E2 · Del audio a una fila consultable

**Entrada** — E1 aceptada. No depender de Cognito real ni cambiar de proveedor de transcripción.

- [x] **E2.1 · Medir Whisper antes de construir la cadena completa.** Evaluar faster-whisper en CPU con un modelo multilingüe pequeño, español y cuantización compatible. Fijar revisión del modelo, paquete, FFmpeg, arquitectura y versiones una vez probados. Comparar al menos una frase breve y un audio de varios segmentos. Medir tamaño de imagen, descarga o carga inicial, memoria máxima, espacio temporal, duración en frío y caliente, calidad y clasificación obtenida. Evitar bajar pesos en cada invocación. Si el modelo no cabe o el simulador no ejecuta la imagen, documentar la limitación y la alternativa antes de cambiar la arquitectura.
- [x] **E2.2 · Segmentar.** Conectar SQS a la función por Terraform. Validar cabecera y duración reales. Normalizar a mono, 16 kHz y fragmentos iniciales de 30 s. Conservar el último tramo corto. Probar límites exactos y palabras que cruzan cortes. Guardar el manifiesto antes de enviar referencias. Crear colas de segmentos y cierre, sus DLQ y mapeos. Limitar concurrencia inicial para no agotar la máquina.
- [x] **E2.3 · Transcribir y recomponer.** Empaquetar el procesamiento para el runtime de Lambda. Invocar desde SQS, escribir parciales, coordinar la finalización y reconstruir en orden temporal. Limpiar temporales por intento. Una ejecución directa de Python sirve para aislar errores, pero no acredita por sí sola el disparo de Lambda en Ministack.
- [x] **E2.4 · Clasificar la llamada completa.** Cargar reglas y catálogo versionados por empresa. Normalizar mayúsculas, puntuación y acentos para comparación. Contar términos relevantes por palabra o frase completa. Priorizar expresiones específicas sobre términos genéricos. Varias intenciones independientes producen `mixta`. Si no hay evidencia usar `indeterminada` y `Tema no identificado`. Resolver empates temáticos con prioridad explícita del catálogo. Conservar frecuencias y revisión en el JSON procesado.
- [x] **E2.5 · Publicar y consultar.** Empaquetar también `analitica/src/etl.py`, importado por el publicador. Invocar `publicar_resultado(cliente, tabla, resultado, empresa_autorizada=..., call_id=..., fecha_llamada=..., version=...)`. Implementar GET de seguimiento. Automatizar mediante un comando de operador la espera acotada de COMPLETED, ejecución del ETL y comparación SQL. Obtener parámetros desde salidas Terraform. Mantener el ETL por lotes y la consulta reproducible sin sembrar datos.

**Casos de clasificación para el catálogo de demostración** — validar primero las reglas sobre texto y después al menos un reclamo con audio real. Incluir variantes de vocabulario de dos empresas.

| ID | Entrada o perturbación | Resultado |
|---|---|---|
| B1 | «Me cobraron dos veces y necesito que lo corrijan» | Un reclamo de facturación. La petición de corrección pertenece al mismo reclamo |
| B2 | «¿Cuál es mi saldo?» / «Quiero actualizar mi dirección» | Consulta / solicitud, en dos llamadas distintas |
| B3 | Reclamo de cobro más solicitud independiente de cambio de dirección / habla sin evidencia | Mixta / indeterminada |
| B4 | Llegan índices 2, 0, 0 y después 1 de tres segmentos | Sin resumen hasta el índice 1. Texto final en orden 0, 1, 2, una sola publicación lógica |
| B5 | Fallo tras guardar parcial o resumen y antes de notificar o actualizar control | Reintento recupera el trámite sin duplicar resultados ni cambiar versión |
| B6 | Falla el primer intento de v1 y luego se recupera. Falla después un reproceso de v2 | Se publica v1 y sigue siendo consultable. Los registros auxiliares no entran al ETL |
| B7 | Reentrega idéntica, contenido contradictorio en la misma versión y publicación posterior válida | Igual conteo, conflicto explícito y una sola fila vigente con la versión superior |
| B8 | WAV corrupto o duración superior al límite | Motivo controlado, sin resumen completo ni consumo ilimitado |
| B9 | Medir, cargar un reclamo, esperar, consultar y reentregar | SQL pasa de N a N+1 llamadas y R a R+1 reclamos. El ID aparece una vez y los conteos se mantienen tras repetir |

**Feedback E2** — presentar una transcripción de prueba, tiempos reales, tema, términos, versión y comparación antes/después. Recoger correcciones del catálogo o la segmentación. No asumir requisitos de precisión sin acordarlos.

### E3 · Aislamiento, recuperación y ensayo local

**Entrada** — E2 aceptada y dos empresas ficticias con datos diferenciables.

- [x] **E3.1 · Autenticar.** Incorporar Cognito y autorización JWT en API Gateway según las capacidades comprobadas de Ministack. Distinguir cliente M2M de carga y usuario supervisor/analista de consulta. Verificar firma, emisor, destinatario o cliente, vigencia y permisos. Vincular identidad validada a empresa y rol mediante configuración confiable. Retirar el acceso fijo de E1 del recorrido integrado. Si falta soporte, aislar y probar un sustituto local explícito y dejar pendiente la validación real en E4.
- [x] **E3.2 · Autorizar.** La carga solo registra y firma objetos de su empresa. La consulta obtiene registros por la empresa del actor, con campos permitidos. Mantener la consulta SQL global como operación interna. No dar credenciales del operador a clientes. El filtro SQL de empresa por sí solo no constituye autorización.
- [x] **E3.3 · Auditar IAM declarativo.** Separar roles conforme a la matriz inferior, revisar políticas de confianza, permisos de invocación, recursos y prefijos. Evitar acciones globales y recursos sin acotar. Justificar por escrito excepciones inevitables. Verificar que el simulador realmente aplica cada denegación antes de atribuírsela a IAM.
- [x] **E3.4 · Probar recuperación.** Forzar un fallo transitorio y otro persistente en datos de prueba. Verificar reintento, llegada a DLQ, alerta observable, diagnóstico, reenvío controlado y reconciliación. Evitar que se publique una llamada incompleta. Repetir con dos cierres concurrentes.
- [x] **E3.5 · Ensayar desde cero.** Preparar instrucciones de una sola sesión, pruebas automatizadas y guion de demo local con tiempos medidos. Mostrar qué es emulación, qué se ejecuta directamente en Python y qué queda para AWS. Registrar brechas reales del diagrama como decisiones pendientes o justificadas.

| Identidad | Acceso previsto |
|---|---|
| Registro | Escribir o leer la reserva y firmar PUT de raw/ |
| Segmentación | Consumir ingesta, leer original, escribir segmentos y manifiesto, enviar a segmentos |
| Transcripción | Consumir segmentos, leer segmento y modelo si corresponde, escribir parcial y su estado, enviar a cierre |
| Cierre | Consumir cierre, leer parciales y catálogo, escribir processed/ y ejecutar las operaciones DynamoDB del publicador y control |
| Consulta | Leer control y resultados autorizados. Sin modificación de llamadas ni acceso a originales |
| ETL | Leer resúmenes de la tabla y escribir particiones analíticas. Reutilizar el rol de Glue |
| Operador interno | Ejecutar el job y las consultas del grupo de trabajo aprobado según la política existente |

Añadir únicamente los permisos de logs, cola y cifrado necesarios para cada rol. Separar el rol de despliegue de los roles de ejecución. Las restricciones por empresa deben verificarse también en el código del backend.

**Pruebas de aceptación**

- **C1** — carga válida A y lectura por supervisor A. Token ausente, vencido o de otra audiencia rechazado. Usuario de lectura no puede registrar y cliente de carga no obtiene resultados.
- **C2** — supervisor B solicita el ID de A y recibe la misma respuesta que ante un ID inexistente. Probar además cuerpo con empresa distinta, catálogos distintos y particiones separadas.
- **C3** — fallo reiterado termina en la DLQ correcta. Recuperación controlada completa solo los segmentos pendientes y deja un resultado. Alerta y trazabilidad verificables.
- **C4** — auditar Terraform, ensayar el recorrido sin sembrador, repetir B9 y comprobar que no aparecen datos privados en evidencias ni logs. Demostrar una denegación real donde sea compatible.
- **C5** — repetir la instalación en un entorno local limpio sin destruir el trabajo de otros. Registrar comandos, versión de Ministack, duración y resultado por capa.

**Feedback E3** — revisar el ensayo y las diferencias con el diseño. Antes de E4 presentar presupuesto estimado, cuenta y región previstas, recursos con cargos recurrentes y limpieza. Esperar el acuerdo del equipo para pasar a AWS.

### E4 · AWS real y entrega del examen

**Entrada** — E3 aceptada, alcance de nube y presupuesto acordados. La simulación local debe seguir funcionando independientemente.

- [ ] **E4.1 · Preparar el despliegue.** Usar raíz y estado separados. Verificar identidad y región con boto3 y cuenta permitida en Terraform. Rechazar credenciales ficticias y endpoints de emulación. Revisar el plan antes de aplicar. Estimar con tarifas vigentes y mediciones de E2, incluyendo logs, ECR, almacenamiento, autenticación, Glue, consultas y red. Una alerta de presupuesto no limita automáticamente el gasto.
- [ ] **E4.2 · Construir y desplegar.** Empaquetar handlers ZIP y preparar el dominio OAuth de Cognito. Validar acceso a Transcribe por rol de ejecución. Aprovisionar los módulos comunes y conectar analítica con `servicios_gestionados=true`. Verificar bloqueo público, cifrado, retención de logs, disparadores y roles. Probar la configuración real de Cognito, IAM, reintentos y DLQ.
- [ ] **E4.3 · Ejecutar B9 en AWS.** Registrar empresa y día, ejecutar Glue y consulta inicial, cargar una grabación nueva y seguirla por ID. Esperar cierre, ejecutar Glue nuevamente y consultar con Athena. Guardar ID de ejecución del job, ID de consulta y resultados saneados. Diferenciar tabla de DynamoDB de tabla del catálogo. Repetir controles de acceso antes de dar por validada la seguridad.
- [ ] **E4.4 · Preparar entrega.** README con instalación, comandos, variables sin secretos, diagrama final, diferencias justificadas, costos medidos o estimados claramente separados, preguntas de defensa y evidencia por ambiente. Comprobar que funciona desde un checkout limpio. No subir estados Terraform, planes, tokens ni grabaciones privadas a Git.
- [ ] **E4.5 · Cerrar costos.** Identificar recursos propios con etiquetas y estado. Revisar el plan de destrucción y acordar momento de limpieza con el equipo. Los buckets tienen protección contra vaciado implícito. Tratar objetos, versiones e imágenes de prueba de forma explícita sin tocar datos ajenos. Destruir el despliegue acordado y verificar inventario residual, logs, imágenes, IP y red. Distinguir recursos conservados a propósito de los pendientes de limpiar.

**Criterios D1–D4** — D1 despliegue automatizado reproducible, D2 transacción y consulta real con mismo ID, D3 evidencia de seguridad y defensa, D4 inventario y costos posteriores. Si falta acceso o un servicio falla, indicar prueba pendiente y causa. Un video de respaldo no acredita una ejecución en vivo.

**Guion propuesto de 20 minutos** — 0–3 min iniciar apply local y explicar las cinco capas. 3–8 min recorrer el audio en Ministack. 8–15 min mostrar AWS, Glue y Athena con una llamada nueva. 15–17 min evidenciar aislamiento o reintento. 17–20 min defensa. Ajustar tras cronometrar y adelantar procesos largos. Preparar respuestas sobre segmentación, costos, mensajes duplicados, última versión válida, IAM y límites de la emulación.

## 5. Verificación y trazabilidad

### Comandos que ya existen

Desde la raíz, con las dependencias de [pruebas](backend/requirements-test.txt) y [analítica](analitica/requirements-local.txt) instaladas en un entorno compatible. El último comando es una comprobación con ejemplos locales.

```sh
python -m unittest discover -s backend -p 'test_*.py' -v
terraform fmt -check -recursive analitica/infra
python analitica/empezar.py
```

Desde `analitica/`, después de E2, definir en la sesión `ENDPOINT`, `TABLA`, `BUCKET`, `EMPRESA` y `DIA` con las salidas locales y la fecha UTC de la llamada. El primer comando fija la referencia antes de subir el audio. Ejecutar el segundo después de configurar `CALL_ID` con el valor real y observar COMPLETED. Usar una partición sin cargas concurrentes.

```sh
python operacion/demostrar.py --modo ministack --endpoint "$ENDPOINT" --tabla-origen "$TABLA" --bucket "$BUCKET" --empresa "$EMPRESA" --fecha "$DIA"
python operacion/demostrar.py --modo ministack --endpoint "$ENDPOINT" --tabla-origen "$TABLA" --bucket "$BUCKET" --empresa "$EMPRESA" --fecha "$DIA" --call-id "$CALL_ID" --esperar-reclamo
```

**Interfaz de operación** — los comandos locales de E1 están en [README.md](README.md). Añadir un punto de entrada reproducible para verificar entorno, preparar paquetes, cargar audio, consultar estado y ejecutar la prueba integrada. Documentar parámetros para macOS y Windows. Fallar con código de salida distinto de cero al agotar una espera o incumplir una aserción. En E1 ejecutar `terraform -chdir=infra/ministack init`, `validate`, `plan` y `apply` en esa misma raíz con las variables locales documentadas. Revisar formato de los módulos nuevos y ejecutar las regresiones existentes en cada etapa.

### Matriz de cobertura del hito

| Evaluación | Pruebas y evidencia mínima |
|---|---|
| Rigor técnico | A1 y C5, formato, validación, plan y apply reproducibles. Código modular en Git |
| Seguridad e IAM | A3–A4, C1–C4 y D3. Políticas aplicadas, prueba positiva y negativa, distinción entre simulación y nube |
| Migración | No aplica mientras el destino siga siendo AWS. Cualquier cambio de proveedor requiere revisar el alcance |
| Demo e IaC | A2, B1–B9, C5 y D1–D2. Misma llamada trazable desde la carga hasta la consulta en cada ambiente |
| Defensa y operación | Guion cronometrado, evidencia de resultados nuevos y fallos recuperados, costos y limpieza D3–D4 |

### Diferencias que deben resolverse antes del examen

| Tema | Diseño previo | Propuesta para validar con el equipo |
|---|---|---|
| Fuente del ETL | S3 procesado → Glue | Mantener el ETL existente desde DynamoDB. S3 conserva transcripción y artefactos. Explicar la versión vigente |
| SQL local | Glue y Athena en el diseño AWS | SQLite sobre Parquet en Ministack. Mostrar explícitamente el motor. Glue y Athena reales en E4 |
| Red | VPC, subredes y endpoints | Comparar en E3 la topología original con Lambda sin VPC propia. Decidir según conectividad y costo antes de aplicar en E4 |
| Tablero | QuickSight | La consulta SQL cubre el requisito analítico. Decidir con el equipo si conservar el tablero antes de activar un servicio de pago |
| Modelo | Whisper por segmentos | Whisper en CPU local. Amazon Transcribe en AWS, con verificaciones mediante SQS |

## 6. Coordinación de agentes y revisión adversarial

**Configuración solicitada** — coordinador actual, implementadores `gpt-6.2-sol` con esfuerzo bajo para tareas acotadas o medio para integración, revisor independiente `gpt-6.2-sol` con esfuerzo alto. Usar solo los agentes necesarios y disponibles, hasta tres subagentes simultáneos en esta sesión. Reservar el revisor para después de integrar. Si una sesión futura no dispone del modelo o de delegación, explicitar el cambio de cobertura. No presentar una autorrevisión como independiente.

| Etapa | Sol A | Sol B | Sol C si aporta trabajo independiente |
|---|---|---|---|
| E1 | Raíz y recursos Terraform | API y registro Python | Cliente y pruebas de contrato |
| E2 | Segmentación, modelo y empaquetado | Cierre, reglas y publicación | Integración y pruebas de reentrega |
| E3 | Identidad, roles e IaC | Autorización en funciones | Casos entre empresas y ensayo |
| E4 | Infraestructura y plan de costos | Imagen y empaquetado | Guion y evidencias de entrega |

El coordinador asigna rutas exclusivas y designa un único responsable de los archivos compartidos. Es el único que integra cambios, actualiza este registro, opera un estado Terraform compartido y coordina acciones de nube. Los demás trabajan con contratos definidos, sin aplicar infraestructura concurrentemente. Dar al agente solo el contexto necesario para reducir costo y evitar duplicación.

**Plantilla de encargo de implementación**

> Lee SPEC.md, tarea [ID], contratos aplicables y archivos [rutas]. Trabaja exclusivamente en [rutas asignadas]. Entrega [resultado observable] con pruebas [IDs]. Respeta el entorno de la etapa. No avances a otra tarea ni cambies contratos compartidos unilateralmente. Indica archivos modificados, comandos, resultados, supuestos y bloqueos. Si necesitas un cambio en otro módulo, informa al coordinador.

**Plantilla para el revisor independiente**

> Revisa la etapa [E] desde un contexto nuevo, en modo de solo lectura sobre el código. Compara la base [referencia] con todos los cambios actuales, incluidos archivos nuevos relevantes. Usa esta especificación, la pauta y el diseño disponibles. No dependas del resumen de los implementadores. Busca ejemplos que contradigan los criterios de aceptación con pruebas locales controladas. Examina mensajes duplicados, cortes entre persistir y notificar, identidad, estados tardíos, permisos excesivos, errores de despliegue, costos y afirmaciones sin evidencia. No uses recursos reales ni ejecutes operaciones destructivas. Por hallazgo entrega severidad, archivo y línea, requisito, reproducción o razonamiento, impacto y prueba de regresión propuesta. Distingue hechos, riesgos e incógnitas. Si no encuentras fallas, indica pruebas realizadas y cobertura faltante.

**Tratamiento de hallazgos**

- **Crítico** — exposición entre empresas, pérdida de datos, ejecución en cuenta equivocada o cargos fuera del alcance aprobado. Detener la operación afectada y corregir.
- **Alto** — camino principal roto, duplicados, resultado incompleto publicado, permisos críticos o evidencia inválida para un requisito de la etapa. Corregir antes de solicitar cierre.
- **Medio o bajo** — documentar impacto, prioridad y resolución propuesta. Si se aplaza, dejar constancia del acuerdo y de la etapa responsable.

El coordinador reproduce o contrasta los hallazgos, corrige los confirmados, añade regresiones y solicita al revisor comprobar los puntos críticos o altos. Si hay desacuerdo, registrar evidencia y resolución. No declarar una etapa lista con hallazgos críticos o altos abiertos. Informar bloqueos aunque impidan cerrar la etapa.

## 7. Registro de entregas y feedback

Para retomar el proyecto localizar la primera etapa sin aceptar. Si está esperando feedback, presentar lo pendiente al equipo antes de avanzar. No confundir un visto bueno de una tarea con autorización para pasar a AWS.

| Etapa | Estado | Evidencia / revisión | Decisión del equipo |
|---|---|---|---|
| E1 | Verificada localmente | A1–A4 aprobadas, revisión independiente realizada | Equipo indicó seguir a E2 |
| E2 | Verificada localmente | B1–B9, revisión independiente y regresiones | Equipo indicó seguir a E3 |
| E3 | Verificada localmente | [C1–C5 y revisión](docs/ENSAYO-E3.md) | Esperando feedback |
| E4 | Reservada para el final | D1–D4 pendientes | Pendiente |

Copiar esta ficha al cerrar cada etapa o registrar un bloqueo relevante.

```text
Etapa, fecha y referencia de código
Objetivo demostrado y archivos modificados
Entorno, versiones y comando exacto para reproducir
Pruebas por ID — aprobadas / fallidas / no ejecutadas, con motivo
Evidencia saneada — ID de llamada, conteos, duración y ubicación
Revisión independiente — hallazgos, correcciones y nueva verificación
Diferencias con la especificación y decisiones que necesita el equipo
Feedback recibido, ajustes y aceptación explícita
Próxima tarea habilitada
```


### E1 · 11 de diciembre de 2026 · Revisión sobre la base 9710ac2

**Resultado** — la API registró una llamada, el PUT guardó su WAV y S3 emitió el evento que quedó disponible en SQS. Sin consumidor en E1. No se utilizaron servicios de AWS real.

- Entorno nuevo y aislado en `.venv`, Python 3.11.15, boto3 1.43.106, Ministack 1.5.36 con AUTH activo en `127.0.0.1:4567`, Terraform 1.16.0 y proveedor 5.100.0. Ejecutor local de procesos, sin dependencia del laboratorio anterior. La función declara Python 3.12 para Lambda y en este ensayo la ejecutó el intérprete local. No se probó Windows.
- Reproducción en [README](README.md). Infraestructura en `infra/ministack` e `infra/modulos/llamadas`, registro en `backend/registro.py` y operación con `scripts/local.py` y `scripts/ingesta.py`.
- **A1** — validación y formato correctos. Apply de 24 recursos, 0 modificaciones y 0 eliminaciones. Segundo plan sin cambios. Las colas y sus políticas tardaron unos 75 segundos en conjunto.
- **A2** — `python scripts/ingesta.py --verificar` creó `36a03e60-8ec3-4603-9e5c-886b0cc5434e`. POST 202, mismo ID al repetir, reserva e índice en DynamoDB, PUT 200, contenido idéntico y ObjectCreated para `raw/empresa_a/36a03e60-8ec3-4603-9e5c-886b0cc5434e/original.wav`. Inspección sin consumir la cola.
- **A3** — 403 al alterar Content-Type firmado, 409 al cambiar metadatos, 412 en el segundo PUT. Original intacto. Ningún aviso de la clave fuera de raw/ en la ventana de cinco segundos.
- **A4** — empresa inyectada 400, exceso de tamaño 413 y formato no admitido 415, sin URL. Pasaron 21 pruebas de backend y 4 de aislamiento.
- **Revisión adversarial** — el revisor Sol detectó que las firmas se aceptaban sin validación por defecto. Verificó en código la activación de AUTH y la prueba negativa, posteriormente aprobada en la ejecución integrada. Se aislaron perfiles, persistencia y Docker, se verificaron servicios de logs y STS, se añadió registro estructurado sin URL y se corrigió la diferencia del segundo plan con logs explícitos de API Gateway.
- **Pendiente del equipo** — probar una carga propia, confirmar formato y límites, y dar feedback antes de E2. La identidad es fija hasta E3. No se ha medido Whisper ni probado autorización multiempresa.


### E2 · 11 de diciembre de 2026 · A la espera de feedback

**Resultado** — Terraform conectó los consumidores de ingesta, transcripción y cierre y el GET de seguimiento. Las cinco capas se probaron en Ministack con la API y colas reales del simulador. El ETL por lotes se activa desde el comando del operador. No se desplegó nada en AWS. La cuenta futura será personal, ver [preparación](docs/PREPARAR-AWS.md).

- Reproducción desde la raíz según [README](README.md), con Python 3.11, FFmpeg 8.1.2, faster-whisper 1.2.1, CTranslate2 4.9.2 y Whisper Base multilingüe en CPU int8. La revisión y los SHA-256 están en [el preparador](scripts/modelo.py). Pesos locales de unos 148 MiB, ZIP de código de 68 KiB. El ejecutor Python lee el modelo desde el host, sin imagen Docker en E2. ECR e imagen de nube se miden en E4.
- Cambio solicitado por el equipo — dos segundos de contexto antes y después de cada corte, con ventanas de hasta 30 segundos y preferencia por pausas. Los campos start_ms y end_ms describen el núcleo lógico. El manifiesto almacena inicio, fin, antes y después en muestras de 16 kHz. La unión usa marcas por palabra y coincidencias cercanas al límite, con tolerancia de 350 ms.
- Prueba local de CPU con voz Paulina de macOS, texto ficticio de facturación. WAV de 7,416 s procesado en 1,83 s en frío y 0,89 s en caliente. Cinco repeticiones en 42,082 s generaron ventanas de 28,936 y 17,146 s en 2,65 s, pico del proceso 482 MiB. Valores de un ensayo sin colas. WAV intermedios en memoria y ninguna escritura temporal de segmentos en el handler. Se observó una confusión puntual entre «y» y «sin» en el audio largo. No se ha medido precisión con grabaciones reales.
- B1–B3 comprobados con pruebas de texto y B1 además con audio. B4–B8 comprobados con Moto y fallos inducidos, incluidos índices repetidos y desordenados, publicación interrumpida, conservación de v1, conflicto, WAV inválido y duración excesiva. 54 pruebas de backend y 4 de aislamiento aprobadas. Regresiones A2–A4, formato y validate aprobados. Último plan sin diferencias.
- B9 — comando `python scripts/demo.py --audio infra/ministack/build/varios.wav --esperar-reclamo`. ID `4f9a3fd5-39fd-4db6-bd50-8a2c8d008e67`, tema facturación, frase «cobraron dos veces» detectada 5 veces. SQLite sobre Parquet pasó de 3 llamadas y 2 reclamos a 4 y 3. Tras reentrega se mantuvieron 4 y 3 con el ID una vez y versión 1. Los valores son específicos de esa ejecución.
- Revisión independiente Sol — se corrigió la deriva de relojes en cortes y la pérdida de palabras cuando ambos lados reconocían una frase anterior. Se probaron ±20 ms, «Su saldo vence» y repeticiones legítimas. B9 revisa mensajes invisibles, DLQ, igualdad de GET y SQL. Se corrigió la colisión S3 de distinto tamaño. El rol incluye lectura acotada al prefijo de parciales. El comportamiento ante objetos ausentes debe verificarse con IAM efectivo en E3 y AWS en E4.
- Límites — identidad local fija, SDK de prueba, sin aislamiento efectivo acreditado. En E3 falta conciliar fallos persistentes que agoten reintentos y alertar por DLQ. Hasta entonces un fallo persistente puede dejar el intento en estado intermedio. La versión anterior sigue disponible. Esperar la decisión del equipo antes de E3.

### E3 · Resultado del ensayo y cambio de motor

- Verificados C1–C5 con dos empresas, JWT, denegaciones, DLQ, cierres concurrentes, B9 y estado nuevo de Terraform. Ver [guion y límites](docs/ENSAYO-E3.md), [IAM](infra/IAM.md) y [recuperación](docs/RECUPERACION.md).
- Revisión adversarial de la cola compartida. Se corrigieron el salto de verificaciones y la carrera entre éxito y vencimiento. Se añadieron pruebas de ambos casos, de envío interrumpido y de conflicto de trabajo. El revisor confirmó las correcciones.
- El equipo autorizó cambiar el motor en AWS. La implementación de la ruta gestionada se validó con dobles de prueba y planes simulados. No se desplegó en AWS. El acceso real, la calidad de Transcribe y el costo siguen pendientes de E4.
