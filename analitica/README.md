# Hito 3 | Bloque de Florencia: de llamadas procesadas a una consulta verificable

**Primero:** y ejecuta **py -3 empezar.py**

## Qué entregamos
Una pieza independiente de la demo: **resultado completo de llamada en DynamoDB → ETL → Parquet en S3 → consulta por empresa y día**. El código procesa datos ya clasificados. El indicador de esta entrega es el número de llamadas y de reclamos, más una comprobación de un ID nuevo. No abarca cada métrica propuesta en Hito 2. El script no registra llamadas, no consume la cola ni transcribe. La consulta operativa es interna para el equipo docente / técnico, no una API para usuarios finales.

### 1. Probar hoy en tu PC

    py -3 empezar.py

Verás **antes: 2 llamadas y 1 reclamo; después: 3 y 2** para empresa_a. La llamada C03 debe aparecer exactamente una vez después. Qué mirar: abre ejemplos/despues.json; hay una copia repetida, una llamada pendiente, una versión fallida y otra empresa. Por eso no basta con contar las filas del archivo. Para ver qué se pregunta, abre sql/resumen.sql.

### 2. Ver que la misma prueba escribe y lee un Parquet real

Con Python 3.11 o 3.12 en Windows, creamos un entorno una sola vez:

    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
    .\.venv\Scripts\python.exe empezar.py --parquet

El ensayo de antes/después usa un directorio temporal que se limpia al terminar. Si quisieramos conservar el Parquet para inspeccionarlo:

    .\.venv\Scripts\python.exe src/etl.py --entrada ejemplos/despues.json --empresa empresa_a --fecha 2026-12-01 --parquet --salida-local salida_local

### 3. Dejar Ministack comprobado

Arranca el Ministack del curso como en el Hito 2. Necesitas Terraform en el PATH y conexión para el primer init del proveedor. Desde esta carpeta, con el entorno Python del paso 2:

    .\.venv\Scripts\python.exe ensayo_ministack.py --endpoint http://127.0.0.1:4566

Este fue el endpoint documentado en el Hito 2. Sustitúyelo si tu instalación local usa otro puerto. El comando muestra un **terraform apply local**, te pide confirmar el plan, crea una tabla y un bucket de ensayo, carga resultados ficticios y ejecuta dos veces el ETL contra DynamoDB y S3 de Ministack. Luego descarga el Parquet publicado y hace la consulta con SQLite. Usa una empresa de ensayo diferente en cada invocación, para no arrastrar totales viejos. Puedes ver solo el plan añadiendo --solo-plan. No lances este comando en la presentación para simular la llamada en vivo.

**Para dar por probado tu bloque local:** observa el 1 → 2 y el ID C03 una vez en la salida final; conserva comando, fecha, motor y salida de TU ensayo. Si no corre, registra en qué paso falla. Este ensayo no prueba el motor Athena ni la ejecución de Glue en la nube. Si la pauta/tu docente exige Athena en el simulador, el modo Athena de operacion/consultar.py permite probarlo con el catálogo adecuado; SQL local no sustituye ese requisito.

### 4 Como seguir

1. Bastián integra el módulo en el Terraform del equipo y comparte nombres de recursos; Joaquín escribe en la tabla de origen una fila con el formato de docs/TRASPASO.md. Pueden hacerlo en paralelo después de tu entrega. Si el backend usa otros nombres, quien lo integra adapta su salida manteniendo el formato publicado.
2. Cualquiera de los dos sigue docs/TRASPASO.md y ejecuta la analítica antes y después de una **subida real** en el entorno de la demo. No necesitan tu sesión, tus claves ni nueva intervención tuya. Los detalles de infraestructura están en infra/LEEME.md y los modos de verificación en operacion/README.md.

## Cómo encaja con la entrega general
El flujo completo (audio → cola → Lambda → persistencia), el despliegue conjunto en nube y la defensa se ensayan por separado con el equipo. El bloque de ejemplo local emplea un ETL manual por empresa/día; el módulo AWS declara el job Glue, el catálogo y Athena. No configura un calendario diario ni despliega el resto del backend.
