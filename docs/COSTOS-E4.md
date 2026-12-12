# E4 · Presupuesto de una demostración en AWS

**Región seleccionada** `us-east-2` (Ohio). Estimación en USD al 11 de diciembre de 2026 para una cuenta personal. Se excluyen impuestos y conversión a pesos chilenos. Se calcula el consumo sin descontar capa gratuita, créditos ni descuentos. Se comprobó la tarifa de Transcribe para Ohio. Los otros importes son supuestos de planificación que se deben volver a contrastar antes del despliegue.

**Recomendación para el equipo** — reservar USD 2 para diez ensayos de cinco minutos durante una jornada de ocho horas. Para una demostración de cinco minutos con el entorno activo una hora, el cálculo da aproximadamente **USD 0,09**. La tarifa regional de Transcribe se comprobó desde el primer segundo facturable. El presupuesto es una previsión, sin tope automático de facturación.

## Qué se está presupuestando

Una sesión de demostración consta de una sola grabación sintética de cinco minutos, una carga, dos solicitudes de token M2M para probar las dos empresas, una consulta analítica antes de la carga y otra después. El operador ejecuta el ETL inicial y el cierre de la llamada inicia el segundo automáticamente. Cada ejecución adicional de dos minutos suma unos USD 0,00092 de Glue. Se reutilizan dos supervisores durante el mes. El diseño de [infra/aws](../infra/aws/main.tf) emplea tres colas de trabajo, tres DLQ, tres alarmas estándar y Lambda bajo demanda. El cálculo excluye QuickSight, NAT Gateway, endpoints privados, imágenes ECR, SMS y entornos adicionales porque quedan fuera de esta configuración.

### Costos por demostración

