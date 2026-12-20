from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from facturacion.models import CuotaMensual, Pago
from facturacion.services import anular_pago, registrar_pago
from .models import RegistroPublico, Responsable


class HistorialPagosResidenteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.colonia = Colonia.objects.create(nombre="Residencial A")
        cls.otra = Colonia.objects.create(nombre="Residencial B")
        cls.persona = Responsable.objects.create(nombre_completo="Ana Díaz")
        cls.casa = Casa.objects.create(colonia=cls.colonia, codigo="A-1", responsable_actual=cls.persona)
        cls.tesorero = User.objects.create_user("tesorero-historial", rol=User.Rol.TESORERO)
        UsuarioColonia.objects.create(usuario=cls.tesorero, colonia=cls.colonia)

    def setUp(self):
        self.client.force_login(self.tesorero)
        self.url = reverse("tesoreria_residente_pagos", args=[self.persona.pk])

    def cuota(self, casa, anio, mes):
        return CuotaMensual.objects.create(
            colonia=casa.colonia, casa=casa, responsable=casa.responsable_actual,
            anio=anio, mes=mes, monto_original=500, saldo=500,
        )

    def cobrar(self, casa, metodo, *abonos):
        return registrar_pago(
            casa=casa, responsable=casa.responsable_actual, usuario=self.tesorero,
            fecha_pago=date(2026, 12, 13), metodo_pago=metodo,
            monto_total=sum(monto for _, monto in abonos),
            aplicaciones=[{"cuota_id": cuota.pk, "monto": monto} for cuota, monto in abonos],
        )

    def test_detalla_importes_por_mes_y_metodo_incluso_en_abonos_y_recibos_multimes(self):
        diciembre = self.cuota(self.casa, 2025, 12)
        enero = self.cuota(self.casa, 2026, 1)
        anulado = self.cobrar(self.casa, Pago.Metodo.OTRO, (enero, 70))
        anular_pago(pago=anulado, motivo="Registrado por error", usuario=self.tesorero)
        self.cobrar(self.casa, Pago.Metodo.TRANSFERENCIA, (diciembre, 500), (enero, Decimal("125.75")))
        self.cobrar(self.casa, Pago.Metodo.EFECTIVO, (enero, 90))

        respuesta = self.client.get(self.url)
        filas = [(a.cuota_mensual.anio, a.cuota_mensual.mes, a.monto_aplicado, a.pago.metodo_pago)
                 for a in respuesta.context["page_obj"]]
        self.assertEqual(filas, [
            (2026, 1, 90, Pago.Metodo.EFECTIVO),
            (2026, 1, Decimal("125.75"), Pago.Metodo.TRANSFERENCIA),
            (2025, 12, 500, Pago.Metodo.TRANSFERENCIA),
        ])
        for texto in ("2025", "Diciembre", "2026", "Enero", "L 125.75", "L 500.00", "L 90.00", "Efectivo", "Transferencia"):
            self.assertContains(respuesta, texto)
        self.assertNotContains(respuesta, "L 625.75")
        self.assertNotContains(respuesta, "L 70.00")

    def test_aisla_persona_y_residencial_y_conserva_pagos_de_su_vivienda_anterior(self):
        vecino = Responsable.objects.create(nombre_completo="Ana Díaz")
        self.cobrar(self.casa, Pago.Metodo.EFECTIVO, (self.cuota(self.casa, 2026, 1), 40))
        Casa.objects.create(colonia=self.colonia, codigo="A-2", responsable_actual=self.persona)
        self.casa.responsable_actual = vecino
        self.casa.save(update_fields=["responsable_actual"])
        self.cobrar(self.casa, Pago.Metodo.EFECTIVO, (self.cuota(self.casa, 2026, 2), 170))
        otra_casa = Casa.objects.create(colonia=self.otra, codigo="B-1", responsable_actual=self.persona)
        self.cobrar(otra_casa, Pago.Metodo.EFECTIVO, (self.cuota(otra_casa, 2026, 1), 290))

        respuesta = self.client.get(self.url, {"colonia": self.otra.pk})
        self.assertEqual(respuesta.context["page_obj"].paginator.count, 1)
        self.assertContains(respuesta, "L 40.00")
        self.assertNotContains(respuesta, "L 170.00")
        self.assertNotContains(respuesta, "L 290.00")
        ajeno = Responsable.objects.create(nombre_completo="Persona ajena al directorio")
        Casa.objects.create(colonia=self.otra, codigo="B-2", responsable_actual=ajeno)
        self.assertEqual(self.client.get(reverse("tesoreria_residente_pagos", args=[ajeno.pk])).status_code, 404)

    def test_directorio_enlaza_el_historial_vacio_y_restringe_el_acceso(self):
        nuevo = Responsable.objects.create(nombre_completo="Persona pendiente")
        RegistroPublico.objects.create(colonia=self.colonia, responsable=nuevo, descripcion_casa="A-3")
        pendiente = reverse("tesoreria_residente_pagos", args=[nuevo.pk])
        directorio = self.client.get(reverse("tesoreria_residentes"))
        for url in (self.url, pendiente):
            self.assertContains(directorio, 'href="' + url)
        self.assertContains(directorio, "Pagos")
        pagina = self.client.get(pendiente)
        self.assertEqual(pagina.context["page_obj"].paginator.count, 0)
        self.assertContains(pagina, nuevo.nombre_completo)
        self.assertContains(pagina, "no tiene pagos registrados")
        self.assertEqual(self.client.post(self.url).status_code, 405)
        for rol in (User.Rol.GUARDIA, User.Rol.RESIDENTE):
            with self.subTest(rol=rol):
                usuario = User.objects.create_user("perfil-" + rol, rol=rol)
                UsuarioColonia.objects.create(usuario=usuario, colonia=self.colonia)
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), reverse("login"), fetch_redirect_response=False)

    def test_paginacion_conserva_todas_las_aplicaciones_ordenadas_por_periodo(self):
        cuotas = [self.cuota(self.casa, 2024 + i // 12, 1 + i % 12) for i in range(26)]
        self.cobrar(self.casa, Pago.Metodo.TRANSFERENCIA, *((c, 1) for c in cuotas))
        primera = self.client.get(self.url).context["page_obj"]
        segunda = self.client.get(self.url, {"page": 2}).context["page_obj"]
        self.assertTrue(primera.has_next())
        self.assertFalse(segunda.has_next())
        self.assertEqual([a.cuota_mensual_id for a in [*primera, *segunda]], [c.pk for c in reversed(cuotas)])

    def test_administrador_conserva_la_residencial_seleccionada_al_abrir_y_volver(self):
        admin = User.objects.create_user("admin-historial", rol=User.Rol.ADMINISTRADOR)
        for colonia in (self.colonia, self.otra):
            UsuarioColonia.objects.create(usuario=admin, colonia=colonia)
        otra_casa = Casa.objects.create(colonia=self.otra, codigo="B-1", responsable_actual=self.persona)
        self.cobrar(self.casa, Pago.Metodo.EFECTIVO, (self.cuota(self.casa, 2026, 4), 80))
        self.cobrar(otra_casa, Pago.Metodo.DEPOSITO, (self.cuota(otra_casa, 2026, 4), 160))
        self.client.force_login(admin)
        filtro = f"?colonia={self.otra.pk}"
        directorio = reverse("tesoreria_residentes") + filtro
        self.assertContains(self.client.get(directorio), f'href="{self.url}{filtro}"')
        respuesta = self.client.get(self.url + filtro)
        self.assertContains(respuesta, f'href="{directorio}"')
        self.assertContains(respuesta, "L 160.00")
        self.assertContains(respuesta, Pago.Metodo.DEPOSITO.label)
        self.assertNotContains(respuesta, "L 80.00")
