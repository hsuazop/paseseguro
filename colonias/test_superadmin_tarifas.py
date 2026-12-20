from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from colonias.models import Casa, ClasificacionVivienda, Colonia, TarifasVivienda, TipoVivienda
from core.models import AuditLog
from facturacion.models import Pago
from facturacion.services.cuotas import asegurar_cuota
from facturacion.services.pagos import registrar_pago
from residentes.models import Responsable


class CuotaPorTipoSuperadminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("super-tarifas")
        cls.colonia = Colonia.objects.create(nombre="Los Pinos", direccion="Calle Principal")
        cls.otra = Colonia.objects.create(nombre="Los Laureles")
        cls.desde = date(2026, 11, 1)
        cls.tarifas = TarifasVivienda.objects.create(
            colonia=cls.colonia, desde=cls.desde, casa=500, apartamento=400, cuarto=300,
        )
        TarifasVivienda.objects.create(colonia=cls.otra, desde=cls.desde, casa=650)
        cls.vivienda = Casa.objects.create(
            colonia=cls.colonia, codigo="Casa 1", numero="1",
            responsable_actual=Responsable.objects.create(nombre_completo="Residente de prueba"),
        )
        ClasificacionVivienda.objects.create(casa=cls.vivienda, desde=cls.desde, tipo=TipoVivienda.CASA)

    def setUp(self):
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 12, 3)))
        self.client.force_login(self.admin)
        self.editar = reverse("super_cuota_vivienda", args=[self.colonia.pk, "casa"])
        self.detalle = reverse("super_detalle", args=[self.colonia.pk])

    def test_cambia_una_cuota_desde_la_ficha_y_conserva_el_resto(self):
        anterior = asegurar_cuota(casa=self.vivienda, anio=2026, mes=11)
        actual = asegurar_cuota(casa=self.vivienda, anio=2026, mes=12)
        parcial = asegurar_cuota(casa=self.vivienda, anio=2027, mes=1)
        registrar_pago(
            casa=self.vivienda, responsable=self.vivienda.responsable_actual, usuario=self.admin,
            fecha_pago=date(2026, 12, 2), monto_total=100, metodo_pago=Pago.Metodo.EFECTIVO,
            aplicaciones=[{"cuota_id": parcial.pk, "monto": 100}],
        )

        self.assertContains(self.client.get(self.detalle), f'href="{self.editar}"')
        formulario = self.client.get(self.editar)
        self.assertEqual(Decimal(str(formulario.context["form"]["monto"].value())), Decimal("500"))
        # Otro administrador cambia la tarifa de apartamento mientras el formulario de casa sigue abierto.
        TarifasVivienda.objects.create(
            colonia=self.colonia, desde=date(2026, 12, 1), casa=500, apartamento=425, cuarto=300,
        )
        respuesta = self.client.post(self.editar, {"monto": "535.25"})
        self.assertEqual(respuesta.status_code, 302)
        self.assertContains(self.client.get(self.detalle), "L 535.25")

        self.colonia.refresh_from_db()
        self.assertEqual((self.colonia.nombre, self.colonia.direccion, self.colonia.activa),
                         ("Los Pinos", "Calle Principal", True))
        vigentes = self.colonia.tarifas_vivienda.get(desde=date(2026, 12, 1))
        self.assertEqual((vigentes.casa, vigentes.apartamento, vigentes.cuarto, vigentes.negocio, vigentes.otros),
                         (Decimal("535.25"), 425, 300, None, None))
        self.tarifas.refresh_from_db()
        self.assertEqual(self.tarifas.casa, 500)
        self.assertEqual(self.otra.tarifas_vivienda.get().casa, 650)
        for cuota in (anterior, actual, parcial):
            cuota.refresh_from_db()
        self.assertEqual((anterior.monto_original, anterior.saldo), (500, 500))
        self.assertEqual((actual.monto_original, actual.saldo), (Decimal("535.25"), Decimal("535.25")))
        self.assertEqual((parcial.monto_original, parcial.monto_pagado, parcial.saldo), (500, 100, 400))
        self.assertTrue(AuditLog.objects.filter(usuario=self.admin, accion="TARIFAS_VIVIENDA",
                                               object_id=str(self.colonia.pk)).exists())

    def test_importe_invalido_y_tipo_deshabilitado(self):
        for monto in ("", "0", "-30", "12.345"):
            with self.subTest(monto=monto):
                respuesta = self.client.post(self.editar, {"monto": monto})
                self.assertEqual(respuesta.status_code, 200)
                self.assertIn("monto", respuesta.context["form"].errors)
        for tipo in ("negocio", "inexistente"):
            with self.subTest(tipo=tipo):
                ruta = reverse("super_cuota_vivienda", args=[self.colonia.pk, tipo])
                self.assertNotContains(self.client.get(self.detalle), f'href="{ruta}"')
                self.assertEqual(self.client.get(ruta).status_code, 404)
                self.assertEqual(self.client.post(ruta, {"monto": "600"}).status_code, 404)
        self.assertEqual(self.colonia.tarifas_vivienda.get().casa, 500)

    def test_solo_superadministracion_puede_editar(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.editar), reverse("super_login"))
        local = User.objects.create_user("admin-colonia", rol=User.Rol.ADMINISTRADOR, is_staff=True)
        self.client.force_login(local)
        self.assertEqual(self.client.get(self.editar).status_code, 403)
        self.assertEqual(self.client.post(self.editar, {"monto": "600"}).status_code, 403)
        self.assertEqual(self.colonia.tarifas_vivienda.get().casa, 500)

    def test_configuracion_recupera_la_tarifa_faltante_de_un_tipo_ocupado(self):
        # Una clasificación previa puede quedar sin importe al importar datos antiguos.
        self.tarifas.casa = None
        self.tarifas.save(update_fields=["casa"])
        respuesta = self.client.post(reverse("super_editar", args=[self.colonia.pk]), {
            "nombre": self.colonia.nombre, "activa": "on", "cuota_casa": "560",
            "cuota_apartamento": "400", "cuota_cuarto": "300",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(self.colonia.tarifas_vivienda.get(desde=date(2026, 12, 1)).casa, 560)
