# AWS personal para Arq-Cloud · Guía desde cero

Actualizada el 11 de diciembre de 2026. Esta guía prepara una cuenta independiente y un Mac. La aplicación sigue en Ministack hasta la etapa 4. Los nombres de los botones están en inglés para reconocerlos en la consola.

**Objetivo de hoy** — entrar con una identidad personal protegida, saber en qué cuenta están, recibir avisos de gasto y dejar lista la herramienta de acceso. No es necesario subir audios ni desplegar infraestructura. La configuración de una cuenta personal no ocurre automáticamente al clonar este repositorio.

## Ruta del proyecto con la nueva experiencia de AWS

En AWS Settings → View all projects → Overview → Additional Info, comprobar la región seleccionada. Para este proyecto es Ohio (`us-east-2`). La facturación y el límite de gasto se revisan en AWS Settings → Billing. Para gestionar personas se invita a miembros del equipo. El procedimiento de creación de usuarios IAM que sigue pertenece a la experiencia avanzada y se omite en este proyecto.

Con AWS CLI v2 y uv instalados, el perfil local `arq-cloud` abre el navegador. El alias `arq-terraform` permite al SDK y al proveedor Terraform usar la misma sesión temporal. No guardar credenciales en el repositorio. En un equipo nuevo comprobar primero que los nombres estén libres.

```sh
aws configure list-profiles
aws configure set region us-east-2 --profile arq-cloud
aws login --region us-east-2 --profile arq-cloud
aws configure set region us-east-2 --profile arq-terraform
aws configure set credential_process 'aws configure export-credentials --profile arq-cloud --format process' --profile arq-terraform
aws sts get-caller-identity --profile arq-terraform --query 'length(Account)' --output text
```

