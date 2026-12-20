from uuid import uuid4

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from facturacion.adjuntos import vista_previa_imagen


FORMATOS_ADICIONALES = {
    "DIB": ".dib", "DDS": ".dds", "ICNS": ".icns", "PCX": ".pcx",
    "PPM": ".ppm", "PSD": ".psd", "QOI": ".qoi", "SGI": ".sgi",
    "TGA": ".tga", "XBM": ".xbm", "XPM": ".xpm",
}


class ImagenColoniaInput(forms.ClearableFileInput):
    template_name = "colonias/imagen_widget.html"


class CampoImagenColonia(forms.FileField):
    widget = ImagenColoniaInput(attrs={
        "accept": "image/*,.heic,.heif,.avif,.dng,.jxl,.jp2,.tif,.tiff,.svg,.psd,.qoi,.tga,.pcx",
    })

    def to_python(self, data):
        archivo = super().to_python(data)
        if archivo is None:
            return None
        if archivo.size > 128 * 1024 * 1024:
            raise ValidationError("La imagen de la colonia no puede superar 128 MB.")
        try:
            jpeg = vista_previa_imagen(archivo, formatos_adicionales=FORMATOS_ADICIONALES, fondo_blanco=True)
        except ValidationError as exc:
            raise ValidationError("No se pudo leer la imagen de la colonia. Seleccioná una imagen válida.") from exc
        finally:
            archivo.seek(0)
        return ContentFile(jpeg, name=f"{uuid4().hex}.jpg")
