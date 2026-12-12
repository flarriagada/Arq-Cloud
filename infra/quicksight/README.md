# Tablero de llamadas de empresa A

El 12 de diciembre de 2026 se publicó el tablero privado en Ohio. AWS confirmó seis visualizaciones y el permiso del usuario interno. El SQL del conjunto publicado devolvió dos llamadas, un reclamo y 50 % en Athena. Falta comprobar la carga visual en la sesión del usuario.

## Qué muestra

- Tres indicadores para el periodo completo, llamadas, reclamos y porcentaje de reclamos.
- Tres gráficos de barras por categoría, tema y fecha UTC.
- Consulta directa a Athena después de la publicación de Glue. Al terminar el job, actualizar los datos de los gráficos. Cada consulta puede generar costos de Athena.

El [SQL](indicadores.sql.tftpl) se limita a empresa_a y a fechas explícitas porque las dos particiones usan proyección injected. El porcentaje se calcula para todo el periodo y se agrega con MAX para evitar sumarlo por grupo. No aplicar filtros adicionales al indicador sin recalcular el denominador. Para incluir un día nuevo, añadir su fecha UTC a la variable fechas y actualizar la configuración antes de la demo. La consulta de control `64979b15-3f58-4888-9b7e-c38bdadb851b` de los días 11 y 12 de diciembre devolvió dos llamadas, un reclamo y 50,0 %.

## Antes de desplegar

1. Confirmar que el proyecto permite QuickSight en Ohio. La [experiencia simplificada](https://docs.aws.amazon.com/accounts/latest/reference/supported-services-sign-up-new.html) limita Amazon Quick a Free o Plus. Revisar las [consecuencias irreversibles de las funciones avanzadas](https://docs.aws.amazon.com/accounts/latest/reference/activate-advanced-features.html) y los [precios](https://aws.amazon.com/quicksight/pricing/) con el propietario. Este módulo no contrata suscripciones ni cambia las políticas de la organización.
2. Verificar que el rol existente aws-quicksight-service-role-v0 tenga acceso a Athena y Glue. [acceso.tf](acceso.tf) añade lectura del Parquet de empresa_a y acceso de lectura y escritura al prefijo compartido de resultados de Athena. No concede acceso al bucket de audio.
3. Usar un autor interno de confianza registrado en la región de Ohio. La aplicación de Cognito no controla las sesiones de QuickSight. Los permisos de reutilización de la fuente son para el operador interno. No compartirlos con clientes. El filtro SQL no reemplaza el aislamiento IAM.
4. Usar la sesión de Terraform del despliegue principal y obtener el ARN de usuario de QuickSight en ese proyecto. Desde la raíz, en bash o zsh, con el ARN en la variable AUTOR_QS, preparar el plan.

```sh
export AWS_PROFILE=arq-terraform
export AWS_REGION=us-east-2
export TF_VAR_cuenta="$(terraform -chdir=infra/aws output -raw cuenta)"
export TF_VAR_prefijo="$(terraform -chdir=infra/aws output -raw prefijo)"
export TF_VAR_autor_arn="${AUTOR_QS:?Se requiere el ARN del autor interno}"
export TF_VAR_fechas='["2026-12-11","2026-12-12","2026-12-13","2026-12-14","2026-12-15"]'
terraform -chdir=infra/quicksight init
terraform -chdir=infra/quicksight validate
terraform -chdir=infra/quicksight plan -out=tablero.tfplan
```

5. Revisar que el plan inicial solo cree la política del rol, la fuente Athena, el conjunto de datos y el tablero privado. Tras aprobarlo, ejecutar `terraform -chdir=infra/quicksight apply tablero.tfplan`. Abrir la salida dashboard_url con el autor interno. Verificar los totales contra Athena y comprobar el acceso antes de mostrarlo. La prueba simulada no verifica la apariencia ni los permisos efectivos del servicio.

## Retirada

Esta raíz mantiene su propio estado. Al retirar el entorno, revisar primero el plan de destrucción de esta raíz y retirar el tablero antes de eliminar Athena. Retirar los cuatro recursos no cancela una suscripción de QuickSight. Revisar la facturación por separado.
