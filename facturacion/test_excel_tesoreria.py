from datetime import date
from decimal import Decimal
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from residentes.models import Responsable

from .models import CuotaMensual, Pago
from .services import anular_pago, registrar_pago


class ExcelTesoreriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.colonia = Colonia.objects.create(nombre="Residencial de prueba")
        cls.otra = Colonia.objects.create(nombre="Otra residencial")
        cls.tesorero = User.objects.create_user("tesorero_excel", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=cls.tesorero, colonia=cls.colonia)

    def descarga(self, **filtros):
        respuesta = self.client.get(reverse("tesoreria"), {
            "anio": 2026, "mes": 11, "formato": "xlsx", **filtros,
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("attachment", respuesta["Content-Disposition"])
        self.assertEqual(respuesta["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        libro = load_workbook(BytesIO(respuesta.content), data_only=True)
        self.addCleanup(libro.close)
        return libro["Pagos del mes"]

    def cuota(self, colonia, casa, mes):
        return CuotaMensual.objects.create(
            anio=2026, mes=mes, colonia=colonia, casa=casa,
            responsable=casa.responsable_actual, monto_original=500, saldo=500,
        )

    def pagar(self, casa, aplicaciones):
        return registrar_pago(
            casa=casa, responsable=casa.responsable_actual, usuario=self.tesorero,
            fecha_pago=date(2026, 12, 4), metodo_pago=Pago.Metodo.EFECTIVO,
            monto_total=sum(monto for cuota, monto in aplicaciones),
            aplicaciones=[{"cuota_id": cuota.pk, "monto": monto} for cuota, monto in aplicaciones],
        )

    def test_excel_concilia_con_el_mes_de_cuota_y_conserva_el_nombre_del_pago(self):
        persona = Responsable.objects.create(nombre_completo="María Elena Díaz")
        casa = Casa.objects.create(colonia=self.colonia, codigo="A-11", responsable_actual=persona)
        noviembre = self.cuota(self.colonia, casa, 11)
        diciembre = self.cuota(self.colonia, casa, 12)
        mixto = self.pagar(casa, [(noviembre, 200), (diciembre, 300)])
        abono = self.pagar(casa, [(noviembre, Decimal("125.50"))])
        anulado = self.pagar(casa, [(noviembre, 25)])
        anular_pago(pago=anulado, motivo="Recibo de prueba duplicado", usuario=self.tesorero)
        nuevo = Responsable.objects.create(nombre_completo="Ocupante actual")
        casa.responsable_actual = nuevo
        casa.save(update_fields=["responsable_actual"])
        ajena = Casa.objects.create(colonia=self.otra, codigo="B-01", responsable_actual=nuevo)
        self.pagar(ajena, [(self.cuota(self.otra, ajena, 11), 500)])

        self.client.force_login(self.tesorero)
        filtros = {"anio": 2026, "mes": 11, "colonia": self.otra.pk}
        panel = self.client.get(reverse("tesoreria"), filtros)
        self.assertEqual(panel.context["recaudado"], Decimal("325.50"))
        hoja = self.descarga(**filtros)
        self.assertEqual(hoja["E4"].value, panel.context["recaudado"])
        self.assertCountEqual(
            [(nombre, fecha.date(), recibo, monto) for nombre, fecha, recibo, metodo, monto
             in hoja.iter_rows(min_row=7, max_col=5, values_only=True) if recibo],
            [(persona.nombre_completo, date(2026, 12, 4), mixto.numero_recibo, 200),
             (persona.nombre_completo, date(2026, 12, 4), abono.numero_recibo, Decimal("125.50"))],
        )

    def test_mes_vacio_se_descarga_con_total_cero(self):
        self.client.force_login(self.tesorero)
        hoja = self.descarga()
        self.assertEqual(hoja["E4"].value, 0)
        self.assertFalse(any(fila[2] for fila in hoja.iter_rows(min_row=7, max_col=5, values_only=True)))

    def test_descarga_requiere_acceso_financiero(self):
        url = reverse("tesoreria") + "?mes=11&anio=2026&formato=xlsx"
        self.assertRedirects(self.client.get(url), reverse("login"), fetch_redirect_response=False)
        for rol in (User.Rol.RESIDENTE, User.Rol.GUARDIA):
            with self.subTest(rol=rol):
                self.client.force_login(User.objects.create_user(rol, rol=rol))
                self.assertEqual(self.client.get(url).status_code, 403)