Para renovar la sesión basta repetir el comando de login. Para cerrarla utilizar `aws logout --profile arq-cloud`. El [Agent Toolkit](https://raw.githubusercontent.com/aws/agent-toolkit-for-aws/refs/heads/main/setup-instructions/setup.md) usa us-east-1 para instalar y consultar su catálogo. Esto no cambia la región de los recursos. Continuar con la [guía E4](DESPLIEGUE-E4.md).

## Alternativa para la experiencia avanzada

- Elegir a una persona titular de la cuenta y de la tarjeta. Es quien asume la facturación. Para la demo basta un operador. Los compañeros pueden desarrollar en Ministack sin entrar a la cuenta personal.
- Tener a mano un correo personal protegido, teléfono, dirección de facturación, tarjeta válida y aplicación de autenticación que genere códigos temporales, por ejemplo Google Authenticator o Microsoft Authenticator.
- **Consola** es la web donde se gestiona AWS. **Root** es la identidad propietaria con control total. **IAM** gestiona usuarios, roles y permisos. **MFA** pide una segunda prueba de identidad. **Región** indica dónde se crean los recursos. **CLI** es el programa para acceder desde Terminal. **Perfil** es un nombre local que identifica una configuración de acceso.
- Nunca compartir contraseña, tarjeta, QR de MFA, códigos, sesiones del navegador o secretos en Git, capturas o chat. Para el resto del equipo crear identidades individuales solo si van a entrar.

## 1. Crear la cuenta independiente

Si ya tienes una cuenta, no abras otra. Ve al apartado 2. Si entras con Google o GitHub y ves Projects y AWS Settings, lee primero el apartado 7.

1. Abre en el navegador la [inscripción de AWS para cuenta independiente](https://signin.aws.amazon.com/signup?request_type=register). Si ofrece dos experiencias, elige **Sign up for AWS (advanced)**. «Advanced» define la forma de administrar la cuenta. El plan de facturación se elige por separado.
2. En **Root user email address**, escribe tu propio correo. En **AWS account name**, usa un nombre reconocible, por ejemplo `ArqCloud-TICS400`. Pulsa **Verify email address**.
3. Abre tu correo, introduce el código de verificación en AWS y pulsa **Verify**. Crea una contraseña única y guárdala en tu gestor de contraseñas.
4. Si AWS ofrece **Free account plan**, recomiendo empezar con ese plan. Verifica que la fecha del examen queda dentro de su vigencia. El plan termina a los seis meses o al agotar los créditos, lo que ocurra primero. Al finalizar puede cerrarse la cuenta y perderse el acceso. El plan tiene restricciones de servicios. Si solo ves **Paid account plan**, revisa si ya tienes cuenta y acepta el pago por uso únicamente si estás dispuesto a asumirlo.
5. Selecciona **Personal** si se pregunta por el tipo de uso. Ingresa nombre legal, país de residencia, dirección, ciudad, código postal y teléfono reales. Para un número chileno el prefijo internacional es +56. Lee y acepta el acuerdo si estás conforme.
6. Introduce los datos de pago y la dirección que conoce tu banco. Completa la verificación bancaria si aparece. AWS exige un medio de pago válido para esta ruta de alta.
7. Si pide verificar el teléfono, selecciona el país, pulsa **Send SMS**, escribe el código y continúa. Si ofrece soporte, elige **Basic** sin costo adicional. Evita contratar soporte de pago para el examen.
8. Pulsa **Complete sign up**. Espera el correo de activación y revisa spam. AWS indica que puede tardar hasta 24 horas.

**Control** — tienes el correo de activación. No actives AWS Organizations ni Control Tower para este proyecto. Crear una organización puede convertir automáticamente el plan gratuito en uno de pago. Tampoco actives una instancia organizacional de IAM Identity Center si el asistente propone crear dicha organización.

[Alta de cuenta independiente](https://docs.aws.amazon.com/accounts/latest/reference/getting-started.html) · [Planes y cambios automáticos](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html) · [Aviso sobre Organizations](https://docs.aws.amazon.com/singlesignon/latest/userguide/enable-identity-center.html)

## 2. Proteger al titular y anotar el destino

1. Entra en la [consola de AWS](https://console.aws.amazon.com/). Selecciona **Root user**, introduce el correo del titular y la contraseña. Si ya aparece el asistente de MFA, sigue con el paso 3.
2. Arriba a la derecha abre el menú de la cuenta y pulsa **Security credentials**. Busca **Multi-factor authentication (MFA)** y selecciona **Assign MFA device** o **Add MFA**.
3. Nombra el dispositivo `root-telefono`, elige **Authenticator app** y continúa. Pulsa **Show QR code**. En el teléfono abre el autenticador, pulsa **+** y escanea el código. No guardes el QR en una carpeta compartida.
4. En AWS escribe el código vigente en el primer campo. Espera al siguiente código y escríbelo en el segundo si te solicita dos. Pulsa **Add MFA**. Comprueba que el dispositivo figure en la lista. Si tienes otro dispositivo seguro, registra también un método de respaldo.
5. En el menú de cuenta copia en una nota privada el **Account ID** de 12 dígitos. En el selector de región elige **United States (Ohio) / us-east-2**. Si el servicio indica Global, vuelve al inicio de la consola para ver el selector. La región de despliegue es independiente del país de facturación.
6. Verifica que sigues teniendo acceso al correo y teléfono de recuperación. No crees claves de acceso para root.

[Guía oficial de MFA](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable_virtual.html)

## 3. Configurar avisos de gasto

1. Todavía como titular, entra a [Billing and Cost Management](https://console.aws.amazon.com/cost-management/). Si no ves el menú lateral, ábrelo con el botón de tres líneas.
2. Revisa **Bills** para el mes actual, **Credits** para el saldo y su vencimiento, y **Free Tier** para el plan y su vigencia. Las cuentas nuevas pueden tardar en mostrar datos. Si el plan oculta una opción, conserva el plan y revisa la información disponible en la página de inicio de facturación.
3. En **Budgets** pulsa **Create budget → Use a template (simplified) → Monthly cost budget**. Nombre sugerido `arq-cloud-mensual`, importe `5` en USD, destinatario tu correo. Revisa los umbrales que muestre la plantilla y pulsa **Create budget**.
4. Si está disponible, repite el procedimiento con **Zero spend budget** y nombre `arq-cloud-primer-cargo`. Usa tu correo y revisa las condiciones de la plantilla. Confirma cualquier solicitud de suscripción que te llegue de AWS.
5. Regresa a **Budgets** y verifica nombres, importes y destinatarios. Si la consola solo muestra un panel simplificado, usa sus avisos disponibles. No cambies al plan de pago solo para desbloquear este menú.

**USD 5 es un aviso sugerido.** Puede abarcar toda la cuenta e incluir otros proyectos. Los créditos pueden afectar el costo mostrado. Las notificaciones pueden demorarse varias horas y no apagan recursos. En el plan de pago puede haber cargos superiores al aviso.

[Crear presupuestos](https://docs.aws.amazon.com/cost-management/latest/userguide/budget-templates.html) · [Demoras de facturación](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html)

## 4. Crear el acceso del operador

Esta ruta corresponde a la cuenta independiente del apartado 1. Evita usar el titular en Terminal y crear claves de acceso de larga duración. AWS prefiere identidades federadas cuando ya existen. Si ya tienes acceso federado, conserva esa configuración.

1. En la barra de búsqueda de la consola escribe **IAM** y abre el servicio **IAM**. En la barra lateral pulsa **Users → Create user**.
2. En **User name** escribe `arq-operador`. Marca **Provide user access to the AWS Management Console**. Si pregunta por el método, elige **I want to create an IAM user**. Si no aparece esa opción, consulta el apartado 7.
3. Usa una contraseña distinta de la del titular. Si eliges una contraseña automática, cópiala al gestor de contraseñas cuando aparezca. Para un primer acceso con contraseña provisional, deja activado el cambio obligatorio. Pulsa **Next**.
4. En **Set permissions → Attach policies directly** busca exactamente `SignInLocalDevelopmentAccess`. Marca esa política administrada por AWS y continúa con **Next → Create user**. No asignes `AdministratorAccess` ni `PowerUserAccess`. Guarda la dirección de inicio de sesión de IAM en tus marcadores.
5. Desde la sesión del titular vuelve a **IAM → Users → arq-operador → Security credentials → Assign MFA device**. Repite el proceso del apartado 2 con otro nombre, por ejemplo `operador-telefono`. El autenticador mostrará dos entradas diferentes. Usa la correspondiente al usuario que inicia sesión.
6. Cierra la sesión de root. Entra por la URL de IAM que guardaste. Si te solicita la cuenta, escribe los 12 dígitos del titular. Después introduce `arq-operador`, su contraseña y el MFA del operador. Cambia la contraseña provisional si se solicita.
7. Comprueba arriba a la derecha que aparece el usuario previsto. Es normal que muchos paneles digan **Access denied** en este punto. La política añadida habilita el inicio de sesión desde el Mac. Los permisos de despliegue para la infraestructura definitiva se concretan en E4.

[Creación de usuarios y diferencias entre experiencias](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_users_create.html) · [Permiso de acceso local](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/SignInLocalDevelopmentAccess.html)

## 5. Preparar el Mac y comprobar la identidad

Para Ministack no se requiere AWS CLI. Para la cuenta personal se propone AWS CLI v2 porque permite autenticar desde el navegador sin copiar secretos. Estos comandos de acceso contactan a AWS real y no despliegan el proyecto. Puedes dejar el inicio de sesión para E4 si prefieres.

1. Descarga el [instalador oficial de AWS CLI para macOS](https://awscli.amazonaws.com/AWSCLIV2.pkg). Abre el archivo en Descargas y sigue **Continuar → Instalar**. Si macOS solicita autorización, usa tu cuenta del Mac.
2. Pulsa **⌘ + espacio**, escribe **Terminal** y presiona Enter. En una ventana nueva, fuera de la sesión de Ministack, ejecuta una línea a la vez.

```sh
aws --version
aws configure list-profiles
```

3. Debe aparecer `aws-cli/2.32.0` o una versión posterior. Si no reconoce el comando, cierra y vuelve a abrir Terminal. Si ya hay perfiles llamados `arq-cloud` o `arq-terraform`, no los sobrescribas. Elige nombres libres y sustitúyelos de forma consistente en las órdenes siguientes.
4. Comprueba que el navegador predeterminado tenga abierta la sesión de `arq-operador`. Limpia posibles variables heredadas solo para esta ventana de Terminal y comienza el acceso.

```sh
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_ENDPOINT_URL AWS_ENDPOINT_URL_STS
aws login --profile arq-cloud --region us-east-2
```

5. Si pide región escribe `us-east-2`. En el navegador verifica la cuenta y el usuario antes de autorizar. Si aparece root, cancela e inicia sesión como operador. Vuelve a Terminal cuando termine.
6. Crea un segundo perfil que permita a Terraform y boto3 pedir las credenciales temporales a la CLI. No ejecutes el comando interior por separado, porque imprimiría credenciales.

```sh
aws configure set region us-east-2 --profile arq-terraform
aws configure set credential_process 'aws configure export-credentials --profile arq-cloud --format process' --profile arq-terraform
aws sts get-caller-identity --profile arq-terraform --region us-east-2
```

7. En la salida, **Account** debe coincidir con tus 12 dígitos. **Arn** debe terminar en `user/arq-operador`. Si termina en `:root` o aparece otra cuenta, detente. La prueba consulta tu identidad. No acredita que Terraform pueda crear recursos.
8. Cierra el acceso local cuando termines con `aws logout --profile arq-cloud` y cierra la sesión web. Cuando expire el acceso, repite el paso 4 y la consulta de identidad del paso 6. Los perfiles quedan en el Mac, fuera de Git.

[Instalación en Mac](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) · [Inicio mediante navegador y compatibilidad con herramientas anteriores](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html) · [Comprobación de identidad](https://docs.aws.amazon.com/cli/latest/reference/sts/get-caller-identity.html)

## 6. Punto de parada

- [ ] Cuenta activa y protegida, con fecha de examen cubierta por el plan o decisión de costos pendiente.
- [ ] Saldo y avisos revisados. La cuenta y la región están identificadas.
- [ ] Operador individual sin claves permanentes. Si se probó la CLI, la identidad coincide.
- [ ] El equipo sabe quién hará el despliegue. No se han compartido secretos.

No crear manualmente buckets, colas, Lambdas, ECR, tablas, Cognito, Glue, Athena, redes, NAT Gateway o QuickSight. En E4 se comprobarán disponibilidad del plan, permisos específicos, paquete ZIP de Lambda, cálculo de costos, plan de Terraform y limpieza. No apuntar los scripts de Ministack a la cuenta personal. La [raíz integrada de E4](DESPLIEGUE-E4.md) es independiente del directorio de AWS de analítica.

## 7. Si la pantalla no coincide

- **Ves Projects, AWS Settings o entras con Google o GitHub en la experiencia nueva.** La ruta de IAM con contraseña de consola no está disponible allí. Mantén tu cuenta, revisa el proyecto y acceso de equipo desde AWS Settings y no abras otra cuenta ni cambies de plan. Antes de E4 hay que ajustar el flujo a esa experiencia. [Diferencias del registro nuevo](https://docs.aws.amazon.com/accounts/latest/reference/sign-in-new.html).
- **No aparece Free account plan o un servicio pide Upgrade.** No confirmes un cambio de plan sin revisar las condiciones y el costo. Anota el nombre del servicio y el mensaje, sin datos personales.
- **No aparece Budgets.** Revisa que estés en la consola de facturación del titular y no en la sesión limitada del operador. Si sigue sin aparecer, consulta el panel de tu plan.
- **AWS CLI no reconoce login.** Revisa la versión y reinstala el paquete v2 actualizado. Si login devuelve AccessDenied, comprueba la política del paso 4 y que el navegador use la identidad correcta. No generes una access key como atajo.
