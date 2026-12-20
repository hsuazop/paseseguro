# Android y alertas SOS

## Flutter 2.0.0

El registro de Android, la renovación, el seguimiento de alertas y los permisos se describen en la [guía de la API](api-movil.md#avisos-nativos-de-android-en-flutter). La app usa Firebase Cloud Messaging y cuatro canales de Android para caseta, confirmaciones de SOS, ingresos de visitas y novedades.

## Android 1.3.0 y 1.3.1

La navegación de Residencial Segura sigue en una Trusted Web Activity. Para los avisos el APK usa Firebase Cloud Messaging (FCM) y los canales de Android **Emergencias SOS** y **Avisos de la residencial**. Desde la versión 1.3.1 hay un tercer canal de prioridad alta, **Ingreso de visitas**. La delegación del navegador se desactiva al compilar.

1. El guardia abre su panel o el residente abre Inicio o el detalle de una visita. Pulsa **Activar avisos de Android** y **Continuar en Android**. Confirma **Activar** y concede el permiso del sistema. Si ya lo denegó, revisa los permisos de la aplicación.
2. Django genera un código de un solo uso que dura tres minutos. La actividad confirma el alta, obtiene el token FCM y registra la instalación por HTTPS. La sesión sigue en el navegador. El alta sustituye las suscripciones de esa sesión.
3. El trabajador verifica la sesión y la residencial. FCM recibe identificadores de tipo y entrega. El servicio nativo consulta el contenido por HTTPS, con una credencial aleatoria de la instalación. Django vuelve a validar permisos y vigencia antes de mostrar detalles. El título del SOS identifica la casa y el texto indica la residencial. El detalle y el botón para atender requieren abrir la app. Android puede ocultar el contenido de las notificaciones privadas en pantalla bloqueada.
4. Un guardia asignado puede recibir SOS. El residente recibe ingresos de visitas, pagos registrados o anulados, comprobantes rechazados, comunicados nuevos, respuestas a solicitudes y decisiones de reserva. Los eventos se generan a través de los flujos del portal.
5. Para validar el teléfono, pulsa **Probar en 10 segundos** y bloquea la pantalla. La prueba se limita a esa sesión y dispositivo. Espera al menos 30 segundos entre pruebas. La entrega efectiva se comprueba en el dispositivo. Al salir de la cuenta o expirar la sesión hay que volver a vincularla.

## Entregas por evento

- El escaneo de un QR solo abre la confirmación. Guardar el ingreso con su foto encola un envío de prioridad alta al residente que generó el pase, siempre que siga a cargo de la vivienda. El texto usa el nombre registrado al ingresar y la hora de Honduras. Al tocarlo se abre la sección de ingresos de la visita.
- Los guardias activos con acceso a la residencial reciben SOS nuevos. El detalle deja de estar disponible para la notificación si se retira el permiso o la alerta ya se está atendiendo.
- El trabajador supervisado comprueba cada día 30 desde las 09:00 de Honduras si hay cuotas pendientes del mes. Vuelve a consultar cada 15 minutos hasta que termine el día. Febrero no tiene un envío programado. El sistema omite pagos, abonos, anulaciones y cualquier comprobante del período, incluidos los que están en revisión o rechazados. El rechazo tiene su propio aviso.
- Cada cuota admite un recordatorio por instalación Android. La fecha fija del período y la restricción de unicidad evitan reenvíos durante el día. El trabajador revisa el saldo, el responsable actual y los comprobantes antes de enviar. El servicio consulta las mismas condiciones al mostrar el aviso. El enlace lleva al formulario de comprobantes. Las nuevas alertas SOS e ingresos pendientes tienen prioridad sobre el resto del lote.

## Funcionamiento de Web Push en otros navegadores

1. El guardia inicia sesión con su cuenta individual y asignación de residencial.
2. Pulsa **Activar notificaciones SOS** y concede el permiso. Se registra una
   suscripción Web Push vinculada a esa sesión. En dispositivos compartidos cada
   guardia debe cerrar la sesión anterior e iniciar la suya.
3. El residente utiliza el SOS existente y confirma el envío del mensaje.
   Django guarda la alerta y las entregas pendientes en una misma transacción.
4. Un proceso independiente consulta la cola cada dos segundos. Valida sesión,
   contraseña, usuario activo, rol y residencial antes de enviar. El proveedor
   recibe únicamente el identificador de alerta y un mensaje cifrado Web Push.
5. El service worker del navegador recibe el evento incluso sin la página abierta,
   consulta los datos con la sesión vigente y solicita una notificación con
   vibración. Muestra nombre del residente, residencial y código de casa.
6. Al tocarla, el guardia ve casa, número, bloque, calle, referencia y mensaje.
   **Voy a atender esta emergencia** registra quién la toma y cuándo. Ese guardia
   puede cerrarla. Otro guardia no puede sobrescribir la asignación.

En primer plano la bandeja también se actualiza cada diez segundos y solicita una
vibración ante alertas nuevas. Cerrar sesión desactiva la suscripción de esa sesión.
Las notificaciones ya mostradas se cierran al enviar el formulario de logout
cuando el navegador permite la comunicación con el service worker.

**ACEPTADA** significa que el proveedor push aceptó el envío, no que el teléfono
lo recibió ni que alguien acudió. La confirmación operativa es **ATENDIENDO**, con
usuario y hora. El monitor administrativo muestra intentos y errores sin exponer
endpoints ni claves. Los fallos temporales tienen hasta cinco intentos; las
suscripciones caducadas (404/410) se desactivan. Se cancelan entregas pendientes
si la alerta ya fue tomada, la sesión terminó o pasaron quince minutos.

## Configuración del servidor

Instalar requirements, ejecutar `python manage.py migrate` y `collectstatic`.
Para Android, configurar `FCM_CREDENTIALS` con la ruta absoluta al JSON privado de la cuenta dedicada. El proceso necesita acceso de lectura, salida HTTPS para OAuth y FCM HTTP v1, y el permiso `cloudmessaging.messages.create` en el proyecto de Firebase. Mantener la clave fuera de Git, las carpetas públicas y el APK. Reiniciar Django y el trabajador al rotar credenciales.

Para Web Push, crear una sola vez una clave privada fuera de Git.

```sh
python manage.py generar_claves_push --archivo /ruta/privada/push-private.pem
```

Guardar la clave pública que imprime en `WEBPUSH_PUBLIC_KEY` y configurar:

```sh
WEBPUSH_PRIVATE_KEY=/ruta/privada/push-private.pem
WEBPUSH_PUBLIC_KEY=clave_publica_generada
WEBPUSH_SUBJECT=https://residencialsegura.com
```

No rotar la clave sin planificar reinscripción de dispositivos. Conservar respaldo
privado. No subir claves VAPID, firma Android ni credenciales a Git.
El envío requiere un proceso supervisado, además del servidor Django:

```sh
python manage.py procesar_push --loop
```

Usar supervisor o un lanzador con bloqueo y recuperación automática. Si el proceso
se detiene, las alertas siguen en la bandeja pero no se despachan hasta recuperarlo.
`python manage.py procesar_push` procesa un lote y permite diagnóstico manual.
El envío en otros navegadores usa VAPID y requiere salida HTTPS a sus proveedores.

## Android y publicación

El proyecto mantiene `com.paseseguro.app`. Guardar el archivo de configuración de la aplicación Android de Firebase en `output/google-services.json`. El script `node scripts/prepare-android-project.cjs 1.3.1 7` regenera el
proyecto conservando la clave de firma existente. `node scripts/build-android.cjs`
aplica el código FCM y genera APK y AAB firmados. El APK sirve para instalar y probar y el AAB para Play
Console. El API objetivo es 36 y el mínimo 24. Comprobar las políticas vigentes
antes de enviar una nueva versión y aumentar siempre versionCode.

Con Play App Signing, Google puede firmar las instalaciones con un certificado
diferente de la clave de carga. Agregar su SHA-256 de **firma de la aplicación**
a `core/android-assetlinks.json`, manteniendo el certificado de pruebas cuando
corresponda, y publicar la asociación HTTPS. No reemplazarlo por el de carga.
Verificar el dominio tanto con la instalación local como con una instalación de
la pista interna de Play; sin esa asociación puede aparecer la barra del navegador.

Antes de publicación: cuenta Play Console verificada, política de privacidad con
titular y contacto reales, declaración Data safety basada en los flujos reales
(cuentas, domicilio, visitas, pagos, adjuntos y push), clasificación de contenido,
acceso de revisión con cuentas de demostración, ficha e imágenes y pruebas de la
pista interna. Si aplica una exigencia de pruebas cerradas o eliminación de cuenta,
completarla según las condiciones de la cuenta y las políticas de Google. No se
ha enviado esta app a Play Console por el solo hecho de compilar un AAB.

## Prueba de aceptación en dos teléfonos

Antes de emitir un SOS, usar **Probar en 10 segundos** en Android. En navegadores compatibles con Web Push el guardia tiene **Probar aviso y vibración**. Confirmar la recepción antes de una prueba de roles.
Si falla la conexión al consultar una alerta recibida, se muestra un aviso
general sin datos personales para abrir la bandeja cuando vuelva la conexión.

- Usar una residencial y cuentas de demostración. Avisar al personal antes de
  emitir un SOS de prueba para no activar una respuesta real por confusión.
- Teléfono A: guardia asignado, sesión iniciada y push habilitado.
- Teléfono B: residente de esa residencial. Enviar un mensaje que diga PRUEBA.
- Con A bloqueado y la app en segundo plano, comprobar casa, residencial y vibración según la configuración de privacidad. Abrirlo y confirmar la ubicación en la app. Tomar y cerrar la alerta.
- Repetir con A en primer plano y en tablet. Confirmar que otro guardia de otra
  residencial no recibe ni abre los datos.
- Cerrar sesión en A y repetir: no debe recibir datos personales. Probar permiso
  denegado, falta de red, ahorro de batería, No molestar y cambio de contraseña.
- Revisar la cola en admin. Hacer una prueba desde la pista interna de Google Play
  para validar FCM y el certificado de Play App Signing.

## Límites que deben conocer los guardias

Android, el navegador y el usuario deciden si pueden sonar o vibrar las alertas.
Permiso denegado, No molestar, batería, falta de red, sesión expirada, navegador
forzado a detenerse o el proceso de envío detenido pueden impedir o retrasar la
notificación. No hay vibración permanente, alarma crítica garantizada ni envío
automático a policía o ambulancias. Se necesita un canal alternativo operativo.
En navegadores con Web Push el nombre y la casa pueden aparecer en la pantalla bloqueada. Revisar la visibilidad de acuerdo con el procedimiento de la residencial.

Referencias:
- https://firebase.google.com/docs/cloud-messaging/android/receive
- https://developer.mozilla.org/en-US/docs/Web/API/ServiceWorkerRegistration/showNotification
- https://support.google.com/googleplay/android-developer/answer/11926878
- https://github.com/GoogleChrome/android-browser-helper
