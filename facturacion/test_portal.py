from datetime import date, datetime, timezone as datetime_timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from facturacion.models import ComprobantePago, CuotaMensual, TarifaColonia, TarifaEspecialCasa
from residentes.models import Responsable


class ComprobantePortalTests(TestCase):
    def setUp(self):
        self.enterContext(patch("django.utils.timezone.now", return_value=datetime(2026, 11, 14, 18, tzinfo=datetime_timezone.utc)))
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        media_settings = override_settings(MEDIA_ROOT=self.media.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.colonia = Colonia.objects.create(nombre="Colonia Comprobantes")
        self.usuario = User.objects.create_user(
            username="0303000000001",
            identidad="0303000000001",
            password="Clave2026!",
            rol=User.Rol.RESIDENTE,
        )
        self.responsable = Responsable.objects.create(
            nombre_completo="Residente Comprobante",
            identidad="0303000000001",
            usuario=self.usuario,
        )
        self.casa = Casa.objects.create(
            colonia=self.colonia,
            codigo="P1",
            numero="1",
            responsable_actual=self.responsable,
        )
        self.cuota = CuotaMensual.objects.create(
            casa=self.casa,
            responsable=self.responsable,
            colonia=self.colonia,
            anio=2026,
            mes=10,
            monto_original=Decimal("500.00"),
            monto_pagado=Decimal("0.00"),
            saldo=Decimal("500.00"),
        )

    def test_envio_comprobante_no_modifica_saldo_financiero(self):
        self.client.force_login(self.usuario)
        self.responsable.banco = "BAC"
        self.responsable.numero_cuenta = "009100"
        self.responsable.save()
        form = self.client.get(reverse("comprobante_enviar", args=(self.casa.pk,))).context["form"]
        self.assertEqual((form["banco"].value(), form["numero_cuenta"].value()), ("BAC", "009100"))
        archivo = SimpleUploadedFile("comprobante.pdf", b"%PDF-1.4 prueba", content_type="application/pdf")
        response = self.client.post(
            reverse("comprobante_enviar", kwargs={"casa_id": self.casa.pk}),
            {
                "anio": 2026,
                "mes": 10,
                "monto": "500.00",
                "metodo_pago": "TRANSFERENCIA",
                "referencia": "ABC123",
                "banco": "FICOHSA",
                "numero_cuenta": "000001",
                "archivo": archivo,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ComprobantePago.objects.count(), 1)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual((comprobante.banco, comprobante.numero_cuenta), ("FICOHSA", "000001"))
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.saldo, Decimal("500.00"))
        self.assertEqual(self.cuota.monto_pagado, Decimal("0.00"))

    def enviar(self, **cambios):
        self.client.force_login(self.usuario)
        datos = {
            "anio": 2026, "mes": 10, "monto": "500.00",
            "metodo_pago": "TRANSFERENCIA", "referencia": "ABC123",
            "archivo": SimpleUploadedFile("comprobante.pdf", b"%PDF-1.4 prueba", content_type="application/pdf"),
        }
        datos.update(cambios)
        return self.client.post(reverse("comprobante_enviar", args=(self.casa.pk,)), datos)

    def test_periodo_actual_de_honduras_por_defecto_sin_campo_fecha(self):
        # En UTC ya es enero; en Honduras todavía es diciembre.
        with timezone.override("America/Tegucigalpa"), patch(
            "django.utils.timezone.now", return_value=datetime(2027, 1, 1, 3, tzinfo=datetime_timezone.utc),
        ):
            self.client.force_login(self.usuario)
            response = self.client.get(reverse("comprobante_enviar", args=(self.casa.pk,)))
        form = response.context["form"]
        self.assertEqual(form["anio"].value(), 2026)
        self.assertEqual(form["mes"].value(), 12)
        self.assertNotContains(response, 'name="fecha_pago"')
        self.assertNotContains(response, 'name="cuota_id"')
        self.assertNotContains(response, "Fecha de registro")
        self.assertNotContains(response, 'name="referencia"')
        self.assertEqual(form["metodo_pago"].value(), "TRANSFERENCIA")

    def test_sin_cuotas_usa_el_valor_predeterminado(self):
        self.cuota.delete()
        self.assertEqual(self.enviar(mes=11).status_code, 302)
        self.assertEqual(ComprobantePago.objects.get().cuotas.get().monto_original, 700)

    def test_importes_del_selector_respetan_saldo_y_vigencias(self):
        self.cuota.saldo = 125
        self.cuota.estado = CuotaMensual.Estado.PARCIAL
        self.cuota.save()
        TarifaColonia.objects.create(colonia=self.colonia, monto=900, fecha_inicio=date(2026, 12, 15))
        TarifaEspecialCasa.objects.create(casa=self.casa, tipo='PORCENTAJE', porcentaje=50,
            fecha_inicio=date(2027, 1, 1), fecha_fin=date(2027, 2, 15), usuario_que_autoriza=self.usuario)
        self.client.force_login(self.usuario)
        response = self.client.get(reverse('comprobante_enviar', args=[self.casa.pk]))
        importes = response.context['form'].importes
        self.assertEqual(importes['registrados'][2026 * 12 + 9], 12500)
        self.assertEqual(importes['estimados'], [[2020 * 12, 70000], [2027 * 12, 45000], [2027 * 12 + 2, 90000]])

    def test_fallo_guardando_archivo_muestra_error_y_permite_reintentar(self):
        with patch("django.core.files.storage.FileSystemStorage._save", side_effect=OSError("disco no disponible")):
            response = self.enviar()
        self.assertContains(response, "No pudimos guardar tu comprobante")
        self.assertContains(response, 'data-form-errors')
        self.assertFalse(ComprobantePago.objects.exists())
        self.assertEqual(self.enviar().status_code, 302)

    def test_envio_sin_referencia_aparece_en_historial_del_cliente(self):
        response = self.enviar(referencia="", comentario="Comprobante de prueba")
        self.assertEqual(response.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual(comprobante.referencia, "")
        response = self.client.get(response.url)
        self.assertContains(response, "Comprobante de Octubre 2026 enviado para revisión.")
        self.assertContains(response, "Pendiente de revisión")

    def test_fecha_automatica_y_periodo_seleccionado_se_guardan_separados(self):
        with patch("django.utils.timezone.localdate", return_value=date(2026, 11, 11)):
            response = self.enviar(fecha_pago="2000-01-01", cuota_id="999999")
        self.assertEqual(response.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual(comprobante.fecha_pago, date(2026, 11, 11))
        self.assertEqual(list(comprobante.cuotas.all()), [self.cuota])
        self.assertEqual(comprobante.cuotas.get().mes, 10)
        self.assertEqual(comprobante.estado, ComprobantePago.Estado.PENDIENTE)
        self.assertIsNone(comprobante.pago_id)

    def test_periodo_es_obligatorio_y_conserva_la_seleccion_si_hay_error(self):
        response = self.enviar(anio="")
        self.assertEqual(response.status_code, 200)
        self.assertIn("anio", response.context["form"].errors)
        self.assertEqual(response.context["form"]["mes"].value(), "10")
        self.assertFalse(ComprobantePago.objects.exists())

    def test_meses_invalidos_y_monto_insuficiente(self):
        for periodos, campo in [('2026-09,2026-09', 'periodos'), ('2026-13', 'periodos'),
                                ('', 'periodos'), ('2026-09,2026-10', 'periodos'),
                                ('2026-10,2026-12', 'periodos'), ('2026-11', 'periodos'),
                                ('2026-10,2026-11', 'monto')]:
            response = self.enviar(periodos=periodos)
            self.assertIn(campo, response.context["form"].errors)
            self.assertFalse(ComprobantePago.objects.exists())

    def test_tesoreria_aprueba_meses_de_dos_anios(self):
        self.cuota.mes = 12
        self.cuota.save()
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2027, 1, 15)))
        self.assertEqual(self.enviar(periodos="2027-01,2026-12", monto="900.00").status_code, 302)
        item = ComprobantePago.objects.get()
        self.assertEqual(item.periodos_solicitados, [{'anio': 2026, 'mes': 12}, {'anio': 2027, 'mes': 1}])
        self.assertEqual(list(item.cuotas.values_list('saldo', flat=True)), [500, 700])
        tesorero = User.objects.create_user("tesorero_meses", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=tesorero, colonia=self.colonia)
        self.client.force_login(tesorero)
        url = reverse('comprobante_revisar', args=[item.pk])
        self.assertContains(self.client.get(url), '12/2026, 1/2027')
        self.assertNotContains(self.client.get(url), 'name="mes"')
        self.assertEqual(self.client.post(url, {'estado': 'APROBADO'}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.pago.monto_total, 900)
        self.assertEqual(list(item.cuotas.values_list('saldo', flat=True)), [0, 300])

    def test_no_acepta_mes_invalido(self):
        response = self.enviar(mes=13)
        self.assertIn("mes", response.context["form"].errors)
        self.assertFalse(ComprobantePago.objects.exists())

    def test_no_acepta_cuota_pagada_o_anulada(self):
        for estado in (CuotaMensual.Estado.PAGADA, CuotaMensual.Estado.ANULADA):
            self.cuota.estado = estado
            self.cuota.saldo = 0 if estado == CuotaMensual.Estado.PAGADA else 500
            self.cuota.save()
            response = self.enviar()
            self.assertIn("mes", response.context["form"].errors)
            self.assertFalse(ComprobantePago.objects.exists())

    def test_periodo_de_otra_persona_no_se_puede_seleccionar(self):
        otro = Responsable.objects.create(nombre_completo="Otra persona", identidad="9999999999999")
        otra_casa = Casa.objects.create(colonia=self.colonia, codigo="P2", responsable_actual=otro)
        cuota_ajena = CuotaMensual.objects.create(
            casa=otra_casa, responsable=otro, colonia=self.colonia, anio=2026, mes=9,
            monto_original=500, saldo=500,
        )
        response = self.enviar(mes=10, cuota_id=str(cuota_ajena.pk))
        self.assertEqual(response.status_code, 302)
        cuota = ComprobantePago.objects.get().cuotas.get()
        self.assertEqual(cuota.responsable, self.responsable)
        self.assertNotEqual(cuota.pk, cuota_ajena.pk)

    def test_calendario_no_permite_saltar_un_mes_pagado(self):
        self.cuota.estado = CuotaMensual.Estado.PARCIAL
        self.cuota.saldo = 100
        self.cuota.save()
        CuotaMensual.objects.create(casa=self.casa, colonia=self.colonia, responsable=self.responsable,
                                    anio=2026, mes=11, estado='PAGADA', monto_original=700, monto_pagado=700, saldo=0)
        respuesta = self.enviar(periodos="2026-10,2026-11,2026-12", monto="800")
        self.assertIn("periodos", respuesta.context["form"].errors)
        calendario = respuesta.context["form"].calendario
        self.assertEqual(calendario["actual"], 2026 * 12 + 10)
        self.assertEqual(calendario["primero"], 2026 * 12 + 9)
        self.assertEqual(calendario["pagados"], [2026 * 12 + 10])
        self.assertContains(respuesta, "Tu mes pendiente de pago más antiguo es <strong>octubre de 2026</strong>.")
        self.assertContains(respuesta, "empezando por <strong>octubre de 2026</strong>")
        self.assertEqual(self.enviar(periodos="2026-10", monto="100").status_code, 302)

        self.cuota.saldo = 0
        self.cuota.estado = CuotaMensual.Estado.PAGADA
        self.cuota.save()
        respuesta = self.client.get(reverse("comprobante_enviar", args=[self.casa.pk]))
        self.assertContains(respuesta, "Estás al día. Tu próximo mes de pago es <strong>diciembre de 2026</strong>.")

    def test_no_acepta_monto_mayor_al_saldo_del_periodo(self):
        response = self.enviar(monto="500.01")
        self.assertIn("monto", response.context["form"].errors)
        self.assertFalse(ComprobantePago.objects.exists())

    def test_permite_abono_al_periodo(self):
        response = self.enviar(monto="100.00")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ComprobantePago.objects.get().monto, Decimal("100"))
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.saldo, Decimal("500"))

    def test_archivo_se_guarda_por_anio_mes_y_se_puede_leer(self):
        response = self.enviar()
        self.assertEqual(response.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertRegex(comprobante.archivo.name, r"^comprobantes/\d{4}/\d{2}/comprobante.*\.pdf$")
        self.assertTrue(comprobante.archivo.url.startswith("/media/comprobantes/"))
        with comprobante.archivo.open("rb") as archivo:
            self.assertEqual(archivo.read(), b"%PDF-1.4 prueba")

    def test_rechaza_extension_no_permitida(self):
        response = self.enviar(archivo=SimpleUploadedFile("prueba.exe", b"no permitido"))
        self.assertIn("archivo", response.context["form"].errors)
        self.assertFalse(ComprobantePago.objects.exists())

    def test_jpeg_con_extension_jfif_o_heic_se_guarda_como_jpg_sin_recomprimir(self):
        jpeg = BytesIO()
        Image.new("RGB", (32, 16), "navy").save(jpeg, format="JPEG")
        for extension in ("JFIF", "HEIC", "HEIF"):
            with self.subTest(extension=extension):
                archivo = SimpleUploadedFile(f"Recibo.{extension}", jpeg.getvalue(), content_type="image/jpeg")
                self.assertEqual(self.enviar(archivo=archivo).status_code, 302)
                comprobante = ComprobantePago.objects.get()
                self.assertTrue(comprobante.es_imagen)
                self.assertTrue(comprobante.archivo.name.endswith(".jpg"))
                with comprobante.archivo.open("rb") as guardado:
                    self.assertEqual(guardado.read(), jpeg.getvalue())
                comprobante.delete()

    def test_comprobante_heic_conserva_original_y_muestra_jpeg_a_tesoreria(self):
        self.client.force_login(self.usuario)
        pagina_envio = self.client.get(reverse("comprobante_enviar", args=[self.casa.pk]))
        formatos = pagina_envio.context["form"]["archivo"].field.widget.attrs["accept"].split(",")
        self.assertTrue({"image/*", ".jfif", ".heic", ".heif", ".dng", ".avif", "application/pdf"} <= set(formatos))
        foto = Path(__file__).with_name("testdata") / "comprobante.heic"
        original = foto.read_bytes()
        archivo = SimpleUploadedFile("IMG_0123.HEIC", original, content_type="application/octet-stream")
        self.assertEqual(self.enviar(archivo=archivo).status_code, 302)
        comprobante = ComprobantePago.objects.get()
        with comprobante.archivo.open("rb") as guardado:
            self.assertEqual(guardado.read(), original)

        tesorero = User.objects.create_user("tesorero_foto", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=tesorero, colonia=self.colonia)
        self.client.force_login(tesorero)
        url = reverse("comprobante_vista_previa", args=[comprobante.pk])
        for pagina in (reverse("comprobante_revisar", args=[comprobante.pk]), reverse("comprobantes_gestion")):
            respuesta = self.client.get(pagina)
            self.assertContains(respuesta, url)
            self.assertContains(respuesta, comprobante.archivo.url)
        previa = self.client.get(url)
        self.assertEqual(previa.status_code, 200)
        self.assertEqual(previa["Content-Type"], "image/jpeg")
        contenido = b"".join(previa.streaming_content) if previa.streaming else previa.content
        with Image.open(BytesIO(contenido)) as imagen:
            self.assertEqual(imagen.format, "JPEG")
            self.assertEqual(imagen.size, (32, 16))
            imagen.load()

        otra_colonia = Colonia.objects.create(nombre="Otra residencial")
        tesorero_ajeno = User.objects.create_user("tesorero_ajeno", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=tesorero_ajeno, colonia=otra_colonia)
        self.client.force_login(tesorero_ajeno)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_comprobante_con_extension_de_iphone_y_contenido_invalido_muestra_error(self):
        heic = (Path(__file__).with_name("testdata") / "comprobante.heic").read_bytes()
        for extension, contenido in (("jfif", b"archivo incompleto"), ("heic", heic[:64]), ("heif", b"archivo incompleto")):
            with self.subTest(extension=extension):
                archivo = SimpleUploadedFile(f"Recibo.{extension}", contenido)
                response = self.enviar(archivo=archivo)
                self.assertIn("archivo", response.context["form"].errors)
                self.assertFalse(ComprobantePago.objects.exists())

    def test_rechaza_archivo_mayor_a_ocho_mb(self):
        response = self.enviar(archivo=SimpleUploadedFile("prueba.pdf", b"x" * (8 * 1024 * 1024 + 1)))
        self.assertIn("archivo", response.context["form"].errors)
        self.assertFalse(ComprobantePago.objects.exists())

    def test_acepta_foto_mayor_a_ocho_mb_con_nombre_de_otro_formato(self):
        salida = BytesIO()
        Image.new("RGB", (2048, 1536), "white").save(salida, format="BMP")
        archivo = SimpleUploadedFile("captura.jfif", salida.getvalue(), content_type="image/jpeg")
        self.assertEqual(self.enviar(archivo=archivo).status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertTrue(comprobante.archivo.name.endswith(".bmp"))
        self.assertEqual(comprobante.archivo.size, len(salida.getvalue()))