| Concepto | Supuesto y operación | USD |
|---|---|---:|
| [Amazon Transcribe Standard Batch](https://aws.amazon.com/transcribe/pricing/) | 5 min × 0,006 por minuto | 0,030000 |
| [Cognito M2M](https://aws.amazon.com/cognito/pricing/) | 2 respuestas de token exitosas × 0,00225 | 0,004500 |
| [Glue Python Shell](https://aws.amazon.com/glue/pricing/) | 2 ejecuciones × 2 min ÷ 60 × 0,0625 DPU × 0,44 por DPU-hora | 0,001833 |
| [Athena SQL](https://aws.amazon.com/athena/pricing/) | 2 consultas × 10 MB mínimos × 5 por TB ÷ 1 000 000 MB/TB, aproximación decimal | 0,000100 |
| Margen para solicitudes, cómputo, registros y almacenamiento | Reserva de planificación por ensayo, detallada abajo | 0,020000 |
| **Subtotal variable por ensayo** | | **0,056433** |

La [lista regional oficial de AWS](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/transcribe/current/us-east-2/index.json) publicada el 21 de noviembre de 2026 indica para `TranscribeAudio` USD 0,0001 por segundo desde `beginRange=0`. Equivale a USD 0,006 por minuto. La columna de sensibilidad multiplica el precio por cuatro como prueba de presupuesto. No se usa streaming, Call Analytics ni modelos personalizados. La comprobación periódica del estado no vuelve a transcribir el archivo. Un trabajo nuevo sí añade minutos.

Glue tiene un mínimo facturable de un minuto por ejecución Python Shell. El tiempo de dos minutos es una hipótesis. Con los 15 minutos de tiempo máximo configurados por ejecución, dos trabajos a 0,0625 DPU sumarían USD 0,01375 de cómputo. Athena se calcula con el motor SQL por bytes escaneados, sin capacidad reservada.

La reserva de USD 0,02 cubre consumos pequeños en este escenario. Como referencia, [Lambda](https://aws.amazon.com/lambda/pricing/) con 250 invocaciones y 50 GB-s agregados costaría unos USD 0,00088, y [API Gateway REST](https://aws.amazon.com/api-gateway/pricing/) con 200 solicitudes unos USD 0,00070. El resto de la reserva supone hasta 10 MB de registros, 0,1 GB-mes de objetos, pocas operaciones sobre la tabla y las colas y respuestas pequeñas. Revisar por separado [CloudWatch Logs](https://aws.amazon.com/cloudwatch/pricing/), [S3](https://aws.amazon.com/s3/pricing/), [DynamoDB bajo demanda](https://aws.amazon.com/dynamodb/pricing/), [SQS](https://aws.amazon.com/sqs/pricing/) y [catálogo Glue](https://aws.amazon.com/glue/pricing/) si crecen el volumen, la retención o los reintentos. Esta reserva no es una tarifa de AWS.

### Costos mensuales y de espera

- **Cognito.** [AWS cobra por token M2M emitido](https://aws.amazon.com/cognito/pricing/) sin cargo adicional por la cantidad de clientes registrados. Los dos clientes de carga pueden quedar registrados sin una cuota M2M fija. Se provisionan USD 0,03 por mes para dos usuarios activos Essentials a USD 0,015 cada uno, suponiendo agotada la capa gratuita. Si se crean usuarios nuevos en cada demostración, volver a contar los usuarios activos mensuales.
- **CloudWatch.** Tres alarmas DLQ de una métrica estándar cuestan aproximadamente 3 × USD 0,10 = **USD 0,30 por mes**, con [prorrateo por hora](https://aws.amazon.com/cloudwatch/pricing/). Las alarmas se observan en consola. No incluyen suscripciones a notificaciones.
- **Lecturas de SQS en espera.** [Lambda realiza sondeo largo incluso con poco tráfico](https://docs.aws.amazon.com/lambda/latest/dg/services-sqs-scaling.html). Como escenario de cálculo, usar de dos a cinco sondeos concurrentes por cola, una solicitud cada 20 segundos, tres colas activas y 730 horas por mes. Resultan entre 788 400 y 1 971 000 solicitudes. Con [USD 0,40 por millón de solicitudes estándar y USD 0,10 por alarma estándar](https://docs.aws.amazon.com/solutions/latest/automated-security-response-on-aws/cost.html), son USD 0,31536 a USD 0,78840 mensuales de sondeo. El número real varía con el tráfico y la configuración.
- **Entorno ocioso.** Con las tres alarmas y el sondeo, se estiman **USD 0,62 a 1,09 por 730 horas**, más almacenamiento residual y cualquier operación adicional. Las solicitudes de token, nuevos usuarios, grabaciones y trabajos ETL se cuentan aparte. La tabla de escenarios utiliza cinco sondeos por cola.

## Escenarios reproducibles

Para un mes, usar `n` ensayos, `h` horas de infraestructura y `p` USD por minuto de audio. Los dos supervisores se cuentan una sola vez en cada escenario activo. La fórmula presupone ensayos de cinco minutos y dos tokens por ensayo.

```text
total = n × (5 × p + 0,0045 + 2 × 2/60 × 0,0625 × 0,44 + 0,0001 + 0,02)
      + h × (0,30/730 + 3 × 5 × 180 × 0,40/1 000 000)
      + 2 × 0,015
```

| Escenario | Referencia, p = 0,006 | Sensibilidad, p = 0,024 |
|---|---:|---:|
| 1 ensayo, 1 hora | USD 0,09 | USD 0,18 |
| 10 ensayos, 8 horas | USD 0,61 | USD 1,51 |
| 10 ensayos, 730 horas | USD 1,68 | USD 2,58 |

## Comprobaciones antes y después de la sesión

1. Antes de desplegar, acordar cuenta, región, presupuesto y hora de retirada. Contrastar precios en la región, especialmente Transcribe y las tarifas de la cuenta. Revisar el plan local de Terraform sin compartir secretos ni archivos de estado.
2. Durante la sesión, anotar minutos efectivamente enviados, tokens emitidos, duración de Glue, bytes escaneados en Athena y horas de servicio. Llevar solo identificadores de demostración y métricas agregadas. Evitar reintentar una carga creando un trabajo nuevo sin comprobar antes el estado anterior.
3. Al terminar, revisar el plan de retirada de los recursos propios, los objetos y versiones de ambos buckets, las alarmas, las colas, los registros y las ejecuciones pendientes. No borrar grupos de logs compartidos con otros proyectos. Eliminar únicamente recursos identificados y aprobados.
4. Contrastar la estimación con Billing cuando se refleje el consumo, separando créditos, impuestos y otros proyectos. Si queda infraestructura activa, actualizar el presupuesto. Las [alertas de AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) pueden llegar con demora.

## Medición del 11 de diciembre de 2026 en Ohio

Estimación de la prueba de un minuto antes de descuentos, impuestos y créditos. El importe final debe cotejarse en Billing de AWS.

| Consumo observado | USD estimados |
|---|---:|
| 60 segundos de Transcribe Standard a 0,0001 por segundo | 0,006000 |
| 6 tokens de carga, incluidos los intentos de diagnóstico, a [0,00225 por token M2M](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonCognito/current/us-east-2/index.json) | 0,013500 |
| Glue Python Shell, 28 y 20 segundos con mínimo de 60 segundos cada uno | 0,000917 |
| 2 consultas Athena con mínimo de 10 MB cada una | 0,000100 |
| **Subtotal de estas cuatro partidas** | **0,020517** |

Se suman las solicitudes de los demás servicios, logs y almacenamiento. El subtotal no incluye QuickSight, desplegado por separado. Una carga normal con un único token y solo la publicación automática consume menos que la sesión de diagnóstico. La [prueba Enterprise de AWS Quick](https://aws.amazon.com/quick/pricing/) cubre la infraestructura y hasta 25 usuarios durante 30 días. Confirmar su vencimiento y cancelar la suscripción antes de la renovación si solo se usa para la demo. Las consultas adicionales de Athena se contabilizan aparte.

CloudWatch registró seis recepciones vacías por minuto en cada cola durante cuatro minutos consecutivos sin carga. Si se mantiene ese ritmo, 18 × 60 × 730 = 788 400 solicitudes al mes. La muestra es breve. A tarifa completa sumarían USD 0,31536, más USD 0,30 por las tres alarmas. [SQS incluye un millón de solicitudes al mes](https://aws.amazon.com/sqs/pricing/) y [CloudWatch incluye diez métricas de alarma estándar](https://aws.amazon.com/cloudwatch/pricing/). Si esas cuotas están disponibles, ambas partidas caben en ellas. S3 contenía 1 953 089 bytes en los dos buckets, menos de USD 0,001 al mes a la tarifa de referencia de USD 0,023 por GB. Verificar el consumo compartido del proyecto. Estas proyecciones no son límites de gasto.
