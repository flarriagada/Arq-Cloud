# Arq-Cloud · Procesamiento post-llamada

[Especificación y estado de las etapas](SPEC.md) · [Publicador DynamoDB](backend/README.md) · [Analítica](analitica/README.md) · [Integración analítica](analitica/docs/TRASPASO.md)

## E1 · Ingesta local

API Gateway invoca una Lambda que reserva el ID en DynamoDB y firma un PUT temporal para S3. El evento de raw/ queda en SQS sin consumidor hasta E2. La empresa local es fija, empresa_a. Usar únicamente datos ficticios.

### 1. Preparar el proyecto

Desde la raíz, con Python 3.11, Terraform 1.5 o posterior de la rama 1.x. En macOS o Linux:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-ministack.txt -r backend/requirements-test.txt
python scripts/local.py iniciar
```

En Windows PowerShell crear el entorno con `py -3.11 -m venv .venv` y activarlo con `.\.venv\Scripts\Activate.ps1`. Usar los mismos comandos de instalación e inicio.

Mantener esa terminal abierta. El servidor escucha solo en `http://127.0.0.1:4567`. El servidor se inicia con `AUTH=true` para validar firmas de carga y sin acceso al daemon de Docker. El ejecutor local de Lambda usa Python de la propia instalación. Esta demo no necesita Docker activo, AWS CLI, claves reales ni la instalación de otro laboratorio. La instalación inicial requiere internet.

### 2. Crear la infraestructura local

Activar la misma .venv en una segunda terminal desde la raíz y ejecutar:

```sh
python scripts/local.py verificar
python scripts/local.py init
python scripts/local.py validate
python scripts/local.py plan
python scripts/local.py apply
python scripts/local.py output
python scripts/local.py plan
```

El script empaqueta el handler de registro en `infra/ministack/build/registro.zip` y ejecuta Terraform en `infra/ministack`. Revisar el plan y escribir `yes` en apply. Los nombres llevan el prefijo `h3-integrado`. El primer apply crea la tabla, dos buckets, una cola con su DLQ, API, Lambda de registro, permisos y notificaciones. El segundo plan comprueba la estabilidad del despliegue. No usar las raíces de ensayo de analítica para gestionar estos recursos.

### 3. Verificar el registro, el PUT y el evento sin consumirlo

```sh
python scripts/ingesta.py --verificar
python -m unittest discover -s backend
python -m unittest discover -s tests/integracion
```

La prueba genera un WAV sintético. Para una carga individual, usar `python scripts/ingesta.py --audio ruta.wav`. Mantener el simulador abierto durante las pruebas. Ctrl+C lo detiene. La instancia usa memoria y los estados de Terraform quedan fuera de Git.
