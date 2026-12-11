# Traspaso para el equipo

**Resultados:** una consulta reproducible para mostrar si un reclamo que acaba de procesarse aparece una vez en los resultados de su empresa y día. El módulo incluye el código y el recorrido de integración. La prueba sin backend usa datos ficticios. Para la evaluación se consulta la llamada generada en vivo.

## Joaquín: qué debe escribir

Implementación del publicador: [backend/resultados.py](../../backend/resultados.py).
Ver [integración y pruebas](../../backend/README.md). Aún debe invocarse desde el
procesamiento real de audio, que no está incluido en este repositorio.

Una fila de **resultado de la llamada completa**, después de terminar el procesamiento. Ejemplo de atributos lógicos (JSON normalizado, no el envoltorio de tipos de AWS CLI):

    {"tipo":"llamada","company_id":"empresa_a","call_id":"ID-generado-por-el-backend","fecha":"2026-12-01","version":1,"estado":"COMPLETED","categoria":"reclamo","tema":"facturación"}

- En la demo, sustituye ID, empresa, categoría, tema y fecha por los datos reales. La fecha AAAA-MM-DD corresponde al día UTC de la llamada, no al día de ejecución. La empresa procede de la identidad autorizada.
- El identificador se conserva en los reintentos. La versión es un número entero positivo (primera versión: 1). Aumenta si se publica un análisis nuevo. Repetir los mismos campos de una versión no cambia el conteo; dos resultados distintos completos para la misma versión son un conflicto.
- Categoría: consulta, reclamo, solicitud, mixta o indeterminada. Si no se pudo identificar un tema de una llamada completa, usar un valor explícito como Tema no identificado. Los estados pendiente/fallida (también PENDING, FAILED, IN_PROGRESS) no entran en analítica. Se aceptan COMPLETED y completada.
- Si la tabla también contiene segmentos u otras entidades, usa tipo=llamada en el resumen, tipo=segmento en los fragmentos y una marca distinta en los demás registros. En una tabla exclusiva de resúmenes de llamada, tipo se puede omitir. La clave física de DynamoDB puede ser diferente; analítica filtra atributos. Si usas category, tenant_id o una fecha con hora, normaliza al escribir el resumen; si prefieres adaptar en el ETL, recuerda cambiar también el filtro de leer_dynamo si cambias company_id/fecha en la tabla.
- La tabla que consumirá el ETL debe conservar el último resultado válido de una llamada si falla su primer reproceso, especialmente si aún no se publicó un Parquet. Fecha e identidad de la llamada son inmutables para este bloque.

## Bastián: qué debe conectar

Usa infra/modulo desde el Terraform del equipo o, para una cuenta aislada y una tabla ya existente, la raíz infra/aws. No uses ambos sobre los mismos recursos. La tabla de ensayo no sustituye la del backend. Revisa infra/LEEME.md. Comparte el **entorno, región, tabla de origen, bucket, y en AWS los outputs glue_job_name, athena_database, athena_table, athena_workgroup**. No compartas claves ni valores de sesión. Los nombres de catálogo y DynamoDB son distintos.

## Operador: qué haces el día de la demo

Prepara la sesión donde corre el backend y un terminal para la consulta. Desde la carpeta analitica, con la .venv del README y datos del entorno:

**Ministack:**

    $endpoint = 'http://127.0.0.1:4566'
    $tabla = Read-Host 'Tabla DynamoDB del backend local'
    $bucket = Read-Host 'Bucket de analítica del backend local'
    $empresa = Read-Host 'Empresa del audio'
    $dia = Read-Host 'Fecha UTC del audio AAAA-MM-DD'
    $base = @('--modo','ministack','--endpoint',$endpoint,'--tabla-origen',$tabla,'--bucket',$bucket,'--empresa',$empresa,'--fecha',$dia)
    .\.venv\Scripts\python.exe operacion/demostrar.py @base

Anota el conteo inicial. Registra y sube por el mecanismo del backend **una grabación nueva**, que en su catálogo clasifique como reclamo para esa empresa. Copia el call_id real y espera la escritura del resultado COMPLETED en DynamoDB. No ejecutes ensayo/sembrar.py. Con la misma sesión:

    $id = Read-Host 'call_id registrado al subir el audio'
    .\.venv\Scripts\python.exe operacion/demostrar.py @base --call-id $id --esperar-reclamo

