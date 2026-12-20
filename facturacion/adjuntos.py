import os
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.core.exceptions import ValidationError
from PIL import Image, ImageOps
from PIL.JpegImagePlugin import JpegImageFile
from PIL.PngImagePlugin import PngImageFile


EXTENSIONES_DIRECTAS = (".jpg", ".jpeg", ".png", ".gif", ".webp")
EXTENSIONES_CON_PREVIA = (".heic", ".heif", ".avif", ".tiff", ".bmp", ".dng", ".jxl", ".jp2", ".ico")
FORMATOS_PIL = {
    "JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "GIF": ".gif", "WEBP": ".webp",
    "TIFF": ".tiff", "BMP": ".bmp", "JPEG2000": ".jp2", "ICO": ".ico", "AVIF": ".avif",
}
LECTORES_MAGICK = {
    ".heic": "HEIC", ".heif": "HEIC", ".avif": "AVIF", ".jxl": "JXL", ".dng": "DNG",
    ".webp": "WEBP", ".jp2": "JP2", ".tiff": "TIFF",
}
ERROR_IMAGEN = "No se pudo leer la imagen del comprobante. Volvé a seleccionar la foto original."
ERRORES_IMAGEN = (OSError, ValueError, SyntaxError, OverflowError, RuntimeError, EOFError, Image.DecompressionBombError)


def _es_dng(archivo, encabezado):
    # DNG es un TIFF con la etiqueta DNGVersion (50706) en el primer directorio.
    orden = "little" if encabezado[:2] == b"II" else "big"
    grande = int.from_bytes(encabezado[2:4], orden) == 43
    inicio = encabezado[8:16] if grande else encabezado[4:8]
    archivo.seek(int.from_bytes(inicio, orden))
    cantidad = int.from_bytes(archivo.read(8 if grande else 2), orden)
    largo = 20 if grande else 12
    if cantidad > 65535:
        raise ValidationError(ERROR_IMAGEN)
    entradas = archivo.read(cantidad * largo)
    return any(int.from_bytes(entradas[i:i + 2], orden) == 50706 for i in range(0, len(entradas), largo))


def _extension_especial(archivo, encabezado):
    if encabezado[4:8] == b"ftyp":
        largo = min(int.from_bytes(encabezado[:4], "big"), len(encabezado))
        marcas = {encabezado[8:12], *(encabezado[i:i + 4] for i in range(16, largo, 4))}
        if marcas & {b"avif", b"avis"}:
            return ".avif"
        if marcas & {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs"}:
            return ".heic"
        if marcas & {b"mif1", b"msf1"}:
            return ".heif"
    if encabezado.startswith((b"\xff\x0a", b"\x00\x00\x00\x0cJXL \r\n\x87\n")):
        return ".jxl"
    if encabezado.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")):
        return ".dng" if _es_dng(archivo, encabezado) else ".tiff"
    if encabezado[:4] == b"RIFF" and encabezado[8:12] == b"WEBP":
        return ".webp"
    if encabezado.startswith((b"\x00\x00\x00\x0cjP  \r\n\x87\n", b"\xff\x4f\xff\x51")):
        return ".jp2"
    return None


def _jpeg_magick(archivo, extension, ejecutable):
    # El lector y el nombre temporal son nuestros; el nombre de la carga nunca llega al comando.
    with TemporaryDirectory() as carpeta:
        origen = Path(carpeta) / "original"
        with origen.open("wb") as destino:
            shutil.copyfileobj(archivo, destino)
        comando = [
            ejecutable, "-limit", "thread", "1", "-limit", "memory", "128MiB",
            "-limit", "map", "256MiB", "-limit", "disk", "1GiB",
            "-limit", "width", "32768", "-limit", "height", "32768", "-limit", "list-length", "256",
            "-define", f"registry:temporary-path={carpeta}",
        ]
        entrada = f"{LECTORES_MAGICK[extension]}:{origen}[0]"
        salida = [entrada, "-auto-orient", "-thumbnail", "2560x2560>", "-background", "white",
                  "-alpha", "remove", "-alpha", "off", "-strip", "-quality", "88", "jpeg:-"]
        opciones = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "timeout": 45}
        try:
            resultado = subprocess.run(comando + salida, **opciones)
            if resultado.returncode and extension == ".dng":
                # Algunos ProRAW incluyen una previsualización aunque el RAW use un códec más nuevo.
                resultado = subprocess.run(comando + ["-define", "dng:read-thumbnails=true"] + salida, **opciones)
        except subprocess.TimeoutExpired as exc:
            raise ValidationError("La foto tardó demasiado en procesarse. Podés adjuntar una captura de pantalla.") from exc
        if resultado.returncode or not resultado.stdout.startswith(b"\xff\xd8"):
            raise ValidationError(ERROR_IMAGEN)
        return resultado.stdout


