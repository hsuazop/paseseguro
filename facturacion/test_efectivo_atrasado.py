from datetime import date
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, ClasificacionVivienda, Colonia, TarifasVivienda
from residentes.models import Responsable

from .models import ComprobantePago, CuotaMensual, Pago
from .services import registrar_pago


class EfectivoAtrasadoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.colonia = Colonia.objects.create(nombre="Prueba de vigilancia", cuota_predeterminada=500)
        cls.persona = Responsable.objects.create(nombre_completo="Residente de prueba")
        cls.casa = Casa.objects.create(colonia=cls.colonia, codigo="A-1", responsable_actual=cls.persona)
        cls.tesorero = User.objects.create_user("tesorero-calendario", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=cls.tesorero, colonia=cls.colonia)

    def setUp(self):
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 12, 6)))
        self.client.force_login(self.tesorero)
        self.url = reverse("pago_efectivo")

    def cobrar(self, periodos, monto=500):
        return self.client.post(self.url, {
            "casa": self.casa.pk, "periodos": periodos,
            "fecha_pago": "2026-12-06", "monto_total": monto,
        })

    def cuota(self, mes, estado=CuotaMensual.Estado.PENDIENTE, pagado=0):
        return CuotaMensual.objects.create(
            casa=self.casa, responsable=self.persona, colonia=self.colonia, anio=2026, mes=mes,
            monto_original=500, monto_pagado=pagado, saldo=500 - pagado, estado=estado,
        )

    def test_cobro_atrasado_de_noviembre_y_meses_consecutivos_hasta_enero(self):
        pantalla = self.client.get(self.url, {"casa": self.casa.pk})
        self.assertContains(pantalla, 'id="dialogo-meses"')
        calendario = pantalla.context["selector"].calendario
        self.assertEqual(calendario["inicio_retroactivo"], 2026 * 12)
        self.assertEqual(calendario["fin_anio_siguiente"], 2027 * 12 + 11)
        self.assertFalse(CuotaMensual.objects.exclude(anio=2026, mes=12).exists())
        self.assertEqual(self.cobrar("2026-11,2027-01", 1000).status_code, 200)
        self.assertFalse(CuotaMensual.objects.exclude(anio=2026, mes=12).exists())
        respuesta = self.cobrar("2026-11,2026-12,2027-01", 1200)
        self.assertEqual(respuesta.status_code, 302)
        aplicaciones = Pago.objects.get().aplicaciones.order_by("cuota_mensual__anio", "cuota_mensual__mes")
        self.assertEqual(
            list(aplicaciones.values_list("cuota_mensual__anio", "cuota_mensual__mes", "monto_aplicado")),
            [(2026, 11, 500), (2026, 12, 500), (2027, 1, 200)],
        )
        self.assertEqual(CuotaMensual.objects.count(), 3)

    def test_noviembre_anterior_al_alta_usa_la_tarifa_de_casa_y_preserva_diciembre(self):
        self.colonia.cuota_predeterminada = 700
        self.colonia.save(update_fields=["cuota_predeterminada"])
        TarifasVivienda.objects.create(colonia=self.colonia, desde=date(2026, 11, 1), casa=500)
        ClasificacionVivienda.objects.create(casa=self.casa, desde=date(2026, 12, 1), tipo="CASA")
        diciembre = CuotaMensual.objects.create(
            casa=self.casa, responsable=self.persona, colonia=self.colonia, anio=2026, mes=12,
            monto_original=450, saldo=450,
        )
        pantalla = self.client.get(self.url, {"casa": self.casa.pk})
        importes = pantalla.context["selector"].importes
        noviembre = 2026 * 12 + 10
        centavos = importes["registrados"].get(noviembre)
        if centavos is None:
            centavos = next(monto for inicio, monto in reversed(importes["estimados"]) if inicio <= noviembre)
        self.assertEqual(centavos, 50_000)
        self.assertEqual(self.cobrar("2026-11").status_code, 302)
        atrasada = CuotaMensual.objects.get(mes=11)
        self.assertEqual((atrasada.monto_original, atrasada.monto_pagado, atrasada.saldo), (500, 500, 0))
        diciembre.refresh_from_db()
        self.assertEqual((diciembre.monto_original, diciembre.saldo), (450, 450))

    def test_mes_pagado_anulado_o_salto_de_deuda_no_recibe_otro_pago(self):
        self.cuota(8, CuotaMensual.Estado.PAGADA, pagado=500)
        self.cuota(9, CuotaMensual.Estado.ANULADA)
        parcial = self.cuota(10)
        abono = registrar_pago(
            casa=self.casa, responsable=self.persona, usuario=self.tesorero, fecha_pago=date(2026, 10, 15),
            metodo_pago=Pago.Metodo.EFECTIVO, monto_total=100, aplicaciones=[{"cuota_id": parcial.pk, "monto": 100}],
        )
        for mes in (8, 9, 11):
            with self.subTest(mes=mes):
                self.assertEqual(self.cobrar(f"2026-{mes:02d}").status_code, 200)
                self.assertFalse(Pago.objects.exclude(pk=abono.pk).exists())
        self.assertEqual(self.cobrar("2026-10,2026-11", 900).status_code, 302)
        parcial.refresh_from_db()
        self.assertEqual(parcial.saldo, 0)
        self.assertEqual(CuotaMensual.objects.get(mes=11).monto_pagado, 500)

    def test_comprobante_de_tesoreria_aplica_un_mes_anterior_a_la_primera_cuota(self):
        diciembre = self.cuota(12)
        url = reverse("comprobante_tesoreria")
        pantalla = self.client.get(url, {"casa": self.casa.pk})
        calendario = pantalla.context["selector"].calendario
        self.assertEqual(calendario["inicio_anio_actual"], 2026 * 12)
        self.assertEqual(calendario["fin_anio_siguiente"], 2027 * 12 + 11)
        self.assertEqual(CuotaMensual.objects.count(), 1)
        with TemporaryDirectory() as archivos, self.settings(MEDIA_ROOT=archivos):
            respuesta = self.client.post(url, {
                "casa": self.casa.pk, "operacion": pantalla.context["form"]["operacion"].value(),
                "periodos": "2026-11", "fecha_pago": "2026-12-06", "monto_total": "500",
                "metodo_pago": Pago.Metodo.DEPOSITO,
                "archivo": SimpleUploadedFile("deposito.pdf", b"%PDF-1.4 prueba", content_type="application/pdf"),
            })
            self.assertEqual(respuesta.status_code, 302)
            aplicada = ComprobantePago.objects.get().cuotas.get()
            self.assertEqual((aplicada.anio, aplicada.mes, aplicada.saldo), (2026, 11, 0))
            diciembre.refresh_from_db()
            self.assertEqual(diciembre.saldo, 500)

    def test_rango_avanza_en_enero_aunque_haya_deuda_del_anio_anterior(self):
        self.cuota(11)
        with patch("django.utils.timezone.localdate", return_value=date(2027, 1, 2)):
            pantalla = self.client.get(reverse("comprobante_tesoreria"), {"casa": self.casa.pk})
        calendario = pantalla.context["selector"].calendario
        self.assertEqual(calendario["inicio_anio_actual"], 2027 * 12)
        self.assertEqual(calendario["fin_anio_siguiente"], 2028 * 12 + 11)
        self.assertEqual(calendario["primero"], 2026 * 12 + 10)

    def test_comprobante_pendiente_bloquea_el_cobro_atrasado(self):
        ComprobantePago.objects.create(
            colonia=self.colonia, casa=self.casa, responsable=self.persona, enviado_por=self.tesorero,
            monto=500, metodo_pago=Pago.Metodo.TRANSFERENCIA, archivo="comprobantes/pendiente.png",
        )
        respuesta = self.cobrar("2026-11")
        self.assertContains(respuesta, "comprobantes pendientes de revisión")
        self.assertNotContains(respuesta, 'id="dialogo-meses"')
        self.assertFalse(Pago.objects.exists())
        self.assertFalse(CuotaMensual.objects.exclude(anio=2026, mes=12).exists())
