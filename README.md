# Residencial Segura

Residencial Segura es una aplicación Django para administrar varias colonias en Honduras. Tesorería registra cuotas, revisa comprobantes y emite recibos. Los guardias controlan vehículos y visitas y atienden alertas SOS. Cada residente puede consultar sus pagos, registrar visitas y solicitar reservas desde el portal. El repositorio conserva el nombre `paseseguro`.

## Aplicación móvil

La [guía de la API v1](docs/api-movil.md) incluye la demo local y el contrato [OpenAPI](docs/api-v1.yaml). La API requiere `DJANGO_API_MOVIL=1`. La versión Flutter 2.0.0 se conecta por HTTPS y admite residentes y guardias activos. Para ensayar visitas y SOS, usá datos ficticios de una residencial destinada a pruebas y coordiná con sus guardias.

## Levantar el proyecto en Windows

Necesitás Git, Python 3.13 y una copia del repositorio. Abrí PowerShell en la carpeta que contiene `manage.py`. En una copia nueva podés empezar con SQLite. Si ya trabajás con esta aplicación, revisá primero qué base de desarrollo está configurada, porque `migrate` aplica cambios a esa base.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver
```

Creá una cuenta **local** cuando Django te pida el usuario y la contraseña. Con el servidor en marcha, abrí [la aplicación](http://127.0.0.1:8000/) o entrá a [superadministración](http://127.0.0.1:8000/super-administrador/) para crear tu primera residencial. También tenés el [administrador de Django](http://127.0.0.1:8000/admin/). La configuración de correo del ejemplo muestra los mensajes en esa consola durante la prueba.

### Elegir la base de datos

Django elige la conexión en este orden, según [la configuración del proyecto](myproject/settings.py).

1. Si definís `DB_NAME`, usa PostgreSQL con `DB_USER`, `DB_PASSWORD`, `DB_HOST` y `DB_PORT`. Para trabajar en tu máquina, creá una base local y asignale un usuario con permisos para aplicar las migraciones.
2. Si falta `DB_NAME`, intenta cargar `DATABASES` desde `local_settings.py`, un archivo privado en la raíz. Esta opción también se ha usado para PostgreSQL en Windows.
3. En una copia nueva sin esas configuraciones, usa `db.sqlite3` en la raíz. Las migraciones crean la base y sus tablas.

### Pruebas

| Qué querés comprobar | Comando en PowerShell |
| --- | --- |
| Permisos y aislamiento entre colonias | `.\.venv\Scripts\python.exe manage.py test accounts.test_colonia` |
| Cambios en modelos que necesitan migración | `.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` |
| Suite completa | `.\.venv\Scripts\python.exe manage.py test` |

Para probar aprobaciones simultáneas de un pago, usá PostgreSQL de desarrollo. Esa prueba requiere bloqueo de filas y Django la omite en SQLite. El usuario de PostgreSQL que ejecuta la suite necesita poder crear la base de pruebas. [Casos de simulación](docs/simulacion-sistema.md)

## Dónde trabajar

| Si vas a cambiar… | Empezá por… |
| --- | --- |
| Usuarios, roles o acceso por residencial | `accounts/`. La función `colonias_permitidas` en `accounts/permissions.py` determina qué residenciales puede ver un usuario. |
| Viviendas y residentes | `colonias/` contiene las viviendas y `residentes/` sus responsables. Una vivienda se identifica por colonia y código. |
| Cuotas, pagos o recibos | `facturacion/services/` contiene las operaciones de tesorería. [Cuotas automáticas](docs/cuotas-automaticas.md) · [Revisión de comprobantes](docs/revision-comprobantes.md) |
| Caseta, visitas, SOS o reservas | `accesos/` gestiona el padrón y las entradas, `visitas/` los pases, `comunidad/` los avisos y `reservas/` los espacios comunes. |
| Pantallas web o Android | El portal usa plantillas Django, Bootstrap y recursos en `core/static/core/`. Flutter 2.0.0 usa la [API móvil](docs/api-movil.md). La versión Android 1.3.1 usaba una [Trusted Web Activity](docs/android-apk.md). |

## Desplegar una versión en Opalstack

El sitio público es [residencialsegura.com](https://residencialsegura.com/). Los despliegues realizados usan SSH, PostgreSQL y uWSGI. El directorio de la aplicación es `$HOME/apps/paseseguro`. Dentro están `myproject/` (la carpeta que contiene el `manage.py` remoto), `env/` (el entorno Python), `production.env` (la configuración privada) y los scripts `stop` y `start`.

1. **Prepará la versión.** Ejecutá las pruebas relevantes y revisá las diferencias entre los archivos que vas a publicar y los que están en el servidor. Los despliegues anteriores han incluido transferencias selectivas por SSH. Guardá la revisión Git o la lista exacta de archivos de la entrega.
2. **Respaldá antes de copiar.** Conservá el código que vas a reemplazar, la configuración privada y un respaldo PostgreSQL en formato personalizado (`pg_dump -Fc`). Comprobá que el respaldo se pueda leer con `pg_restore -l`. Incluí en los respaldos las cargas públicas y privadas.
3. **Transferí el código y sus migraciones** a `$HOME/apps/paseseguro/myproject/`. Si cambiaron las dependencias, instalalas allí con el Python de `$HOME/apps/paseseguro/env/` y el `requirements.txt` de esa versión.
4. **Aplicá y reiniciá.** Una vez cargada la versión, ejecutá este bloque en la sesión SSH del usuario de la aplicación. Se detiene si falla un paso.

```sh
(
  set -e
  app_dir="$HOME/apps/paseseguro"
  set -a
  . "$app_dir/production.env"
  set +a
  cd "$app_dir/myproject"
  "$app_dir/env/bin/python" manage.py check
  "$app_dir/env/bin/python" manage.py migrate --plan
  "$app_dir/env/bin/python" manage.py migrate --noinput
  "$app_dir/env/bin/python" manage.py collectstatic --noinput
  "$app_dir/stop"
  "$app_dir/start"
)
```

Después del reinicio, abrí [el login de producción](https://residencialsegura.com/login/) y comprobá el flujo que cambiaste. Si necesitás volver atrás, revisá la compatibilidad del código anterior con las migraciones aplicadas. Restaurar una base anterior puede perder operaciones registradas desde el respaldo.

### Archivos y procesos que viven fuera del código

- **Archivos subidos.** Nginx sirve `/static/uploads/` mediante un enlace a la carpeta persistente `$HOME/apps/paseseguro/media`. Usá `collectstatic --noinput` y evitá `--clear` para conservar las cargas. Las fotos de entradas se guardan aparte, bajo `DJANGO_PRIVATE_MEDIA_ROOT`, y se consultan con permisos. [Media en Opalstack](docs/opalstack-media.md) · [Fotos de entradas](docs/fotos-entradas.md)
- **Cuotas.** Una tarea de cron ejecuta `manage.py sincronizar_cuotas` a los siete minutos de cada hora. Usa `flock` para evitar ejecuciones superpuestas. [Cuotas automáticas](docs/cuotas-automaticas.md)
- **Notificaciones push.** Además de uWSGI, un proceso ejecuta `manage.py procesar_push --loop`. El lanzador usa `flock`, carga `production.env` y requiere la configuración VAPID. Ante un problema de entrega, revisá el proceso y la cola. [Lanzador del repositorio](scripts/run-push-worker.sh) · [Push y SOS](docs/android-push-sos.md)
- **Correo.** Producción configura el servidor SMTP y el remitente en `production.env`. Las credenciales, las claves de notificación y la firma de Android se guardan fuera de Git. [Configuración de correo](docs/revision-comprobantes.md)
