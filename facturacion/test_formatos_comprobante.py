import os
from io import BytesIO
from pathlib import Path
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from .adjuntos import validar_adjunto, vista_previa_imagen


MUESTRAS = Path(__file__).with_name("testdata")


class FormatosComprobanteTests(SimpleTestCase):
    def comprobar_formato(self, contenido, extensiones, dimensiones_previa=None):
        # El teléfono puede entregar un archivo convertido con nombre y tipo desactualizados.
        archivo = SimpleUploadedFile("foto.jpg", contenido, content_type="application/octet-stream")
        guardado = validar_adjunto(archivo)
        self.assertIn(Path(guardado.name).suffix, extensiones)
        self.assertEqual(guardado.read(), contenido)
        if dimensiones_previa:
            guardado.seek(0)
            with Image.open(BytesIO(vista_previa_imagen(guardado))) as previa:
                self.assertEqual((previa.format, previa.size), ("JPEG", dimensiones_previa))
                previa.load()

    def test_formatos_de_capturas_y_fotos_se_reconocen_por_contenido(self):
        imagen = Image.new("RGB", (32, 24), "navy")
        for formato, extensiones in (
            ("JPEG", (".jpg", ".jpeg")), ("PNG", (".png",)), ("GIF", (".gif",)),
            ("BMP", (".bmp",)), ("TIFF", (".tif", ".tiff")),
        ):
            with self.subTest(formato=formato), BytesIO() as datos:
                imagen.save(datos, format=formato)
                dimensiones = imagen.size if formato in ("BMP", "TIFF") else None
                self.comprobar_formato(datos.getvalue(), extensiones, dimensiones)

    def test_webp_avif_jpeg2000_e_ico(self):
        for extension, dimensiones in ((".webp", None), (".avif", (32, 24)), (".jp2", (32, 24)), (".ico", (32, 32))):
            with self.subTest(extension=extension):
                self.comprobar_formato((MUESTRAS / f"comprobante{extension}").read_bytes(), (extension,), dimensiones)

    def test_tamano_maximo_de_imagen_segun_metadatos_de_la_carga(self):
        datos = (MUESTRAS / "comprobante.webp").read_bytes()
        foto = SimpleUploadedFile("foto.webp", datos)
        foto.size = 128 * 1024 * 1024
        self.assertEqual(validar_adjunto(foto).read(), datos)
        foto.seek(0)
        foto.size += 1
        with self.assertRaisesRegex(ValidationError, "128 MB"):
            validar_adjunto(foto)

    @skipUnless(os.environ.get("DJANGO_MAGICK_BIN"), "Se necesita el decodificador de DNG y JPEG XL.")
    def test_foto_raw_dng_y_jpeg_xl(self):
        for extension, dimensiones in ((".dng", (48, 32)), (".jxl", (32, 24))):
            with self.subTest(extension=extension):
                self.comprobar_formato((MUESTRAS / f"comprobante{extension}").read_bytes(), (extension,), dimensiones)
