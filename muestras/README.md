# Llamada real para la demo local

[Escuchar el minuto de prueba](llamada-60s.wav). Dos personas conversan sobre el envío de un comprobante. El fragmento dura 60 segundos y viene incluido en Git. Funciona sin generar voces sintéticas.

Con [Ministack preparado](../README.md) y la infraestructura local creada, ejecutar desde la raíz del repo en el entorno virtual del proyecto.

```sh
python scripts/demo.py --audio muestras/llamada-60s.wav
```

El objetivo es comprobar que la nueva llamada aparece una sola vez en SQL. El programa vuelve a enviar el aviso para verificar que el conteo se mantiene. En la comprobación local con Whisper base y el catálogo v1 de empresa_a, la categoría fue `indeterminada` y el tema quedó sin identificar. El fragmento no contiene un reclamo explícito. Omitir `--esperar-reclamo` para este archivo.

Por ejemplo, si antes hay 4 llamadas y 2 reclamos y la categoría es indeterminada, la segunda consulta devuelve `(5, 2, 1, 0)`. La tercera debe repetir esos valores. La verificación de un reclamo positivo se puede realizar por separado con el ejemplo sintético del README principal.

## Fuente y licencia del audio

- Autor y proveedor del dataset — [AxonData, Spanish Contact Center Audio Dataset](https://huggingface.co/datasets/AxonData/spanish-contact-center-audio-dataset).
- [Archivo original, ES Billing or Account Issue Call](https://huggingface.co/datasets/AxonData/spanish-contact-center-audio-dataset/blob/4c571bd94c7b05d9cc5ff7fa7dd36324b999c333/Call%20center%20data%20samples%20ES/1757078926.92210%20%28ES%20Billing%20or%20Account%20Issue%20Call%29/1757078926.92210.mp3).
- Adaptación para TICS400 — extracción del intervalo 02:35 a 03:35, conversión de MP3 a WAV PCM de 16 bits, mono, 16 kHz, sin metadatos del archivo fuente.
- El fragmento conserva la licencia [Creative Commons Atribución-NoComercial 4.0 Internacional](https://creativecommons.org/licenses/by-nc/4.0/). Al compartirlo, mantener el crédito y la licencia e indicar los cambios. Solo para usos no comerciales.
