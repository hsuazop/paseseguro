from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from facturacion.models import ComprobantePago, CuotaMensual
from facturacion.services.cuotas import asegurar_cuota, obtener_monto_cuota


class TarifasViviendaTests(TestCase):
    def setUp(self):
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 11, 29)))
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory()),
                                           EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"))
        self.colonia = Colonia.objects.create(nombre="Residencial de prueba")
        self.admin = User.objects.create_user("admin-tipo", rol="ADMINISTRADOR")
        self.tesorero = User.objects.create_user("tesorero-tipo", rol="TESORERO")
        for user in (self.admin, self.tesorero):
            UsuarioColonia.objects.create(usuario=user, colonia=self.colonia)
        self.client.force_login(self.tesorero)
        response = self.client.post(reverse("registrar_residente"), {
            "nombre_completo": "Residente de prueba", "codigo_casa": "A-2", "tipo_vivienda": "APARTAMENTO",
        })
        self.assertEqual(response.status_code, 302)
        self.vivienda = Casa.objects.get(colonia=self.colonia)
        self.usuario = self.vivienda.responsable_actual.usuario
        self.usuario.debe_cambiar_password = False
        self.usuario.save()

    def tarifas(self, casa, apartamento):
        return self.client.post(reverse("colonia_editar", args=[self.colonia.pk]), {
            "nombre": self.colonia.nombre, "activa": "on", "cuota_casa": casa, "cuota_apartamento": apartamento,
        })

    def clasificar(self, tipo, casa=None):
        return self.client.post(reverse("tesoreria_tipo_vivienda", args=[(casa or self.vivienda).pk]), {"tipo_vivienda": tipo})

    def test_configuracion_permisos_y_vigencias(self):
        otra = Colonia.objects.create(nombre="Otra")
        ajena = Casa.objects.create(colonia=otra, codigo="B-2")
        self.assertEqual(self.clasificar("CASA", ajena).status_code, 404)
        self.assertEqual(self.tarifas(750, 430).status_code, 403)
        self.client.force_login(self.usuario)
        self.assertEqual(self.clasificar("CASA").status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.tarifas(750, 430).status_code, 302)
        self.client.force_login(self.tesorero)
        self.assertContains(self.client.get(reverse("registrar_residente")), "Apartamento · L 430.00")
        cuota = asegurar_cuota(casa=self.vivienda, anio=2026, mes=12)
        self.assertEqual(cuota.monto_original, Decimal("430"))
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 3)):
            self.assertEqual(self.clasificar("CASA").status_code, 302)
        cuota.refresh_from_db()
        self.assertEqual((cuota.saldo, cuota.monto_original), (750, 750))
        self.assertEqual(obtener_monto_cuota(self.vivienda, 2026, 11), 430)
        self.assertEqual(obtener_monto_cuota(self.vivienda, 2026, 10), 700)
        self.assertEqual(obtener_monto_cuota(ajena, 2026, 12), 700)

    def test_comprobante_y_efectivo_con_tarifa_y_cuotas_protegidas(self):
        self.client.force_login(self.usuario)
        for name in ("portal_residente", "mi_cuenta_casa", "comprobante_enviar"):
            self.assertContains(self.client.get(reverse(name, args=[self.vivienda.pk])), "L 400.00")
        respuesta = self.client.post(reverse("comprobante_enviar", args=[self.vivienda.pk]), {
            "anio": 2026, "mes": 11, "periodos": "2026-11,2026-12", "monto": "800",
            "metodo_pago": "TRANSFERENCIA", "archivo": SimpleUploadedFile("pago.pdf", b"%PDF-1.4 prueba"),
        })
        self.assertEqual(respuesta.status_code, 302)
        comprobante = ComprobantePago.objects.get()
        self.assertEqual(list(comprobante.cuotas.values_list("monto_original", flat=True)), [400, 400])
        futura = asegurar_cuota(casa=self.vivienda, anio=2027, mes=1)
        self.client.force_login(self.admin)
        self.assertEqual(self.tarifas(810, 510).status_code, 302)
        futura.refresh_from_db()
        self.assertEqual(futura.saldo, 510)
        self.client.force_login(self.tesorero)
        self.assertEqual(self.client.post(reverse("comprobante_revisar", args=[comprobante.pk]), {"estado": "APROBADO"}).status_code, 302)
        comprobante.refresh_from_db()
        self.assertEqual(comprobante.pago.monto_total, 800)
        self.assertEqual(list(comprobante.cuotas.values_list("monto_original", "saldo")), [(400, 0), (400, 0)])
        self.assertEqual(self.clasificar("CASA").status_code, 302)
        self.assertEqual(self.client.post(reverse("pago_efectivo"), {
            "casa": self.vivienda.pk, "anio": 2027, "mes": 1, "periodos": "2027-01", "fecha_pago": "2026-11-29",
            "monto_total": 810,
        }).status_code, 302)
        futura.refresh_from_db()
        self.assertEqual((futura.monto_pagado, futura.saldo), (810, 0))
        self.assertEqual(CuotaMensual.objects.filter(estado="PAGADA").count(), 3)
