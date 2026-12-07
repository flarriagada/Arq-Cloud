# Cómo mostrar la consulta final

El comando consulta una empresa y un día. Primero anota el total y el número de reclamos. Después de que el backend y el ETL hayan publicado la llamada, repite la consulta con el mismo filtro y añade el identificador nuevo. Así se observa qué llamada entró realmente en el conteo. Si antes ya hay registros, no supongas un total específico. En un ensayo sin tráfico concurrente, un reclamo nuevo debe incrementar en uno tanto el total como los reclamos.

Ejecuta desde la carpeta `analitica`. En los ejemplos, reemplaza los textos entre `< >` por las salidas reales de Terraform y los datos de tu caso. La fecha es el día UTC de la llamada (no necesariamente el día en que corres el ETL). Para AWS o Ministack el intérprete necesita boto3/botocore actuales; los modos Parquet también requieren pyarrow.

## A. Consultar con Athena en AWS

    python operacion/consultar.py --modo aws --region <region> --base <base_glue> --tabla <tabla_glue> --workgroup <grupo> --empresa <empresa> --fecha <AAAA-MM-DD>

Después del ETL, ejecuta el mismo comando con `--call-id <id_nuevo> --esperar-reclamo`. Usa `--perfil <nombre>` si las credenciales temporales del operador están en un perfil específico. La tabla que se pasa aquí es la **tabla analítica de Glue**, no la tabla de origen DynamoDB. Terraform debe haber configurado la ubicación de resultados del grupo. El operador debe estar autorizado para ejecutar/consultar Athena y leer los datos, metadatos y resultados. Este script interno no implementa autorización de usuarios empresariales.

La salida identifica el motor y el QueryExecutionId. Se solicita una ejecución nueva sin reutilización de resultados. Si el cliente deja de esperar tras 90 segundos, comprueba ese ID; no declares que la ejecución falló o terminó sin revisar su estado. `--timeout 180` cambia la espera. La consulta no crea tablas ni despliega servicios.

## B. Consultar con Athena si la versión local lo implementa

Añade el endpoint real del simulador; nunca usa las credenciales del perfil AWS.

    python operacion/consultar.py --modo ministack --endpoint http://localhost:<puerto> --region <region> --base <base_glue_local> --tabla <tabla_glue_local> --workgroup <grupo_local> --empresa <empresa> --fecha <AAAA-MM-DD> --call-id <id_nuevo> --esperar-reclamo

La respuesta debe incluir conteos coherentes con la transacción y el ID esperado. Si el emulador solo tiene metadatos de Athena o no interpreta la proyección de particiones, este resultado no valida el motor. Usa el siguiente mecanismo local y deja constancia de cuál ejecutaste.

## C. Leer el Parquet generado en S3 de Ministack y consultar con SQL local

    python operacion/consultar.py --modo ministack-parquet --endpoint http://localhost:<puerto> --region <region> --bucket <bucket_analitico_local> --empresa <empresa> --fecha <AAAA-MM-DD> --call-id <id_nuevo> --esperar-reclamo

Este modo recupera el objeto exacto publicado por el ETL desde S3 local y ejecuta el mismo SELECT con SQLite. No usa Athena, Glue ni los ejemplos JSON. Si no hay partición inicial, ejecuta primero el ETL para esa empresa y fecha. Un error de objeto inexistente no acredita un conteo cero.

## D. Practicar sin servicios con un archivo Parquet en disco

    python operacion/consultar.py --modo parquet --archivo "<ruta>/curated/company_id=empresa_a/fecha=2026-12-01/llamadas.parquet" --empresa empresa_a --fecha 2026-12-01

Respeta los nombres de las carpetas: la empresa y la fecha se recuperan de la partición; no están dentro de cada fila. En este modo no se puede consultar otra empresa «cambiando la etiqueta» sin que coincida el archivo.

## Qué significa un resultado

- **Llamadas completadas**: cantidad de filas de resultados vigentes de la empresa y el día solicitados. El ETL se encarga de filtrar y deduplicar.
- **Reclamos**: filas cuya categoría es exactamente `reclamo`.
- Si proporcionas `--call-id`, el comando termina con código de error si encuentra cero o varias filas con ese ID.
- Con `--esperar-reclamo`, además exige que la fila con ese ID sea un reclamo. Para una llamada de otra categoría omite esta opción; sigue pudiendo verificar la presencia.
- Los modos locales identifican el motor SQL usado. Para acreditar el comportamiento de Athena en AWS, usa y documenta el modo AWS desde la cuenta del equipo.
