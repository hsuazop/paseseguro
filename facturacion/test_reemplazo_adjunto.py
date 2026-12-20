from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from residentes.models import ComprobanteInscripcion, RegistroPublico, Responsable

from .models import ComprobanteCuota, ComprobantePago, CuotaMensual, Pago


def foto(nombre, color):
    imagen = BytesIO()
    Image.new("RGB", (8, 8), color).save(imagen, format="PNG")
    return SimpleUploadedFile(nombre, imagen.getvalue(), content_type="image/png")


class ReemplazoAdjuntoTesoreriaTests(TestCase):
    def setUp(self):
        self.media = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(MEDIA_ROOT=self.media, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"))
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 11, 20)))
        self.colonia = Colonia.objects.create(nombre="Pruebas de comprobantes")
        self.tesorero = User.objects.create_user("tesorero-fotos", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=self.tesorero, colonia=self.colonia)
        self.residente = User.objects.create_user("vecino-fotos", rol=User.Rol.RESIDENTE)
        self.persona = Responsable.objects.create(nombre_completo="Persona de prueba", usuario=self.residente)
        self.casa = Casa.objects.create(colonia=self.colonia, codigo="A1", responsable_actual=self.persona)
        self.cuota = CuotaMensual.objects.create(
            colonia=self.colonia, casa=self.casa, responsable=self.persona,
            anio=2026, mes=11, monto_original=500, saldo=500,
        )
        original = foto("original.png", "red")
        self.contenido_anterior = original.file.getvalue()
        self.item = ComprobantePago.objects.create(
            colonia=self.colonia, casa=self.casa, responsable=self.persona, enviado_por=self.residente,
            archivo=original, monto=500, metodo_pago=Pago.Metodo.TRANSFERENCIA,
        )
        ComprobanteCuota.objects.create(comprobante=self.item, cuota=self.cuota)
        self.anterior = self.item.archivo.name
        self.url = reverse("comprobante_revisar", args=[self.item.pk])
        self.client.force_login(self.tesorero)

    def revisar(self, **datos):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, {"estado": ComprobantePago.Estado.APROBADO, **datos})

    def archivos(self):
        return {p.relative_to(self.media).as_posix() for p in self.media.rglob("*") if p.is_file()}

    def verificar_pendiente(self):
        self.item.refresh_from_db()
        self.cuota.refresh_from_db()
        self.assertEqual(self.item.estado, ComprobantePago.Estado.PENDIENTE)
        self.assertIsNone(self.item.pago_id)
        self.assertEqual(self.cuota.saldo, 500)
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(self.item.archivo.name, self.anterior)
        self.assertEqual(self.archivos(), {self.anterior})
        self.assertEqual((self.media / self.anterior).read_bytes(), self.contenido_anterior)

    def test_aprobar_con_reemplazo_actualiza_tambien_la_inscripcion_y_retira_la_foto_anterior(self):
        registro = RegistroPublico.objects.create(
            colonia=self.colonia, responsable=self.persona, descripcion_casa="A1", confirmado=True,
        )
        alta = ComprobanteInscripcion.objects.create(
            registro=registro, archivo=self.anterior, anio=2026, mes=11,
            monto=500, metodo_pago=Pago.Metodo.TRANSFERENCIA,
        )
        for url in (self.url, reverse("comprobantes_gestion")):
            respuesta = self.client.get(url)
            self.assertContains(respuesta, 'name="archivo_reemplazo"')
            self.assertContains(respuesta, 'enctype="multipart/form-data"')
            if url == self.url:
                revision = respuesta.context["form"]
            else:
                revision = respuesta.context["comprobantes"][0].revision_form
                self.assertEqual(revision.fields["archivo_reemplazo"].widget.attrs["form"], f"revision-{self.item.pk}")
                self.assertContains(respuesta, f'action="{self.url}"')
            self.assertContains(respuesta, revision["archivo_reemplazo"].as_widget(), html=True)
            aceptados = set(revision.fields["archivo_reemplazo"].widget.attrs["accept"].split(","))
            self.assertTrue({".jfif", ".heic", ".heif"} <= aceptados)
        nueva = foto("corregida.jfif", "green")
        contenido = nueva.read()
        nueva.seek(0)
        self.assertEqual(self.revisar(archivo_reemplazo=nueva).status_code, 302)
        self.item.refresh_from_db()
        self.cuota.refresh_from_db()
        alta.refresh_from_db()
        self.assertEqual(self.item.estado, ComprobantePago.Estado.APROBADO)
        self.assertEqual(self.cuota.saldo, 0)
        self.assertEqual(self.item.revisado_por, self.tesorero)
        self.assertEqual(self.item.enviado_por, self.residente)
        self.assertEqual(self.item.pago.monto_total, 500)
        self.assertNotEqual(self.item.archivo.name, self.anterior)
        self.assertEqual(Path(self.item.archivo.name).suffix, ".png")
        self.assertEqual(alta.archivo.name, self.item.archivo.name)
        self.assertEqual(self.archivos(), {self.item.archivo.name})
        self.assertEqual((self.media / self.item.archivo.name).read_bytes(), contenido)
        self.assertContains(self.client.get(self.url), self.item.archivo.url)

        self.revisar(archivo_reemplazo=foto("reintento.png", "blue"))
        self.item.refresh_from_db()
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(self.item.archivo.name, alta.archivo.name)
        self.assertEqual(self.archivos(), {alta.archivo.name})

    def test_reemplazo_al_rechazar_conserva_archivo_compartido_con_otra_solicitud(self):
        otra = ComprobantePago.objects.create(
            colonia=self.colonia, casa=self.casa, responsable=self.persona, enviado_por=self.residente,
            archivo=self.anterior, monto=500, metodo_pago=Pago.Metodo.TRANSFERENCIA,
        )
        respuesta = self.revisar(estado=ComprobantePago.Estado.RECHAZADO, archivo_reemplazo=foto("recibo.png", "blue"))
        self.assertEqual(respuesta.status_code, 302)
        self.item.refresh_from_db()
        otra.refresh_from_db()
        self.assertEqual(self.item.estado, ComprobantePago.Estado.RECHAZADO)
        self.assertNotEqual(self.item.archivo.name, self.anterior)
        self.assertEqual(otra.archivo.name, self.anterior)
        self.assertEqual(self.archivos(), {self.anterior, self.item.archivo.name})
        self.assertEqual((self.media / self.anterior).read_bytes(), self.contenido_anterior)
        self.assertFalse(Pago.objects.exists())

    def test_aprobar_sin_reemplazo_conserva_el_adjunto(self):
        self.assertEqual(self.revisar().status_code, 302)
        self.item.refresh_from_db()
        self.assertEqual(self.item.estado, ComprobantePago.Estado.APROBADO)
        self.assertEqual(self.item.archivo.name, self.anterior)
        self.assertEqual(self.archivos(), {self.anterior})

    def test_foto_invalida_no_aplica_el_pago(self):
        archivo = SimpleUploadedFile("invalido.png", b"esto no es una imagen", content_type="image/png")
        respuesta = self.revisar(archivo_reemplazo=archivo)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("archivo_reemplazo", respuesta.context["form"].errors)
        self.verificar_pendiente()

    def test_fallo_tardio_de_revision_no_deja_la_foto_nueva_ni_aplica_el_pago(self):
        with patch("facturacion.services.comprobantes.registrar_auditoria", side_effect=ValidationError("Revisión incompleta")):
            respuesta = self.revisar(archivo_reemplazo=foto("recibo.png", "green"))
        self.assertContains(respuesta, "Revisión incompleta")
        self.verificar_pendiente()

    def test_error_de_almacenamiento_no_aplica_el_pago_y_permite_reintentar(self):
        with self.assertLogs("facturacion.views", level="ERROR"), patch.object(
            self.item.archivo.storage, "save", side_effect=OSError("Disco no disponible"),
        ):
            respuesta = self.revisar(archivo_reemplazo=foto("recibo.png", "green"))
        self.assertContains(respuesta, "No se pudo guardar la revisión")
        self.assertTrue(respuesta.context["form"].non_field_errors())
        self.verificar_pendiente()
        self.assertEqual(self.revisar(archivo_reemplazo=foto("recibo.png", "green")).status_code, 302)

    def test_solo_gestion_financiera_de_la_residencial_puede_reemplazar(self):
        otra = Colonia.objects.create(nombre="Otra residencial")
        ajeno = User.objects.create_user("tesorero-ajeno", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=ajeno, colonia=otra)
        guardia = User.objects.create_user("guardia", rol=User.Rol.GUARDIA)
        UsuarioColonia.objects.create(usuario=guardia, colonia=self.colonia)
        for usuario, estado in ((ajeno, 404), (guardia, 403), (self.residente, 403)):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                self.assertEqual(self.revisar(archivo_reemplazo=foto("recibo.png", "green")).status_code, estado)
                self.verificar_pendiente()
