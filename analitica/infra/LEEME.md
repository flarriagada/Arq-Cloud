# Infraestructura del bloque analítico

El directorio contiene dos raíces Terraform con estados distintos y un módulo común. Ejecutar desde la carpeta analitica, conservando src/ junto a infra/. No desplegar ambas raíces contra un mismo conjunto de recursos.

| Raíz | Qué crea | Fuente |
|---|---|---|
| infra/ministack | Por defecto: tabla de ensayo y bucket de analítica dedicados. | Tabla de prueba h3-ensayo-resultados; clave company_id + registro_id. Las credenciales test y endpoints locales se configuran sólo en esta raíz. |
| infra/aws | Bucket nuevo y privado con bloqueo de acceso público y SSE-S3, script ETL, rol mínimo Glue, job, tabla de catálogo y grupo de trabajo Athena. | Tabla de resultados existente en la región y cuenta indicadas; la consulta por nombre no crea ni cambia la tabla. |
| infra/modulo | Componente reutilizable para el Terraform oficial del equipo. | El módulo del backend entrega el nombre y ARN de su tabla, sin crear otra. |

## 1. Ensayo aislado en Ministack

Escribe **el endpoint real de tu instalación** y mantenlo en la sesión. Suponiendo PowerShell:

    $env:TF_VAR_endpoint = Read-Host 'Endpoint de Ministack desde tu PC'
    terraform -chdir=infra/ministack init
    terraform -chdir=infra/ministack validate
    terraform -chdir=infra/ministack plan -out=ensayo.tfplan
    terraform -chdir=infra/ministack apply ensayo.tfplan
    terraform -chdir=infra/ministack output -raw source_table
    terraform -chdir=infra/ministack output -raw analytics_bucket

La tabla almacena **resultados** de ensayo. No siembres los ejemplos en la tabla de trabajo del equipo. La importación proporciona registro_id además de los campos analíticos. Las dos filas que representan distintas versiones deben tener claves registro_id distintas si necesitan coexistir; una reentrega idéntica no necesita dos filas lógicas.

Aquí el cliente Python utiliza DynamoDB/S3 locales. Esto no demuestra que Glue ejecute un job ni que Athena realice consultas. Para **ensayar esas APIs localmente sólo si la versión del curso las implementa**, activar servicios_gestionados y especificar endpoint_desde_job (dirección del simulador vista desde dentro del job, que puede ser distinta de la del PC). Incluso si el apply crea la definición del job y el catálogo, comprueba por separado la ejecución y la consulta. Si hay un error NotImplemented, registra la operación concreta; no lo cuentes como evidencia de nube.

## 2. Ejecución real con el equipo

La raíz AWS no tiene claves simuladas ni endpoints locales. Verificar identidad de AWS CLI, perfil del curso y ausencia de variables globales AWS_ENDPOINT_URL o AWS_ENDPOINT_URL_* que redirijan a Ministack. Para AWS usar otro shell y estado. Introducir las cuatro variables con la región del curso, el ID de cuenta previsto, un nombre globalmente único para el nuevo bucket y la tabla de resultados del backend.

    $env:TF_VAR_region = Read-Host 'Región de AWS'
    $env:TF_VAR_cuenta_esperada = Read-Host 'ID de cuenta AWS del curso'
    $env:TF_VAR_bucket = Read-Host 'Nombre único para un bucket nuevo'
    $env:TF_VAR_tabla = Read-Host 'Tabla real de resultados de llamadas'
    $env:AWS_DEFAULT_REGION = $env:TF_VAR_region
    aws sts get-caller-identity
    terraform -chdir=infra/aws init
    terraform -chdir=infra/aws validate
    terraform -chdir=infra/aws plan -out=analitica.tfplan
    terraform -chdir=infra/aws apply analitica.tfplan

La identidad que despliega requiere permisos de creación sobre estos servicios e iam:PassRole limitado al rol Glue. Los ejecutores del job y de las consultas requieren permisos diferentes a los del job. Una plantilla JSON para **la identidad interna de demo** queda disponible con terraform -chdir=infra/aws output -raw demo_operator_policy_json, sin asignación automática. No es una interfaz de consulta para clientes externos. Si Lake Formation controla el catálogo, además del IAM deberán otorgarse los permisos de datos correspondientes en ese entorno. La opción del job --additional-python-modules instala pyarrow==17.0.0 y requiere acceso al repositorio de paquetes; fijar el perfil/red del curso antes del ensayo, y comprobar glue:GetJobRun=SUCCEEDED. El script usa Python Shell 3.9 y únicamente lecturas de la tabla de resultados: no necesita permisos para audios.

El job se ejecuta bajo demanda con --empresa y --fecha. No se crea un calendario de procesamiento diario: la demostración dispara el mismo trabajo para una empresa y día concretos. La tabla de Athena proyecta las dos particiones (empresa y fecha). Incluir SIEMPRE igualdad con valores literales en **ambos** campos; no hace falta crawler ni registrar particiones. La salida de consulta va a resultados-athena/ y no contamina curated/. Sólo se procesan grabaciones con resultado final disponible.

## 3. Integración en el Terraform del repositorio

Bastián puede apuntar directamente al módulo en el root compartido; por ejemplo, si el directorio Terraform del equipo es hermano de analitica/:

    module "analitica" {
      source                = "../analitica/infra/modulo"
      prefijo               = "hito3-llamadas"
      bucket                = var.bucket_analitica
      tabla                 = aws_dynamodb_table.resultados.name
      tabla_arn             = aws_dynamodb_table.resultados.arn
      servicios_gestionados = true
    }

Sustituir las referencias a la tabla por los recursos/outputs existentes, y el prefijo y bucket por los elegidos. El módulo hereda el proveedor del entorno. Para el simulador tener en cuenta los parámetros de su raíz de ejemplo. Esta opción se elige **en vez de** aprovisionar los mismos recursos con la raíz AWS independiente. Mantener la relación entre infra/modulo y src/etl.py o adaptar local.script_path. Al ejecutar por primera vez, versionar el archivo de bloqueo de proveedores aprobado por el equipo, nunca los estados, planes o credenciales. El bucket tiene force_destroy=false porque puede contener datos que se quieran conservar; no se borra automáticamente ningún archivo para permitir un destroy.

## Referencias técnicas

- [AWS Glue · Python shell, bibliotecas y módulos](https://docs.aws.amazon.com/glue/latest/dg/add-job-python.html).
- [Amazon Athena · tipos de proyección y valores inyectados](https://docs.aws.amazon.com/athena/latest/ug/partition-projection-supported-types.html).
- [Terraform AWS provider · endpoints](https://registry.terraform.io/providers/hashicorp/aws/latest/docs/guides/custom-service-endpoints).
- [PyArrow 17.0.0 · binarios de Python 3.9](https://pypi.org/project/pyarrow/17.0.0/).