Se aceptan los resultados si la llamada aparece una vez y los reclamos suben en uno (en una empresa/día sin otras transacciones concurrentes). Se lee una tabla del simulador, se publica en S3 local y se usa SQL local sobre ese Parquet. Si la grabación usada genera una consulta y no un reclamo, verifica su presencia sin --esperar-reclamo: debería subir el total, no los reclamos.

**AWS — Glue y Athena de la cuenta del curso:** abre una sesión con el perfil AWS autorizado del equipo; no uses los endpoints ni las credenciales del simulador. Reemplaza los valores de los siguientes parámetros por los outputs de la infraestructura desplegada. Es válido usar otro terminal para seguir la transacción mientras inicia Glue.

    $region = Read-Host 'Región'
    $perfil = Read-Host 'Perfil AWS del operador'
    $job = Read-Host 'glue_job_name'
    $db = Read-Host 'athena_database'
    $tablaA = Read-Host 'athena_table'
    $workgroup = Read-Host 'athena_workgroup'
    $empresa = Read-Host 'Empresa del audio en AWS'
    $dia = Read-Host 'Fecha UTC del audio'
    $baseAWS = @('--modo','aws','--region',$region,'--perfil',$perfil,'--job',$job,'--base',$db,'--tabla-catalogo',$tablaA,'--workgroup',$workgroup,'--empresa',$empresa,'--fecha',$dia)
    .\.venv\Scripts\python.exe operacion/demostrar.py @baseAWS

Después de subir el audio y de que se guarde el resultado **en ese mismo entorno**:

    $id = Read-Host 'call_id real de la transacción en AWS'
    .\.venv\Scripts\python.exe operacion/demostrar.py @baseAWS --call-id $id --esperar-reclamo

El comando inicia el job, espera SUCCEEDED y entonces lanza una consulta Athena. Para consultar una partición ya publicada sin repetir el job, añade --solo-consulta. Guarda el JobRunId, QueryExecutionId, empresa, fecha, ID de llamada, conteos y motor. No mezcles evidencia de local con AWS. Si el objetivo es mostrar el cambio en vivo, el estado anterior de esa partición se puede preparar antes del turno para que sólo una ejecución de Glue sea necesaria durante los 20 minutos. Cronometra una ejecución antes y no prometas tiempos.

## Qué alcanza a probar cada paso

| Comprobación | Datos | Motor y evidencia |
|---|---|---|
| empezar.py | Dos listas JSON ficticias | Transformación real y SQL local; verifica conteos exactos. |
| empezar.py --parquet | Mismos ejemplos | Escritura y relectura local de Parquet, más consulta SQL local. |
| ensayo_ministack.py | Siembra ficticia local y aislada | Terraform de prueba; lectura DynamoDB local, publicación en S3 local y SQL en SQLite sobre el objeto. |
| demostrar.py en Ministack | Salida real del backend al subir el audio | Analítica sobre esa llamada real; el modo predeterminado no acredita Glue ni Athena. |
| demostrar.py en AWS | Salida real del backend en AWS | Ejecución del Glue job y consulta Athena con sus IDs; cuenta/roles reales del equipo. |

### Si algo no cuadra

- **Hay cero llamadas pero el job terminó:** verifica misma empresa, día UTC, tipo de registro, nombres y estado de la fila origen. La fecha del PC podría diferir de la de la grabación. Vuelve a ejecutar después de confirmar la escritura.
- **El conteo no sube pero el ID aparece:** determina si es una reentrega de la misma llamada o si su categoría verdadera es otra.
- **Glue no inicia o Athena deniega el acceso:** separa rol de ejecución del job de permisos del operador sobre workgroup, catálogo, ubicación de datos y resultados. Usa los IDs reales de ejecución para diagnosticar. No reemplaces datos faltantes con un ejemplo.
- **Un intento anterior falló:** solo un escritor por empresa/día en esta demo. El ETL conserva publicaciones válidas; no borra bajas ni procesa borrados. El scan paginado de una tabla tranquila sirve para la demo; no supone una foto transaccional si otros procesos escriben al mismo tiempo.
