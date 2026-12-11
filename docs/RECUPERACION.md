# C3 · Recuperación de una transcripción interrumpida

El ensayo reproduce una llamada ficticia de 31 segundos en un entorno local aislado. Requiere el entorno Python del proyecto, FFmpeg y Ministack con firmas habilitadas. Usa únicamente direcciones de bucle local y credenciales ficticias. Si ya hay una instancia de Ministack del proyecto, basta con el segundo bloque.

```sh
python scripts/local.py iniciar
```

Desde la raíz, en otra terminal con el mismo entorno activo, ejecutar

```sh
python -m unittest scripts.test_recuperacion -v
python scripts/recuperacion.py --endpoint http://127.0.0.1:4567
```

Cada ejecución crea una tabla, un bucket y tres colas con un prefijo aleatorio `c3-` y retira esos recursos al salir. Ninguna cola del despliegue de Terraform interviene en el ensayo. El script genera el WAV en memoria, crea la reserva con el código del backend y ejecuta la segmentación con FFmpeg. La entrada silenciosa evita cargar pesos de Whisper. Durante la simulación se inyectan tiempos de espera en la llamada al motor de voz. La prueba de calidad y el recorrido API → S3 → SQL se ejecutan por separado.

## Qué observar

1. SQS de Ministack entrega dos segmentos. El primero falla una vez y se confirma en la segunda recepción. El otro falla cinco veces. El script devuelve visibilidad inmediata al mensaje fallido para acelerar el ensayo. La política de SQS mueve el mensaje a la DLQ de segmentos.
2. El cierre devuelve `WAITING`. El script comprueba que no hay objeto final ni resumen de la llamada. Al encontrar el segmento en la DLQ imprime una alerta JSON con `DLQ_SEGMENTOS`, el ID sintético, la versión, el índice, los intentos `[2, 5]` y el diagnóstico `C3_MOTOR`.
3. El script retira la avería simulada. Antes de reenviar comprueba la identidad, el estado, el manifiesto y la ausencia de parcial confirmado. Solo elimina el mensaje de la DLQ después de enviarlo a la cola original. Se conserva la versión y la huella del primer parcial.
4. Dos cierres compiten por la misma versión. El primero mantiene la concesión durante la publicación y el segundo recibe `CIERRE_OCUPADO`. Cuando finaliza el primero, la reentrega obtiene `DUPLICATE`. La salida `C3 OK` exige un resumen, control `COMPLETED`, versión válida 1 y colas vacías en el ensayo.

Las pruebas unitarias verifican que un error de envío conserva el mensaje, que un parcial ya confirmado no se reenvía y que se rechazan referencias alteradas y destinos remotos. Un fallo de verificación termina el ensayo con código distinto de cero.

## Alcance y diagnóstico

Ministack ejecuta las operaciones de S3, SQS y DynamoDB. Un consumidor Python llama a los handlers del backend en el mismo proceso para controlar la inyección del fallo y la carrera de cierre. La alerta es una salida del ensayo. La entrega automática de Lambda, los tiempos de visibilidad del despliegue y las alarmas gestionadas de AWS requieren verificación independiente en E4.

Ante una alerta operativa, correlacionar el ID, la versión y el índice con los registros de etapa y el manifiesto. Revisar permisos, disponibilidad del motor, integridad del objeto y estado del intento antes de autorizar el reenvío de una referencia. Si hay una versión superior, un parcial contradictorio o un cierre activo, conservar el mensaje para diagnóstico. Evitar purgas y reenvíos masivos. Nunca incluir cuerpos de mensajes, audio, tokens ni transcripciones en las evidencias.

Ensayos locales del 11 de diciembre de 2026 con Ministack 1.5.36, AUTH habilitado y puerto 4698. Dos ejecuciones completas de 0,78 s y 0,47 s con los resultados indicados. Los tiempos excluyen el arranque del emulador.
