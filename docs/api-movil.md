# Residencial Segura · API móvil v1

La aplicación Flutter usa el mismo proyecto Django que el portal. El prefijo `/api/v1/` separa su contrato HTTP de las vistas HTML. Se mantienen las reglas de casas, cuotas, ingresos y avisos en las aplicaciones de negocio. Todos los ejemplos de esta guía se ejecutan en la computadora de desarrollo.

| Recurso | Ubicación |
| --- | --- |
| Servidor Django | `C:\dev\django\proyectos\paseseguro` |
| Cliente Flutter | `C:\dev\Flutter + Dart\paseseguro` |
| Contrato OpenAPI 3.0.3 | [api-v1.yaml](api-v1.yaml) |
| Swagger local | [Abrir las operaciones](http://127.0.0.1:8765/api/v1/docs/) |
| Esquema servido por Django | [Descargar el esquema](http://127.0.0.1:8765/api/v1/esquema/) |

## Entorno aislado

Ejecutá los comandos en PowerShell desde la carpeta de Django. En una instalación nueva prepará Python 3.13 y el entorno virtual como indica el [README](../README.md). No hace falta abrir el puerto en el firewall.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate --settings=myproject.settings_movil_local
.\.venv\Scripts\python.exe manage.py demo_movil --settings=myproject.settings_movil_local
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8765 --noreload --settings=myproject.settings_movil_local
```

También podés ejecutar `tool\servidor-local.ps1` desde el proyecto Flutter. Usá una sola instancia. Si modificás código Python, detenela con Ctrl+C y volvé a iniciarla.

- `myproject/settings_movil_local.py` usa SQLite en `tmp/movil/demo.sqlite3`, aísla las fotos, usa correo en memoria y deja vacías las credenciales de envío. La demo conserva los datos entre reinicios. Usá únicamente personas y fotos ficticias. Para probar SOS usá exclusivamente el emisor local descrito abajo.
- `demo_movil` rechaza otra configuración o base. Crea la residencial Jardines del Valle, casa B-12, dos usuarios, una cuota, un comunicado, un clasificado y una visita. Se puede repetir sin borrar los registros creados durante la prueba.
- Entrá con `residente.demo` o `guardia.demo`. Ambos usan la clave ficticia `PruebaLocal-26`. El APK de pruebas ofrece un botón para cada cuenta.
- En la configuración normal las operaciones están desactivadas por defecto. Swagger y el esquema interactivo solo se montan con `DEBUG` y la API activos. El esquema estático se puede consultar sin levantar el servidor.

## Sesiones y permisos

Django REST Framework usa las sesiones del proyecto. La app mantiene las cookies en el almacenamiento seguro del dispositivo y nunca persiste la contraseña. Enviá `Accept: application/json`, el origen del servidor y la barra final de cada ruta. Los cuerpos se envían como JSON UTF-8 con longitud explícita, excepto las fotos.

1. Hacé `GET csrf/` y conservá la cookie `csrftoken`. El cuerpo contiene el token en `csrf`. La señal `demo_local` evita usar accidentalmente la demo con otra configuración. No autentica al servidor.
2. Hacé `POST sesion/iniciar/` con `username`, `password`, las cookies y el encabezado `X-CSRFToken`. Se valida CSRF incluso para usuarios anónimos. Se aplican las reglas de `accounts.forms.LoginForm`.
3. Al autenticar, reemplazá las cookies por las de la respuesta, incluida `sessionid`. **El token cambia**. Para otras escrituras usá el valor actualizado de `csrftoken` o repetí el primer paso con la sesión abierta.
4. Usá `GET sesion/` al recuperar una sesión. Tomá `casas[].id` del perfil y `hoy` del servidor en `America/Tegucigalpa`. Los guardias reciben una lista de casas vacía.
5. Cerrá con `DELETE sesion/` y eliminá las cookies del dispositivo. Si no hubo conexión, solo se confirma el cierre local.

Los roles habilitados son RESIDENTE y GUARDIA. Una contraseña temporal debe cambiarse en el portal. Cada operación comprueba nuevamente el acceso. `colonia_actual` aplica `colonias_permitidas` y toma la residencial activa asignada al rol operativo. La casa pertenece al responsable vigente mediante `Casa.responsable_actual`. El código de casa puede repetirse entre residenciales. Un parámetro `colonia`, el rol del cliente o un identificador de usuario no conceden acceso.

### Ejemplo reproducible con PowerShell

Con el servidor en marcha, abrí otra consola. El ejemplo lee el saldo y cierra la sesión.

```powershell
$raiz = 'http://127.0.0.1:8765/api/v1/'
$inicio = Invoke-RestMethod -Uri ($raiz + 'csrf/') -SessionVariable sesion -MaximumRedirection 0
if ($inicio.demo_local -ne $true) { throw 'Servidor distinto de la demo local' }
$cuerpo = @{ username = 'residente.demo'; password = 'PruebaLocal-26' } | ConvertTo-Json
$perfil = Invoke-RestMethod -Method Post -Uri ($raiz + 'sesion/iniciar/') -WebSession $sesion -ContentType 'application/json' -Headers @{ 'X-CSRFToken' = $inicio.csrf } -Body $cuerpo
$casa = $perfil.casas[0].id
Invoke-RestMethod -Uri ($raiz + "casas/$casa/cuenta/") -WebSession $sesion
$token = $sesion.Cookies.GetCookies([uri]$raiz)['csrftoken'].Value
Invoke-RestMethod -Method Delete -Uri ($raiz + 'sesion/') -WebSession $sesion -Headers @{ 'X-CSRFToken' = $token }
```

## Operaciones

Las rutas de esta tabla son relativas a `/api/v1/`. En los listados se recibe un arreglo en orden reciente. Los identificadores de casa, pase y alerta son enteros. El contrato indica los campos exactos y los tipos.

| Método | Ruta | Quién | Resultado |
| --- | --- | --- | --- |
| GET | `csrf/` | Público | Token y cookie de protección |
| POST | `sesion/iniciar/` | Público con CSRF | Perfil y sesión nueva |
| GET | `sesion/` | Ambos | Perfil vigente, residencial, casas y día local |
| DELETE | `sesion/` | Ambos | Cierre con estado 204 |
| GET | `casas/{casa_id}/cuenta/` | Residente | Saldo total del responsable en esa residencial y hasta 24 cuotas sin anuladas |
| GET | `casas/{casa_id}/cuenta/?vista=meses` | Residente | Resumen con importes nulos para cuotas parciales. El total también es nulo si hay alguna cuota parcial, incluso fuera de las últimas 24 |
| GET y POST | `casas/{casa_id}/comprobantes/calendario/` | Residente | Calendario de tres años y comprobante con importes por mes |
| GET | `casas/{casa_id}/comprobantes/` | Residente | Casa, meses disponibles con saldo en centavos, métodos, bancos y últimos 20 envíos propios para esa casa |
| POST | `casas/{casa_id}/comprobantes/` | Residente | Envío para revisión de Tesorería con estado 201 y comprobante pendiente |
| GET, POST | `casas/{casa_id}/perfil/` | Residente | Ver y modificar los datos de mi cuenta |
| GET, POST | `casas/{casa_id}/vehiculos/` | Residente | Listar y registrar vehículos de mi casa |
| GET | `casas/{casa_id}/comunicados/` | Residente | Comunicados activos de la residencial |
| GET | `casas/{casa_id}/comunicados/{id}/{tipo}/` | Residente | Imagen o adjunto de un comunicado |
| GET, POST | `casas/{casa_id}/clasificados/` | Residente | Listar y publicar anuncios |
| GET | `casas/{casa_id}/clasificados/{id}/imagen/` | Residente | Foto de un anuncio activo |
| GET | `casas/{casa_id}/visitas/` | Residente | Hasta 50 pases propios |
| POST | `casas/{casa_id}/visitas/` | Residente | Pase, enlace QR y clave, estado 201 |
| DELETE | `casas/{casa_id}/visitas/{id}/` | Residente | Desactivación lógica, estado 204 |
| POST | `guardia/visitas/verificar/` | Guardia | Identidad de la visita, casa y vigencia, sin consumir usos |
| POST | `guardia/visitas/{id}/ingresos/` | Guardia | Registro con foto y aviso en cola para el creador del pase |
| GET y POST | `guardia/visitas/manual/` | Guardia | Viviendas activas por código y registro de visita vehicular sin QR |
| GET | `casas/{casa_id}/sos/` | Residente | Hasta 20 alertas propias |
| POST | `casas/{casa_id}/sos/` | Residente | Alerta y avisos en cola para guardias habilitados de la residencial, estado 201 |
| GET | `guardia/sos/` | Guardia | Hasta 100 alertas abiertas con casa y residente |
| GET | `sos/activas/` | Ambos | Hasta 100 alertas abiertas de la residencial para caseta o propias para el residente |
| POST | `android/sos/` | Ambos | Vincular o renovar la instalación con la sesión y la residencial activa |
| DELETE | `android/sos/` | Ambos | Dar de baja el push de SOS de la sesión |
| POST | `guardia/sos/{id}/` | Guardia | Tomar una alerta o cerrar la propia |

### Más en la aplicación del residente

Cada solicitud comprueba el rol, la residencial activa y el responsable vigente de la casa. Al cambiar de vivienda, usá la nueva ruta. El perfil pertenece al usuario aunque tenga más de una casa. Los vehículos dependen de la casa seleccionada. Los anuncios y los comunicados se comparten dentro de la residencial.

#### Mi perfil

El GET devuelve `usuario`, los datos del formulario, `correo_requerido` y las opciones de `bancos` con `valor` y `nombre`. Tratá los datos de contacto y bancarios como privados. Evitá registrar cuerpos, cookies y contraseñas en las trazas.

Enviá `nombre` y los cambios por POST JSON. Los campos opcionales omitidos conservan su valor. Una cadena vacía borra un campo opcional. Para cuentas que ingresan con correo, modificar `correo` cambia también el usuario de acceso. El portal y Flutter comparten la validación y escritura de `PerfilResidenteForm`.

```json
{"nombre":"Ana","apellido":"Martínez","correo":"ana@example.org","telefono":"","banco":"","numero_cuenta":""}
```

Para cambiar la contraseña, enviá juntos `password_actual`, `password_nueva` y `confirmar_password`. Omití los tres para conservarla. El POST devuelve la estructura de `GET sesion/` con el nombre actualizado. Guardá las nuevas cookies cuando Django rote la sesión. Si probás esta opción en la demo, el botón de acceso rápido seguirá usando la clave inicial. Ingresá manualmente con la nueva.

#### Mis vehículos

El listado incluye los vehículos activos del responsable y casa actuales. El POST acepta `placa`, `tipo` y, opcionalmente, `marca`, `modelo`, `color` y `descripcion`. Los tipos admitidos son `AUTOMOVIL`, `MOTOCICLETA`, `PICKUP` y `OTRO`. El servidor normaliza la placa, asigna casa, responsable y residencial, y devuelve 201. La misma placa en esa residencial genera 409.

#### Comunicados y clasificados

Ambos listados aceptan `?pagina=1`, con 30 registros por página en orden descendente de publicación. Comunicados solo admite lectura. En clasificados el POST requiere `titulo` y `descripcion`. Acepta `telefono`, `precio` positivo en HNL con hasta dos decimales e `imagen` opcionales. Usá JSON sin foto o `multipart/form-data` para adjuntar un JPG, PNG o WebP de hasta 8 MB. Omití el precio si queda vacío. El alta devuelve 201 y el anuncio queda visible para los residentes de la misma residencial.

Cuando `tiene_imagen` es verdadero, consultá `imagen/` bajo el identificador de la publicación. Si el comunicado trae un nombre en `adjunto`, descargalo desde `adjunto/`. En ambos casos enviá las cookies y `Accept: */*`. Las rutas vuelven a comprobar permisos y vigencia, y entregan el contenido como `application/octet-stream` con caché privada deshabilitada. La app limita cada descarga a 20 MB. La respuesta del listado omite las rutas de almacenamiento.

### Visita y control en caseta

- Creá un pase con `{"nombre_visitante":"Elena Rivera","fecha_inicio":"2027-01-15","tipo":"VISITA","max_usos":1}`. Elegí hoy o una fecha futura en Honduras. También se admite `SERVICIO` y entre 1 y 100 usos durante el día indicado.
- Enviá `{"codigo":"AB12CD34"}` sustituyendo el ejemplo por `clave_acceso` o el valor íntegro de `qr`. La URL debe coincidir con el servidor que emitió el pase. El código es una credencial de acceso, evitá imprimirlo en registros. El enlace de la demo es local.
- Para registrar, enviá `multipart/form-data` con `foto` (JPG, PNG o WebP, hasta 8 MB) y `operacion` (UUID nuevo para cada ingreso). La caseta confirma el registro tras recibir la respuesta. Si hay incertidumbre, repetí la misma operación con el mismo guardia y el mismo UUID. Recibirás el registro existente. No generés otro UUID para reintentar.
- `visitas/servicios.py` bloquea el pase en PostgreSQL, comprueba nuevamente su vigencia y agrupa el ingreso, el uso y la cola en una transacción. Un escaneo por sí solo nunca genera un aviso.

### Visita vehicular sin QR

Desde **Caseta** o **Ingresos**, el guardia puede registrar una visita sin pase. El GET devuelve solamente `id` y `codigo` de las viviendas activas de su residencial. El registro es una anotación en la bitácora vehicular. El guardia comprueba la autorización antes de confirmar la entrada.

Enviá un POST multipart con CSRF, `operacion` (UUID nuevo por ingreso), `conductor`, `placa` y entre 1 y 8 partes llamadas `fotos`, cada una en JPG, PNG o WebP de hasta 8 MB. Son opcionales `identidad_conductor`, `personas`, `casa_destino` (id), `marca_modelo`, `color` y `observaciones`. El servidor determina guardia, hora, residencial y tipo visitante. Una placa registrada a nombre de un residente no sustituye el destino seleccionado.

La respuesta 200 devuelve `id` y `fecha_entrada`. Ante un corte, repetí la misma operación con los mismos datos y archivos. El UUID impide duplicar la entrada. Un conflicto 409 se revisa en el historial. Las fotos usan el almacenamiento privado de entradas. Este flujo no crea pases ni dispara la notificación del creador de un QR.

### Subir comprobante en dos pasos

1. Consultá `GET casas/{casa_id}/comprobantes/calendario/`. El campo `actual` indica el mes en Honduras, con formato AAAA-MM. Los 36 registros de `meses` incluyen el año anterior, el actual y el siguiente. La lectura no crea cuotas. Preseleccioná el mes actual solo si está disponible. Conservá la selección al cambiar de año.
2. Permití elegir meses no consecutivos en estado `DISPONIBLE`, `VENCIDA` o `PARCIAL`. Para los dos primeros se sugiere `monto_centavos`. En el último se muestra «Pago parcial» y se deja el importe en blanco para que el residente indique el abono. Los estados `EN_REVISION`, `PAGADA`, `ANULADA` y `SIN_TARIFA` no admiten selección.
3. Enviá a la misma ruta un POST multipart con CSRF, `archivo`, `monto`, `metodo_pago` y un solo campo `abonos` con una lista JSON. Aplican los mismos límites de adjuntos y campos de banco y comentario que en el formulario anterior. Para un total de L 1,000.00, el valor de `abonos` podría ser el siguiente.

```json
[{"periodo":"2026-12","monto":"300.00"},{"periodo":"2027-02","monto":"700.00"}]
```

Cada mes debe ser único. Los importes positivos de hasta dos decimales deben sumar el total y estar dentro de los saldos vigentes. El servidor comprueba la vivienda y las cuotas en la transacción y vuelve a validar los montos al aprobar. Un envío 201 queda en revisión. Ante un corte, consultá los envíos antes de repetirlo. Si la nueva ruta no existe, evitá enviar la selección por la ruta antigua porque su regla de aplicación es distinta.

### Compatibilidad con comprobantes anteriores

Los APK anteriores consultan `GET casas/{casa_id}/comprobantes/`. El campo `meses` parte del primer mes pendiente o del siguiente disponible. La consulta calcula importes según cuotas y tarifas vigentes sin generar cargos. Si la lista está vacía, consultá a Tesorería. Para cada método o banco usá el valor de `codigo`.

Usá `POST` en la misma ruta, con sesión, CSRF y `multipart/form-data`. El cliente envía un archivo por solicitud. El límite para fotos es de 128 MB y para PDF es de 8 MB. El servidor normaliza el nombre. Usá únicamente archivos ficticios en la demo.

| Campo | Ejemplo ficticio | Regla |
| --- | --- | --- |
| `periodos` | `2026-12,2027-01` | Meses consecutivos a partir del más antiguo, separados por comas |
| `monto` | `850.00` | Lempiras, hasta dos decimales. Se puede abonar una parte del último mes |
| `metodo_pago` | `TRANSFERENCIA` | Código de la lista de métodos |
| `archivo` | `ejemplo.png` | Imagen o PDF del comprobante |
| `banco`, `numero_cuenta`, `comentario` | Se pueden omitir | Datos de destino y comentario opcionales |

Un envío válido devuelve `id`, `estado`, `monto`, `created_at` y `periodos_solicitados`. El estado inicial es `PENDIENTE`. La API omite el archivo y los datos bancarios en las respuestas. Si se interrumpe un envío, consultá los envíos recientes antes de repetirlo. El envío de comprobantes no es idempotente.

El portal y la API comparten `ComprobantePagoForm` y `registrar_comprobante_residente` en `facturacion/services/comprobantes.py`. La transacción verifica el responsable vigente, bloquea la residencial y las cuotas, valida el importe y guarda la solicitud junto con la auditoría. El saldo solo cambia al aprobar el pago. Ver [revisión de comprobantes](revision-comprobantes.md).

### SOS y cuenta

Para crear una alerta se envía `{"mensaje":"Simulación de prueba"}` con un máximo de 1000 caracteres. Un guardia envía `{"accion":"atender"}` y luego `{"accion":"cerrar"}`. La transición es NUEVA → ATENDIENDO → CERRADA. `comunidad/sos.py` impide que dos guardias tomen la misma alerta. Ante un corte de conexión, consultá la lista antes de repetir el SOS o la creación de un pase.

Un registro confirmado acredita que Django guardó la alerta. Una confirmación de atención solo se genera cuando un guardia autorizado pasa el SOS de NUEVA a ATENDIENDO. Un segundo intento devuelve 409. Al cerrar la alerta se descartan los avisos que ya perdieron vigencia. La recepción en Android requiere una sesión válida, permiso del sistema, conectividad y servicio de entrega. Ni la aceptación de FCM ni la lectura del aviso confirman que el guardia haya acudido a la vivienda.

### Avisos nativos de Android en Flutter

La aplicación de distribución apunta a `https://residencialsegura.com/api/v1/` y solicita permiso de notificaciones. Para residentes envía `avisos_residente: true` junto con el registro de Android. Si el campo se omite, se conserva el alcance de SOS de la demo. El servidor determina el rol, la sesión y la residencial. Desactivá el registro con DELETE antes de descartar la sesión.

La respuesta 201 del SOS incluye `aviso_encolado`. Si es falso, la alerta se conserva en la bandeja de la caseta y la app indica que hay que buscar otro medio de contacto. Un valor verdadero acredita una entrega en cola. Solo la acción del guardia confirma la atención.

| Evento | Destino y condición |
| --- | --- |
| Ingreso de visita | El residente que generó el pase, tras guardar la entrada. Verificar el QR por sí solo no genera el aviso. |
| Comprobante | El día 30 desde las 09:00 en Honduras, si la cuota del mismo mes sigue pendiente sin abonos ni comprobantes. En meses sin día 30 no se programa. |
| Pagos, solicitudes y reservas | El titular correspondiente recibe el cambio de estado mientras siga vigente. |
| Comunicado | Los residentes de la residencial asociada a la publicación. |
| SOS y atención | Guardias de la misma residencial y luego el residente que activó el SOS. |

1. Con una sesión iniciada, la app consulta `sos/activas/` al abrirse y cada cinco segundos en primer plano. El guardia ve la casa y el nombre del residente. El residente ve sus propios SOS de las casas de las que sigue siendo responsable. Este seguimiento funciona independientemente del permiso de Android.
2. La aplicación obtiene el token FCM y genera una clave aleatoria local de 32 bytes en base64url sin relleno. El POST autenticado a `android/sos/` lleva `token`, `instalacion` y la cabecera CSRF. El servidor calcula la huella y vincula la sesión vigente. La app vuelve a vincular al retomar la actividad o cambiar la contraseña. En caso de error de conexión reintenta. Al cerrar sesión, Django da de baja el dispositivo y Android borra la clave y las notificaciones.
3. `EntregaSOS` se dirige a los guardias autorizados de la misma residencial. `EntregaAviso` de tipo `SOS_ATENDIDO` se dirige únicamente a las instalaciones Flutter habilitadas del residente que lo generó. La cola distingue los avisos SOS de los avisos generales. Se requiere la migración `comunidad.0007_confirmacion_sos_android`.
4. FCM recibe solo el token de destino, el tipo y el número de entrega. Android consulta `GET /push/android/datos/{tipo}/{entrega}/` con el secreto de instalación como Bearer. El servidor revalida sesión, rol, vivienda cuando corresponde, vigencia y permisos. Si el SOS quedó obsoleto, devuelve 404. `POST /push/android/renovar/` actualiza el token sin perder el alcance. Nunca registres tokens ni secretos en trazas.
5. Al tocar la notificación, Flutter abre el SOS en la cuenta activa. El guardia debe confirmar **Voy a atender** para comunicarle al residente que tomó la alerta.

#### Prueba con datos ficticios

En esta PC, con el servidor de demostración activo, usá otra consola en la raíz Django.

```powershell
.\.venv\Scripts\python.exe -u scripts\push_demo_android.py
```

El emisor requiere el adaptador SSH privado local `tmp/rs_opal_connection.py` y su configuración de host conocido. Este adaptador no se distribuye en Git. El envío usa la credencial FCM que permanece en Opalstack sin publicar código ni guardar alertas en la base remota. El emisor solo permite la base SQLite de desarrollo, los dos usuarios de demostración, instalaciones Android de SOS y los dos tipos de aviso. Solo debe ejecutarse una instancia. Si se detiene abruptamente, la marca de actividad caduca en 45 segundos.

Probá con dos dispositivos distintos conectados al mismo servidor, uno por rol. Aceptá el permiso de notificaciones y verificá la campana. Las notificaciones de la demo muestran **PRUEBA**. Conservá la conexión USB y la conexión a Internet para probarlas en segundo plano. No se ha habilitado APNs en iOS ni se debe generar una emergencia en producción para probar la demo.

El saldo se calcula con `facturacion.services.cuotas.obtener_saldo_casa` y se expresa en HNL como cadena decimal. El total puede abarcar más meses que la lista. Esta consulta no genera cuotas ni acepta comprobantes. Ver [cuotas automáticas](cuotas-automaticas.md) y [revisión de comprobantes](revision-comprobantes.md).

## Errores y pruebas

| HTTP | Interpretación y acción |
| --- | --- |
| 400 | Corregir los campos. El cuerpo puede ser `{"mensaje":["Este campo es requerido."]}`. |
| 401 | Credenciales incorrectas o sesión terminada. Volver al acceso. |
| 403 | Revisar rol, asignación, contraseña temporal o CSRF. |
| 404 | Ruta inactiva o recurso inexistente o fuera del ámbito permitido. |
| 409 | Placa duplicada, pase o alerta con estado modificado. Revisar el mensaje y actualizar. |
| 415 | Revisar JSON o el tipo multipart para fotos. |
| 429 | Esperar el intervalo de `Retry-After`. El límite inicial es 15 accesos/minuto por IP y 30 verificaciones/minuto por usuario. |
| 5xx o corte | No asumir que la escritura falló. Reconciliar antes de reintentar. |

Los errores generales suelen devolver `{"detail":"..."}`. Evitá almacenar cookies, fotos, QR, claves y mensajes de emergencia en logs o informes de errores.

```powershell
.\.venv\Scripts\python.exe manage.py check --settings=myproject.settings_movil_local
.\.venv\Scripts\python.exe manage.py test api accounts.test_colonia visitas comunidad --settings=myproject.settings_movil_local
.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn --file docs/api-v1.yaml --settings=myproject.settings_movil_local
```

Para verificar bloqueos de filas, usá PostgreSQL. El script crea un clúster temporal en una carpeta nueva, con puerto local aleatorio y credenciales efímeras. Lo apaga y retira al finalizar. SQLite omite las pruebas que requieren esos bloqueos.

```powershell
$env:PG_BIN = 'C:\Program Files\PostgreSQL\17\bin'
.\.venv\Scripts\python.exe scripts\probar_api_postgres.py api accounts.test_colonia visitas comunidad
```

## Mantenimiento y salida gradual

Para desplegar el calendario y las visitas manuales, verificá antes el respaldo recuperable de PostgreSQL, multimedia y fotos privadas. Revisá el plan de migración. `accesos.0006_entrada_manual` crea una tabla adicional, sin actualizar las entradas históricas. Los importes por período se guardan en el JSON existente de los nuevos comprobantes. No se convierten ni recalculan pagos anteriores.

Aplicá la migración y actualizá los procesos de Django antes de entregar el APK. Verificá en un entorno de pruebas el historial anterior, las fotos privadas, la revisión de solicitudes antiguas y los nuevos importes. Si se necesita detener el lanzamiento, bloqueá las dos rutas nuevas y conservá la tabla, los registros y los adjuntos. Mantené el código de revisión que entiende los importes mientras existan comprobantes distribuidos. Una reversión de la migración eliminaría los detalles nuevos.

- Las rutas están en `api/v1/urls.py`. El control de acceso común vive en `base.py`. Cada módulo agrupa serializadores, validación y vistas de un área. Las reglas compartidas con el portal permanecen en los servicios de dominio.
- Cada nueva operación necesita pruebas de rol, dos residenciales, respuesta y errores, junto con el esquema actualizado. Los cambios incompatibles requieren otra versión de ruta.
- Antes de desplegar, revisar el conjunto de cambios del portal y dependencias, resolver fallos de regresión, preparar respaldo restaurable y probar en un entorno independiente con PostgreSQL, HTTPS y credenciales de prueba. Ensayar el APK 1.3.1 y el portal. Revisar IP del proxy y caché compartida para límites, tamaño máximo de cargas y manejo de cookies.
- `DJANGO_API_MOVIL=1` habilita la API para residentes y guardias activos. Se comprueban rol, residencial y vivienda en cada solicitud. Mantené `DEBUG=False` en servidores públicos. Nunca despliegues `settings_movil_local`.
- Para deshabilitar las rutas, retirar la variable o usar `DJANGO_API_MOVIL=0` y reiniciar el proceso de Django. El interruptor solo controla las rutas móviles. Si el portal presenta una regresión, restaurar el código y las dependencias de la versión anterior según el procedimiento de despliegue. Preservar los registros válidos.
