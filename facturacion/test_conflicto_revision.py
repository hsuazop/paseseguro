from datetime import date
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from residentes.models import Responsable

from .models import AplicacionPago, ComprobanteCuota, ComprobantePago, CuotaMensual, Pago
from .services.pagos import anular_pago


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", DEFAULT_FROM_EMAIL="tesoreria@example.org")
class ConflictoRevisionTests(TestCase):
    def setUp(self):
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 12, 7)))
        self.colonia = Colonia.objects.create(nombre="Residencial de prueba")
        self.tesorero = User.objects.create_user("tesorero-prueba", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=self.tesorero, colonia=self.colonia)
        self.residente = User.objects.create_user("residente-prueba", email="vecino@example.org", rol=User.Rol.RESIDENTE)
        self.responsable = Responsable.objects.create(nombre_completo="Residente de prueba", usuario=self.residente)
        self.casa = Casa.objects.create(colonia=self.colonia, codigo="A-1", responsable_actual=self.responsable)
        self.cuotas = {
            mes: CuotaMensual.objects.create(
                casa=self.casa, colonia=self.colonia, responsable=self.responsable, anio=2026, mes=mes,
                monto_original=500, saldo=500,
            ) for mes in (10, 11, 12)
        }
        self.client.force_login(self.tesorero)

    def solicitud(self, meses, monto):
        item = ComprobantePago.objects.create(
            casa=self.casa, colonia=self.colonia, responsable=self.responsable, enviado_por=self.residente,
            archivo="comprobantes/ejemplo.pdf", monto=monto, metodo_pago=Pago.Metodo.TRANSFERENCIA,
            periodos_solicitados=[{"anio": 2026, "mes": m} for m in meses],
        )
        for mes in meses:
            ComprobanteCuota.objects.create(comprobante=item, cuota=self.cuotas[mes])
        return item

    def revisar(self, item, estado=ComprobantePago.Estado.APROBADO):
        return self.client.post(reverse("comprobante_revisar", args=[item.pk]), {"estado": estado})

    def test_avisa_que_recibo_cubrio_los_meses_sin_mover_el_pago(self):
        primera = self.solicitud([10, 11], 1000)
        segunda = self.solicitud([10, 11], 1000)
        detalle = reverse("comprobante_revisar", args=[segunda.pk])
        self.assertIsNone(self.client.get(detalle).context["aviso_pagadas"])
        self.assertEqual(self.revisar(primera).status_code, 302)
        primera.refresh_from_db()
        avisos = len(mail.outbox)
        self.assertEqual(avisos, 1)
        pagina = self.client.get(detalle)
        self.assertContains(pagina, reverse("recibo_detalle", args=[primera.pago_id]))
        self.assertContains(pagina, reverse("comprobante_revisar", args=[primera.pk]))
        self.assertContains(pagina, primera.pago.numero_recibo)

        respuesta = self.revisar(segunda)
        self.assertEqual(respuesta.status_code, 200)
        mensaje = " ".join(respuesta.context["form"].non_field_errors()).casefold()
        for dato in ("octubre", "noviembre", "2026", primera.pago.numero_recibo, f"#{primera.pk}"):
            self.assertIn(dato.casefold(), mensaje)
        segunda.refresh_from_db()
        self.assertEqual(segunda.estado, ComprobantePago.Estado.PENDIENTE)
        self.assertIsNone(segunda.pago_id)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(AplicacionPago.objects.count(), 2)
        self.assertEqual(list(self.casa.cuotas.order_by("mes").values_list("saldo", flat=True)), [0, 0, 500])
        self.assertEqual(len(mail.outbox), avisos)

        self.assertEqual(self.revisar(segunda, ComprobantePago.Estado.RECHAZADO).status_code, 302)
        segunda.refresh_from_db()
        self.assertEqual(segunda.estado, ComprobantePago.Estado.RECHAZADO)
        self.assertIsNone(segunda.pago_id)
        self.assertEqual(Pago.objects.count(), 1)

    def test_dos_abonos_validos_pueden_completar_la_misma_cuota(self):
        primera = self.solicitud([10], 200)
        segunda = self.solicitud([10], 300)
        self.assertEqual(self.revisar(primera).status_code, 302)
        self.assertEqual(self.revisar(segunda).status_code, 302)
        self.assertEqual(list(Pago.objects.order_by("pk").values_list("monto_total", flat=True)), [200, 300])
        self.cuotas[10].refresh_from_db()
        self.assertEqual(self.cuotas[10].saldo, 0)

    def test_recibo_anulado_deja_disponibles_los_meses(self):
        primera = self.solicitud([10, 11], 1000)
        segunda = self.solicitud([10, 11], 1000)
        self.assertEqual(self.revisar(primera).status_code, 302)
        primera.refresh_from_db()
        anular_pago(pago=primera.pago, usuario=self.tesorero, motivo="Corrección de prueba")
        self.assertEqual(self.revisar(segunda).status_code, 302)
        segunda.refresh_from_db()
        self.assertEqual(segunda.estado, ComprobantePago.Estado.APROBADO)
        self.assertEqual(list(Pago.objects.filter(anulado=False).values_list("pk", flat=True)), [segunda.pago_id])
