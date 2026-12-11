# Publicación de resultados de llamadas (Joaquín)

`resultados.publicar_resultado` implementa el contrato de
[TRASPASO.md](../analitica/docs/TRASPASO.md). Se invoca al terminar el procesamiento;
no implementa transcripción, recepción de audios, autenticación ni una Lambda.
La ingesta vive en [registro.py](registro.py), los consumidores en [flujo.py](flujo.py), el audio en [audio.py](audio.py) y la consulta en [consulta.py](consulta.py). La autenticación multiempresa corresponde a E3. Ver [demo local](../README.md).

## Conectar al procesamiento

Instalar `python -m pip install -r backend/requirements.txt` desde la raíz.
Incluir `backend/` y `analitica/src/etl.py` en el paquete del backend: se reutiliza
la validación del ETL para mantener el contrato consistente.

```python
import boto3
from botocore.config import Config
from backend.resultados import publicar_resultado

cliente = boto3.client("dynamodb", region_name="us-east-1",
                       config=Config(ignore_configured_endpoint_urls=True))
fila = publicar_resultado(
    cliente,
    "tabla-real-del-backend",
    {"estado": "COMPLETED", "category": "reclamo", "tema": "facturación"},
    empresa_autorizada=llamada.company_id,
    call_id=llamada.call_id,
    fecha_llamada=llamada.fecha,
    version=version_del_analisis,
)
```

`llamada` representa el registro confiable recuperado por el backend, no el cuerpo
de una petición. La empresa debe proceder de identidad autorizada. El backend
asigna el ID estable al registrar la llamada y una versión entera al iniciar cada
análisis: 1 para el primero, mayor para cada análisis nuevo; conserva ambos al
reintentar. Este módulo no autentica ni asigna versiones automáticamente.
Los IDs de llamada deben ser globalmente únicos en esta tabla.

Para Ministack, construir el cliente con `endpoint_url` del simulador,
`region_name="us-east-1"`, `aws_access_key_id="test"` y
`aws_secret_access_key="test"`. Nunca enviar credenciales reales al simulador.
El simulador debe implementar transacciones DynamoDB y condiciones; no hay
fallback a escrituras no atómicas.

## Tabla y garantías

Se usa el esquema existente en `analitica/infra/ministack`: partición
`company_id` (String), ordenación `registro_id` (String). No se crea una tabla ni
se cambia infraestructura automáticamente. Si la tabla real tiene otras claves,
adaptar el mapeo físico antes de integrar.

- Cada versión completada tiene una clave estable `LLAMADA#<hash del ID>#v<N>`
  dentro de su empresa; el ETL elige la versión válida más reciente.
- Una fila `tipo=identidad_llamada` en la partición `IDENTIDAD#<hash del ID>` fija
  empresa, ID y día UTC globalmente. El ETL ignora esa entidad.
- Una transacción escribe identidad y versión. Las condiciones solo aceptan
  registros nuevos o contenido idéntico; una primera publicación debe ser v1.
  Se detectan cambios de empresa/fecha y contradicciones incluso al reentregar
  versiones antiguas. `ConflictoResultado` requiere corregir el origen.
- Pendientes y fallos devuelven `None` sin escribir: un reproceso fallido nunca
  borra la última versión completada, aunque aún no exista Parquet.
- `category`/`tenant_id` se normalizan o contrastan con la identidad confiable;
  timestamps deben incluir zona y se convierten al día UTC. Sin tema se publica
  `Tema no identificado`. Campos ajenos (incluida transcripción) no se copian.
- Los errores operacionales se propagan. Ante conflicto transitorio o throttling,
  el llamador puede reintentar con los mismos datos y backoff; no debe cambiar la
  versión para esconder un error. La confirmación de la cola ocurre después del
  éxito, según el mecanismo del backend.

El rol escritor requiere `dynamodb:PutItem` sobre la tabla para las operaciones
Put de la transacción, incluyendo la partición interna de identidad. Es distinto
del rol Glue de solo lectura. Todos los productores deben respetar este módulo;
no protege frente a escrituras directas que eludan las condiciones. Antes de
adoptarlo en una tabla poblada, migrar/reconciliar sus registros e identidades;
no lo mezclar con el sembrador de datos ficticios.

Referencia: [transacciones DynamoDB](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_TransactWriteItems.html).

## Verificar

```sh
python -m pip install -r backend/requirements-test.txt
python -m unittest discover -s backend -p 'test_*.py' -v
python analitica/empezar.py
```

Las pruebas usan Moto: comprueban condiciones/transacciones simuladas y pasan
los resultados guardados por el ETL real. No acreditan una transacción de audio
real ni un despliegue AWS. La prueba integrada sigue el procedimiento de
`analitica/docs/TRASPASO.md` una vez conectado el backend y desplegada la tabla.
