from datetime import date
from decimal import Decimal
from io import BytesIO

from django.test import Client, TestCase
from django.urls import reverse
from openpyxl import load_workbook

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from core.models import AuditLog
from residentes.models import Responsable
from .models import CuotaMensual, GastoMensual, Pago
from .services import anular_pago, registrar_pago


class GastosTests(TestCase):
    def setUp(self):
        self.colonia = Colonia.objects.create(nombre="Las Palmas")
        self.otra = Colonia.objects.create(nombre="Otra colonia")
        self.tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        UsuarioColonia.objects.create(usuario=self.tesorero, colonia=self.colonia)
        self.persona = Responsable.objects.create(nombre_completo="Ana", identidad="123")
        self.casa = Casa.objects.create(colonia=self.colonia, codigo="001", responsable_actual=self.persona)
        self.client.force_login(self.tesorero)
        self.datos = {"tipo": "VIGILANCIA", "anio": 2026, "mes": 11, "monto": "400.25", "descripcion": "Turnos de noviembre"}

    def gasto(self, **datos):
        return GastoMensual.objects.create(colonia=self.colonia, registrado_por=self.tesorero, **{**self.datos, **datos})

    def cuota(self, mes):
        return CuotaMensual.objects.create(colonia=self.colonia, casa=self.casa, responsable=self.persona,
            anio=2026, mes=mes, monto_original=500, saldo=500)

    def test_registra_varios_gastos_y_fija_colonia_y_usuario(self):
        for tipo in ("VIGILANCIA", "PINTURA", "ALBANIL", "OTRO"):
            response = self.client.post(reverse("gasto_crear"), {**self.datos, "tipo": tipo, "colonia": self.otra.pk, "registrado_por": 999})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(GastoMensual.objects.filter(colonia=self.colonia, registrado_por=self.tesorero).count(), 4)
        self.assertEqual(AuditLog.objects.filter(accion="CREAR_GASTO").count(), 4)
        response = self.client.get(reverse("gastos_lista"), {"anio": 2026, "mes": 11})
        self.assertEqual(response.context["total_gastos"], Decimal("1601.00"))
        self.assertEqual(response.context["page_obj"].paginator.count, 4)

    def test_valida_monto_periodo_tipo_y_descripcion(self):
        for campo, valor in (("monto", "0"), ("monto", "-1"), ("monto", "1.001"), ("mes", 13), ("anio", 2019),
                             ("anio", 2101), ("tipo", "INVALIDO"), ("descripcion", "   ")):
            with self.subTest(campo=campo, valor=valor):
                response = self.client.post(reverse("gasto_crear"), {**self.datos, campo: valor})
                self.assertEqual(response.status_code, 200)
                self.assertIn(campo, response.context["form"].errors)
        self.assertFalse(GastoMensual.objects.exists())

    def test_editar_conserva_colonia_y_autor_y_guarda_auditoria(self):
        gasto = self.gasto()
        response = self.client.post(reverse("gasto_editar", args=[gasto.pk]),
            {**self.datos, "monto": "300", "mes": 10, "colonia": self.otra.pk})
        self.assertEqual(response.status_code, 302)
        gasto.refresh_from_db()
        self.assertEqual(gasto.colonia, self.colonia)
        self.assertEqual(gasto.registrado_por, self.tesorero)
        self.assertEqual(gasto.monto, 300)
        audit = AuditLog.objects.get(accion="EDITAR_GASTO")
        self.assertEqual(audit.datos_anteriores["monto"], "400.25")
        self.assertEqual(audit.datos_nuevos["mes"], 10)

    def test_resumen_aplica_pagos_al_periodo_y_excluye_anulaciones(self):
        octubre, noviembre = self.cuota(10), self.cuota(11)
        pago = registrar_pago(casa=self.casa, responsable=self.persona, fecha_pago=date(2026, 12, 1),
            monto_total=700, metodo_pago="EFECTIVO", usuario=self.tesorero,
            aplicaciones=[{"cuota_id": octubre.pk, "monto": 500}, {"cuota_id": noviembre.pk, "monto": 200}])
        self.gasto()
        self.gasto(tipo="PINTURA", monto="20.50")
        self.gasto(mes=10, monto="100.00")
        self.gasto(anio=2025, monto="999.00")
        response = self.client.get(reverse("resumen_contable"), {"anio": 2026, "mes": 11})
        self.assertEqual(response.context["recaudado"], 200)
        self.assertEqual(response.context["gastos"], Decimal("420.75"))
        self.assertEqual(response.context["saldo"], Decimal("-220.75"))
        self.assertEqual(response.context["recaudado_anio"], 700)
        self.assertEqual(response.context["gastos_anio"], Decimal("520.75"))
        self.assertEqual(response.context["saldo_anio"], Decimal("179.25"))
        self.assertEqual(len(response.context["filas"]), 12)
        self.assertEqual(response.context["filas"][9]["saldo"], 400)
        self.assertEqual(len(response.context["detalle_gastos"]), 2)
        anular_pago(pago=pago, motivo="Prueba", usuario=self.tesorero)
        response = self.client.get(reverse("resumen_contable"), {"anio": 2026, "mes": 11})
        self.assertEqual(response.context["recaudado_anio"], 0)
        self.assertEqual(response.context["saldo"], Decimal("-420.75"))

    def test_aisla_colonia_en_listado_resumen_y_edicion(self):
        ajeno = GastoMensual.objects.create(colonia=self.otra, registrado_por=self.tesorero, **self.datos)
        self.gasto(monto="50")
        for nombre in ("gastos_lista", "resumen_contable"):
            response = self.client.get(reverse(nombre), {"colonia": self.otra.pk, "anio": 2026, "mes": 11})
            self.assertEqual(response.context["colonia"], self.colonia)
            self.assertEqual(response.context["total_gastos" if nombre == "gastos_lista" else "gastos"], 50)
        url = reverse("gasto_editar", args=[ajeno.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, self.datos).status_code, 404)

    def test_roles_csrf_y_sin_asignacion(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.tesorero)
        self.assertEqual(client.post(reverse("gasto_crear"), self.datos).status_code, 403)
        for rol in ("RESIDENTE", "GUARDIA"):
            user = User.objects.create_user(rol, rol=rol)
            self.client.force_login(user)
            for nombre in ("gastos_lista", "gasto_crear", "resumen_contable"):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)
            self.assertEqual(self.client.post(reverse("gasto_crear"), self.datos).status_code, 403)
        self.client.force_login(self.tesorero)
        UsuarioColonia.objects.filter(usuario=self.tesorero).delete()
        self.assertEqual(self.client.post(reverse("gasto_crear"), self.datos).status_code, 403)
        response = self.client.get(reverse("resumen_contable"))
        self.assertIsNone(response.context["colonia"])
        self.assertEqual(response.context["gastos_anio"], 0)

    def test_resumen_vacio_y_filtros_invalidos(self):
        response = self.client.get(reverse("resumen_contable"), {"anio": "no", "mes": "99"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["recaudado"], 0)
        self.assertEqual(response.context["gastos"], 0)
        self.assertEqual(response.context["saldo"], 0)

    def test_pagos_y_excel_concilian_meses_y_exportan_todo_el_historial_propio(self):
        octubre, noviembre = self.cuota(10), self.cuota(11)
        pago = registrar_pago(casa=self.casa, responsable=self.persona, fecha_pago=date(2026, 12, 1),
            monto_total=700, metodo_pago="EFECTIVO", usuario=self.tesorero,
            aplicaciones=[{"cuota_id": octubre.pk, "monto": 500}, {"cuota_id": noviembre.pk, "monto": 200}])
        self.gasto(monto="75.25")
        self.gasto(anio=2025, mes=12, monto="200.10", descripcion="=Texto del comprobante")
        GastoMensual.objects.create(colonia=self.otra, registrado_por=self.tesorero, **self.datos)
        ajena = Casa.objects.create(colonia=self.otra, codigo="AJENA", responsable_actual=self.persona)
        def recibo(casa, numero, anulado):
            return Pago(colonia=casa.colonia, casa=casa, responsable=self.persona, numero_recibo=numero,
                        usuario_que_registra=self.tesorero, monto_total=10, fecha_pago=date(2026, 12, 1),
                        metodo_pago="EFECTIVO", anulado=anulado)
        Pago.objects.bulk_create([recibo(self.casa, f"ANU-{n}", True) for n in range(25)]
                                 + [recibo(ajena, "REC-AJENO", False)])
        ruta = reverse("pagos_lista")
        pagina = self.client.get(ruta, {"page": 2, "colonia": self.otra.pk})
        self.assertEqual(pagina.context["pagos"].paginator.count, 26)
        self.assertEqual(len(pagina.context["pagos"]), 1)
        meses = {(fila["anio"], fila["mes"]): fila["saldo"] for fila in pagina.context["resumen_mensual"]}
        self.assertEqual(meses, {(2026, 11): Decimal("124.75"), (2026, 10): 500, (2025, 12): Decimal("-200.10")})
        self.assertEqual(pagina.context["totales"]["saldo"], Decimal("424.65"))
        self.assertContains(pagina, "Descargar Excel completo")
        with self.subTest("La búsqueda y la página no recortan la descarga"):
            descarga = self.client.get(ruta, {"formato":"xlsx", "page":2, "q":"inexistente", "colonia":self.otra.pk})
            self.assertEqual(descarga.status_code, 200)
            libro = load_workbook(BytesIO(descarga.content), read_only=True)
            try:
                resumen = list(libro["Resumen mensual"].values)
                self.assertEqual(resumen[-1][2:], (700, 275.35, 424.65))
                self.assertEqual({(f[1].year, f[1].month): Decimal(str(f[4])) for f in resumen[1:-1]}, meses)
                recibos = list(libro["Pagos"].values)[1:]
                self.assertEqual(len(recibos), 26)
                self.assertEqual({f[2] for f in recibos}, {self.colonia.nombre})
                self.assertEqual(sum(f[7] == "Anulado" for f in recibos), 25)
                aplicaciones = list(libro["Aplicaciones"].values)[1:]
                self.assertEqual({(f[0], f[2].month, f[5]) for f in aplicaciones},
                                 {(pago.numero_recibo, 10, 500), (pago.numero_recibo, 11, 200)})
                gastos = list(libro["Gastos"].rows)[1:]
                self.assertEqual(len(gastos), 2)
                literal = next(f[4] for f in gastos if f[4].value.startswith("="))
                self.assertEqual(literal.data_type, "s")
            finally:
                libro.close()
        for rol in ("GUARDIA", "RESIDENTE"):
            self.client.force_login(User.objects.create_user(rol, rol=rol))
            self.assertEqual(self.client.get(ruta, {"formato": "xlsx"}).status_code, 403)

    def test_administrador_solo_elige_colonias_permitidas(self):
        admin = User.objects.create_user("admin", rol="ADMINISTRADOR")
        UsuarioColonia.objects.create(usuario=admin, colonia=self.colonia)
        self.client.force_login(admin)
        response = self.client.post(reverse("gasto_crear"), {**self.datos, "colonia": self.otra.pk})
        self.assertIn("colonia", response.context["form"].errors)
        response = self.client.post(reverse("gasto_crear"), {**self.datos, "colonia": self.colonia.pk})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(GastoMensual.objects.get().registrado_por, admin)
