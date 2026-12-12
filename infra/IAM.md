# Auditoría de permisos del hito 3

## Identidad y frontera de acceso

El [autorizador REST](modulos/llamadas/identidad.tf) confía en un único pool Cognito con altas administrativas. Los dos clientes M2M pueden solicitar `llamadas/carga` por credenciales de cliente. GET requiere el scope `aws.cognito.signin.user.admin` que emite el flujo de autenticación del usuario. Ese scope por sí solo no concede acceso a los registros. El [backend](../backend/identidad.py) comprueba el emisor, el tipo y vigencia del token, el cliente, la operación y, para lectura, un único grupo autorizado. La empresa procede de esa configuración. Los usuarios no reciben roles de AWS.

Las políticas de invocación de registro y consulta permiten a API Gateway invocar el POST o GET correspondiente de esta API y etapa. Las tres funciones internas consumen SQS con lote de uno. El rol empleado por el operador de despliegue no se asigna a las funciones. En AWS hay que evitar otorgar a usuarios finales permisos de invocación directa de Lambda que eludan el autorizador. Los secretos M2M generados quedan en el estado Terraform y requieren el mismo resguardo que una credencial. Los outputs solo exponen identificadores de Cognito.

## Matriz de ejecución

Cada Lambda confía solo en `lambda.amazonaws.com`. Puede crear streams y publicar eventos en su grupo de logs con retención de 7 días. La tabla y el bucket de llamadas son exclusivos del módulo. Los prefijos que terminan en `/*` permiten múltiples empresas y versiones. El aislamiento entre empresas se prueba además en el backend.

| Rol | DynamoDB | S3 | SQS |
| --- | --- | --- | --- |
| Registro | GetItem y PutItem | PUT firmado en raw/ | Sin acceso |
| Segmentación | GetItem, PutItem y UpdateItem | Leer raw/ y, con Whisper, leer y escribir segments/ | Consumir ingesta, enviar a segmentos |
| Transcripción | GetItem y UpdateItem | Leer y escribir partials/, listar ese prefijo y leer segments/ con Whisper | Consumir segmentos, enviar a cierre |
| Cierre | GetItem, PutItem y UpdateItem | Leer partials/, leer y escribir processed/ | Consumir cierre. En AWS, StartJobRun y GetJobRuns acotados al job de Glue del proyecto |
| Consulta | GetItem | Leer processed/ para devolver campos permitidos | Sin acceso |

La relectura de objetos de salida permite comprobar escrituras idempotentes. Consumir una cola implica ReceiveMessage, DeleteMessage y GetQueueAttributes. La cola de ingesta permite envíos de S3 solo desde el ARN y cuenta del bucket. Cada DLQ restringe sus orígenes con `byQueue`. Los buckets tienen bloqueo público y SSE-S3, sin claves KMS de cliente.

El [rol del ETL](../analitica/infra/modulo/main.tf) gestionado confía en Glue, con lectura de la tabla, del script y de las particiones, escritura de Parquet y permisos de logs. El [documento de operador](../analitica/infra/modulo/outputs.tf) acota Glue, el grupo de Athena, el catálogo, las particiones y las salidas de consulta. Solo se genera en el entorno gestionado. En local el ETL y la consulta corren en Python. La cuenta de despliegue, la asignación del operador interno y su validación en AWS corresponden a E4.

## Motor gestionado

El módulo común admite `transcription_provider = "transcribe"` con `entorno_registro = {}`. Se inyecta `TRANSCRIPTION_PROVIDER` en las cinco funciones. Una precondición impide activar Transcribe en presencia de `LOCAL_ENDPOINT` o `PUBLIC_ENDPOINT` de Ministack. El rol de transcripción sustituye el acceso a segments/ por lectura de raw/ y lectura y escritura de transcribe/. Puede reenviar verificaciones a la misma cola de segmentos. Las consultas GetTranscriptionJob se restringen a trabajos con prefijo `h3-` en la cuenta y región de la tabla. El código comprueba el nombre derivado de la salida y la ubicación del audio.

StartTranscriptionJob es la excepción a la regla de ARN específico. La [tabla de autorización de Transcribe](https://docs.aws.amazon.com/service-authorization/latest/reference/list_transcribe.html) no define tipo de recurso para esa acción. La política admite `Resource = "*"` únicamente para iniciar un trabajo, con condiciones obligatorias de región, bucket de salida y clave bajo transcribe/. Esta modalidad se prueba con planes simulados. La raíz local usa Whisper.

## Reproducción y límites

Desde la raíz del proyecto, con Terraform reciente que soporte `override_during = plan` (probado con 1.16.0), se pueden reutilizar los proveedores instalados en la raíz local. El siguiente ensayo copia solo el módulo y el lock de proveedores a un directorio temporal. No lee el estado de la demo.

```sh
prueba=$(mktemp -d)
cp -R infra/modulos/llamadas/. "$prueba/"
cp infra/ministack/.terraform.lock.hcl "$prueba/"
terraform -chdir="$prueba" init -backend=false -plugin-dir="$PWD/infra/ministack/.terraform/providers" -lockfile=readonly
terraform -chdir="$prueba" test
```

Los tres planes verifican la modalidad Whisper, el uso de la cola compartida y los permisos de Transcribe, y el rechazo de la combinación de Transcribe y el endpoint local.

Con la demo local aprovisionada y el entorno Python activo, ejecutar la auditoría desde la raíz del proyecto.

```sh
python infra/ministack/auditar_iam.py --puerto 4567 --prefijo h3-integrado
```

La prueba consulta GetRole y SimulatePrincipalPolicy en loopback con credenciales ficticias. Para cada uno de los cinco roles evalúa tres acciones sobre cinco prefijos. Se esperan 11 permisos y 64 denegaciones. La prueba no crea usuarios ni modifica objetos. Una decisión simulada comprueba la política instalada, pero no demuestra que el ejecutor local de Lambda asuma ese rol o que S3 aplique la denegación en una petición real. Los rechazos de API Gateway y del backend son controles independientes. En E4 se debe repetir el ensayo con identidades de prueba, objetos sintéticos y comprobaciones reales de IAM, sin conceder a las funciones permisos para asumir otros roles.
