# Revisión de comprobantes por tesorería

Al abrir **Solicitudes de comprobantes**, Tesorería ve primero los **Pendientes**,
ordenados del más antiguo al más reciente. La pestaña **Rechazados** permite
consultar los rechazos con el mismo filtro de residente y orden seleccionado.
Las fotos se amplían al pulsar su miniatura y los PDF se abren desde **Ver PDF**.
El archivo original siempre queda disponible.

Al inscribirse, desde el portal o en tesorería se puede adjuntar una foto o
captura directamente desde la galería del iPhone o Android. Se admiten JPEG
(incluido JFIF), PNG, WebP, GIF, HEIC/HEIF, AVIF, DNG/ProRAW, JPEG XL, TIFF,
BMP, JPEG 2000 e ICO. Si el teléfono convierte la foto y conserva su nombre
anterior, la aplicación reconoce el contenido y ajusta la extensión. También
acepta imágenes sin extensión. El máximo por archivo es de 128 MB para una
imagen y de 8 MB para un PDF.

Tesorería puede ampliar la foto y abrir el original, incluso cuando el navegador
necesita una vista previa JPEG. En los archivos animados o con varias imágenes
la vista previa generada muestra una sola imagen. Para los DNG que requieren un
códec específico se intenta leer también la previsualización incorporada por
la cámara.

### Lector de fotos en el servidor

Definí `DJANGO_MAGICK_BIN` con la ruta absoluta a ImageMagick 7 o a su lanzador.
La instalación debe incluir HEIC/HEIF, AVIF, WebP, DNG (LibRaw), JXL, TIFF y JP2.
Podés comprobar los lectores con `magick -list format`. Con el mismo entorno
que usa Django, ejecutá `manage.py test facturacion.test_formatos_comprobante`
para probar la carga y la generación de vistas previas. Django procesa el archivo
en el servidor y conserva los bytes originales.

### Distribución por mes desde la app

En los envíos del calendario, Tesorería ve el importe que el residente asignó a
cada mes. La distribución se conserva en `periodos_solicitados` con año, mes
y monto decimal. Al aprobar se acredita exactamente lo indicado, aunque queden
meses anteriores pendientes. Si cambió la asignación de la vivienda, falta una
cuota o un abono supera el saldo, se detiene la aprobación completa. Para
corregir los meses o importes, rechazá el comprobante y solicitá uno nuevo.

Un abono aprobado deja la cuota en **Pago parcial** hasta cubrirla. Tesorería
conserva el saldo. En la nueva app se puede volver a abonar al mismo mes sin
mostrar el remanente. Mientras haya un comprobante en revisión para ese mes,
el calendario no permite otro envío para esa cuota.

### Solicitudes sin distribución por mes

En los comprobantes tradicionales de un solo mes, el tesorero puede corregir
año y mes antes de **Guardar y aceptar comprobante**.
Se aplica el pago al período corregido, se conserva el período original y se
registra la revisión en auditoría. La aprobación bloquea una segunda aplicación
o un cambio de período posterior. Un rechazo no registra pagos. Si el monto
excede el saldo, se revierte toda la operación y se muestra el motivo.

Al guardar la revisión se intenta notificar al residente. Se usa el correo del
usuario que envió el comprobante y, si está vacío, el del responsable asociado.
Si ambos están vacíos, se omite el envío. **Enviar correo** notifica únicamente
el estado actual: no acepta el comprobante ni cambia cuotas, períodos o saldos.
Un fallo SMTP no revierte el pago y permite reintentar con ese botón.
El listado muestra la fecha y el estado del último correo enviado.

## Correo en producción

Configurar en el archivo privado `production.env`:

```sh
EMAIL_HOST=servidor-smtp-del-remitente
EMAIL_PORT=587
EMAIL_HOST_USER=cuenta-del-remitente
EMAIL_HOST_PASSWORD=secreto
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false
DEFAULT_FROM_EMAIL=cuenta-del-remitente
```

Para SSL en puerto 465 usar TLS=false y SSL=true. Reiniciar Django después de
cambiar variables. No guardar secretos en Git. El backend de pruebas usa memoria
y no entrega correo real. Un envío aceptado por SMTP no garantiza llegada a la
bandeja de entrada: revisar rebotes y configuración del dominio del remitente.
