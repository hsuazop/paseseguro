import os
import shutil
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from accounts.models import User
from colonias.forms import ColoniaForm
from colonias.models import Colonia


MUESTRAS = Path(__file__).resolve().parents[1] / "facturacion" / "testdata"


def imagen_subida(formato="PNG", tamano=(32, 24)):
    with Image.new("RGB", tamano, "teal") as imagen, BytesIO() as datos:
        imagen.save(datos, formato)
        return SimpleUploadedFile("foto." + formato.lower(), datos.getvalue(), "image/" + formato.lower())


class ImagenColoniaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin-foto-colonia", rol=User.Rol.ADMINISTRADOR)
        cls.superadmin = User.objects.create_superuser("super-foto-colonia", password=None)

    def setUp(self):
        self.media = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.client.force_login(self.admin)

    def datos(self, nombre):
        return {"nombre": nombre, "activa": "on", "cuota_casa": "500", "cuota_predeterminada": "500"}

    def crear(self, nombre, *, ruta="colonia_crear", imagen=None):
        datos = self.datos(nombre)
        if imagen is not None:
            datos["imagen"] = imagen
        respuesta = self.client.post(reverse(ruta), datos)
        self.assertEqual(respuesta.status_code, 302)
        return Colonia.objects.get(nombre=nombre)

    def comprobar_jpeg(self, colonia, tamano=None):
        with colonia.imagen.open("rb") as archivo, Image.open(archivo) as imagen:
            self.assertEqual(imagen.format, "JPEG")
            if tamano:
                self.assertEqual(imagen.size, tamano)
            imagen.load()

    def test_alta_opcional_y_foto_visible_en_la_ficha(self):
        form = self.client.get(reverse("colonia_crear"))
        self.assertContains(form, 'enctype="multipart/form-data"')
        self.assertContains(form, 'name="imagen"')
        self.assertContains(form, "core/imagen-colonia.js")
        self.assertFalse(form.context["form"].fields["imagen"].required)
        self.assertFalse(self.crear("Sin foto").imagen)
        colonia = self.crear("Con foto", imagen=imagen_subida())
        self.comprobar_jpeg(colonia, (32, 24))
        ficha = self.client.get(reverse("colonia_detalle", args=[colonia.pk]))
        self.assertContains(ficha, f'src="{colonia.imagen.url}"')

    def test_edicion_conserva_reemplaza_y_quita_la_imagen(self):
        colonia = self.crear("Residencial de prueba", imagen=imagen_subida())
        editar = reverse("colonia_editar", args=[colonia.pk])
        anterior = colonia.imagen.name
        self.assertContains(self.client.get(editar), 'name="imagen-clear"')

        datos = self.datos("Residencial actualizada")
        self.assertEqual(self.client.post(editar, datos).status_code, 302)
        colonia.refresh_from_db()
        self.assertEqual(colonia.imagen.name, anterior)
        self.assertEqual(colonia.nombre, datos["nombre"])

        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(editar, {**datos, "imagen": imagen_subida("TIFF", (19, 17))}).status_code, 302)
        colonia.refresh_from_db()
        self.comprobar_jpeg(colonia, (19, 17))
        self.assertFalse(colonia.imagen.storage.exists(anterior))
        nombre_reemplazo = colonia.imagen.name
        url_reemplazo = colonia.imagen.url
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(editar, {**datos, "imagen-clear": "on"}).status_code, 302)
        colonia.refresh_from_db()
        self.assertFalse(colonia.imagen)
        self.assertFalse(colonia.imagen.storage.exists(nombre_reemplazo))
        self.assertNotContains(self.client.get(reverse("colonia_detalle", args=[colonia.pk])), url_reemplazo)

    def test_rechaza_archivos_ajenos_y_conserva_la_foto_si_el_formulario_falla(self):
        colonia = self.crear("Foto original", imagen=imagen_subida())
        editar = reverse("colonia_editar", args=[colonia.pk])
        datos = self.datos(colonia.nombre)
        nombre_original = colonia.imagen.name
        for contenido in (b"<html>Documento</html>", b"%PDF-1.7\nDocumento"):
            with self.subTest(contenido=contenido):
                falso_jpg = SimpleUploadedFile("archivo.jpg", contenido, "image/jpeg")
                respuesta = self.client.post(editar, {**datos, "imagen": falso_jpg})
                self.assertEqual(respuesta.status_code, 200)
                self.assertIn("imagen", respuesta.context["form"].errors)
        invalido = self.client.post(editar, {**datos, "nombre": "", "imagen": imagen_subida("BMP")})
        self.assertIn("nombre", invalido.context["form"].errors)
        colonia.refresh_from_db()
        self.assertEqual(colonia.imagen.name, nombre_original)
        self.assertEqual([p.relative_to(self.media).as_posix() for p in self.media.rglob("*") if p.is_file()], [nombre_original])
        self.comprobar_jpeg(colonia)

    def test_si_falla_el_guardado_se_restaura_la_foto_y_se_retira_la_nueva(self):
        self.client.force_login(self.superadmin)
        colonia = self.crear("Antes del cambio", ruta="super_crear", imagen=imagen_subida())
        anterior = colonia.imagen.name
        datos = {**self.datos("Después del cambio"), "imagen": imagen_subida("BMP", (20, 18))}
        with patch.object(ColoniaForm, "guardar_tarifas", side_effect=ValidationError("No se pudo guardar la tarifa.")):
            respuesta = self.client.post(reverse("super_editar", args=[colonia.pk]), datos)
        self.assertContains(respuesta, "No se pudo guardar la tarifa.")
        colonia.refresh_from_db()
        self.assertEqual(colonia.nombre, "Antes del cambio")
        self.assertEqual(colonia.imagen.name, anterior)
        self.assertEqual([p.relative_to(self.media).as_posix() for p in self.media.rglob("*") if p.is_file()], [anterior])

    def test_edicion_simultanea_de_direccion_no_repone_la_foto_anterior(self):
        colonia = self.crear("Dos cambios", imagen=imagen_subida())
        datos = self.datos(colonia.nombre)
        direccion = ColoniaForm(data={**datos, "direccion": "Sector 2"}, instance=colonia)
        self.assertTrue(direccion.is_valid(), direccion.errors)

        otra_edicion = self.client.post(
            reverse("colonia_editar", args=[colonia.pk]), {**datos, "imagen": imagen_subida("JPEG", (21, 20))},
        )
        self.assertEqual(otra_edicion.status_code, 302)
        foto_nueva = Colonia.objects.get(pk=colonia.pk).imagen.name
        with direccion.guardado_con_imagen():
            direccion.save()

        colonia.refresh_from_db()
        self.assertEqual(colonia.direccion, "Sector 2")
        self.assertEqual(colonia.imagen.name, foto_nueva)
        self.comprobar_jpeg(colonia, (21, 20))

    def test_reconoce_el_formato_real_aunque_la_extension_o_el_mime_sean_distintos(self):
        for extension in ("webp", "avif", "jp2", "ico"):
            with self.subTest(extension=extension):
                muestra = (MUESTRAS / f"comprobante.{extension}").read_bytes()
                archivo = SimpleUploadedFile("foto.jpg", muestra, "application/octet-stream")
                self.comprobar_jpeg(self.crear(f"Foto {extension}", imagen=archivo))

    def test_logo_transparente_conserva_su_contraste_en_la_ficha(self):
        with Image.new("RGBA", (48, 24), (0, 0, 0, 0)) as logo, BytesIO() as datos:
            logo.paste((0, 0, 0, 255), (0, 0, 24, 24))
            logo.save(datos, "PNG")
            archivo = SimpleUploadedFile("logo.png", datos.getvalue(), "image/png")
        colonia = self.crear("Residencial con logo", imagen=archivo)
        with colonia.imagen.open("rb") as foto, Image.open(foto) as imagen:
            self.assertLess(max(imagen.getpixel((8, 12))), 16)
            self.assertGreater(min(imagen.getpixel((40, 12))), 240)

    @skipUnless(find_spec("pillow_heif") or os.environ.get("DJANGO_MAGICK_BIN") or shutil.which("magick"), "Se necesita el lector de imágenes HEIC.")
    def test_acepta_foto_heic_de_iphone(self):
        archivo = SimpleUploadedFile("foto.heic", (MUESTRAS / "comprobante.heic").read_bytes(), "image/heic")
        self.comprobar_jpeg(self.crear("Foto de iPhone", imagen=archivo))

    @skipUnless(os.environ.get("DJANGO_MAGICK_BIN") or shutil.which("magick"), "Se necesita el lector de DNG y JPEG XL.")
    def test_acepta_fotos_dng_y_jpeg_xl_con_el_decodificador_configurado(self):
        for extension in ("dng", "jxl"):
            with self.subTest(extension=extension):
                contenido = (MUESTRAS / f"comprobante.{extension}").read_bytes()
                archivo = SimpleUploadedFile(f"foto.{extension}", contenido, "application/octet-stream")
                self.comprobar_jpeg(self.crear(f"Residencial {extension}", imagen=archivo))

    def test_superadministracion_y_admin_django_permiten_cargar_la_foto(self):
        self.client.force_login(self.superadmin)
        colonia = self.crear("Residencial del panel", ruta="super_crear", imagen=imagen_subida("GIF"))
        ficha = reverse("super_detalle", args=[colonia.pk])
        self.assertContains(self.client.get(ficha), f'src="{colonia.imagen.url}"')

        editar = reverse("super_editar", args=[colonia.pk])
        datos = self.datos(colonia.nombre)
        self.assertContains(self.client.get(editar), "core/imagen-colonia.js")
        self.assertEqual(self.client.post(editar, {**datos, "imagen": imagen_subida("JPEG", (18, 20))}).status_code, 302)
        colonia.refresh_from_db()
        self.comprobar_jpeg(colonia, (18, 20))

        admin = reverse("admin:colonias_colonia_change", args=[colonia.pk])
        pantalla_admin = self.client.get(admin)
        self.assertContains(pantalla_admin, 'name="imagen"')
        self.assertContains(pantalla_admin, "core/imagen-colonia.js")
        self.assertEqual(self.client.post(admin, {**datos, "imagen": imagen_subida("BMP", (16, 18)), "_save": "Guardar"}).status_code, 302)
        colonia.refresh_from_db()
        self.comprobar_jpeg(colonia, (16, 18))