def _leer_imagen(archivo, encabezado, *, previa, formatos_adicionales=None, fondo_blanco=False):
    extension = _extension_especial(archivo, encabezado)
    archivo.seek(0)
    ejecutable = os.environ.get("DJANGO_MAGICK_BIN") or shutil.which("magick")
    if extension in LECTORES_MAGICK and ejecutable:
        return extension, _jpeg_magick(archivo, extension, ejecutable)

    if encabezado.startswith(b"\xff\xd8\xff"):
        # La galería Android puede entregar JPEG de 200 MP. Comprobamos el tamaño
        # antes de cargar píxeles, con el límite de este formulario.
        imagen = JpegImageFile(archivo)
        extension = ".jpg"
    elif encabezado.startswith(b"\x89PNG\r\n\x1a\n"):
        imagen = PngImageFile(archivo)
        extension = ".png"
    elif extension in (".heic", ".heif"):
        try:
            from pillow_heif import HeifImageFile
        except ImportError as exc:
            raise ValidationError("Se necesita el lector HEIC del servidor para abrir esta foto.") from exc
        imagen = HeifImageFile(archivo)
    else:
        # Abrir sólo formatos de imagen de la galería, nunca documentos ejecutables o vectoriales.
        Image.init()
        formatos = FORMATOS_PIL if not formatos_adicionales else {**FORMATOS_PIL, **formatos_adicionales}
        imagen = Image.open(archivo, formats=tuple(f for f in formatos if f in Image.OPEN))
        extension = extension or formatos[imagen.format]
    with imagen:
        if imagen.width * imagen.height > 210_000_000:
            raise ValidationError("La imagen supera los 210 megapíxeles.")
        if previa:
            imagen.thumbnail((2560, 2560))
            with BytesIO() as salida:
                orientada = ImageOps.exif_transpose(imagen)
                if fondo_blanco and ("A" in orientada.getbands() or "transparency" in orientada.info):
                    rgba = orientada.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, "white")
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    rgb = orientada.convert("RGB")
                rgb.save(salida, "JPEG", quality=88)
                return extension, salida.getvalue()
        if extension in EXTENSIONES_CON_PREVIA:
            imagen.load()
        else:
            imagen.verify()
        return extension, None


def vista_previa_imagen(archivo, *, formatos_adicionales=None, fondo_blanco=False):
    try:
        _, jpeg = _leer_imagen(
            archivo, archivo.read(128), previa=True, formatos_adicionales=formatos_adicionales, fondo_blanco=fondo_blanco,
        )
        return jpeg
    except ERRORES_IMAGEN as exc:
        raise ValidationError(ERROR_IMAGEN) from exc


def validar_adjunto(archivo, *, anonimizar=True):
    if archivo.size > 128 * 1024 * 1024:
        raise ValidationError("La imagen del comprobante no puede superar 128 MB.")
    nombre = Path(archivo.name)
    try:
        encabezado = archivo.read(128)
        if nombre.suffix.lower() == ".pdf":
            if archivo.size > 8 * 1024 * 1024:
                raise ValidationError("El PDF del comprobante no puede superar 8 MB.")
            if not encabezado.startswith(b"%PDF-"):
                raise ValidationError("Adjunta un PDF válido.")
            extension = ".pdf"
        else:
            extension, _ = _leer_imagen(archivo, encabezado, previa=False)
            if extension == ".jpg" and nombre.suffix.lower() == ".jpeg":
                extension = ".jpeg"
            tipo = {".jpg": "jpeg", ".jpeg": "jpeg", ".ico": "vnd.microsoft.icon", ".dng": "x-adobe-dng"}
            archivo.content_type = "image/" + tipo.get(extension, extension[1:])
    except ERRORES_IMAGEN as exc:
        raise ValidationError(ERROR_IMAGEN) from exc
    finally:
        archivo.seek(0)
    archivo.name = f"{uuid4().hex if anonimizar else nombre.stem}{extension}"
    return archivo
