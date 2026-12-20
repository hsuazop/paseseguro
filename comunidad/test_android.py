from datetime import datetime, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.db import transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accesos.test_uploads import foto_prueba
from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from facturacion.models import ComprobantePago, CuotaMensual
from facturacion.services.comprobantes import revisar_comprobante
from facturacion.services.pagos import registrar_pago, anular_pago
from residentes.models import Responsable
from reservas.models import AreaComun, Reserva
from visitas.models import RegistroAcceso, Visita
from .avisos import Tipo, encolar_aviso
from .models import (AlertaSOS, Comunicado, EnlaceAndroid, EntregaAviso, EntregaIngreso, EntregaSOS,
                     SolicitudMensaje, SuscripcionPush)
from .push import encolar_ingreso, procesar_lote
from .recordatorios import HONDURAS, fecha_envio, programar_recordatorios


@override_settings(FCM_CREDENTIALS="prueba", WEBPUSH_PRIVATE_KEY="", WEBPUSH_PUBLIC_KEY="", WEBPUSH_SUBJECT="")
class AndroidTests(TestCase):
    def setUp(self):
        self.colonia = Colonia.objects.create(nombre="Residencial")
        self.residente = User.objects.create_user("residente", rol="RESIDENTE")
        self.persona = Responsable.objects.create(usuario=self.residente, nombre_completo="Prueba")
        self.casa = Casa.objects.create(colonia=self.colonia, codigo="A1", responsable_actual=self.persona)
        self.tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        UsuarioColonia.objects.create(usuario=self.tesorero, colonia=self.colonia)
        self.gestion = Client()
        self.gestion.force_login(self.tesorero)
        self.client.force_login(self.residente)
        self.apk = Client(enforce_csrf_checks=True, HTTP_AUTHORIZATION="Bearer " + "a"*43)
        self.codigo = self.vincular(self.client, self.apk)
        self.sub = SuscripcionPush.objects.get()
        self.fcm = self.enterContext(patch("comunidad.fcm.cliente"))
        self.http = self.fcm.return_value = (self.fcm.session, "residencial-segura")
        self.post = self.fcm.session.post
        self.post.return_value.ok = True

    def vincular(self, cliente, apk):
        codigo = cliente.post("/push/android/preparar/").json()["codigo"]
        self.assertEqual(apk.post("/push/android/vincular/", {"codigo": codigo, "token": "t"*120},
                                  content_type="application/json").status_code, 200)
        return codigo

    def datos(self, entrega, tipo="aviso"):
        return self.apk.get(f"/push/android/datos/{tipo}/{entrega.pk}/")

    def test_alta_sin_cookies_codigo_unico_csrf_renovacion_y_cierre(self):
        self.assertTrue(self.sub.android)
        self.assertTrue(self.client.get("/push/config/?android=1").json()["activo"])
        self.assertEqual(self.apk.post("/push/android/vincular/", {"codigo": self.codigo, "token": "t"*120},
                                       content_type="application/json").status_code, 404)
        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.residente)
        self.assertEqual(navegador.post("/push/android/preparar/").status_code, 403)
        renovar = "/push/android/renovar/"
        self.assertEqual(self.client.post(renovar, {"token":"r"*120}, content_type="application/json").status_code, 404)
        self.assertEqual(self.apk.post(renovar, {"token":"r"*120}, content_type="application/json").status_code, 200)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.datos["token"], "r"*120)
        self.client.post("/logout/")
        self.assertEqual(self.apk.post(renovar, {"token":"r"*120}, content_type="application/json").status_code, 404)

    def test_prueba_en_segundo_plano_aislada(self):
        url = "/push/android/probar/"
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 429)
        self.assertEqual(procesar_lote(), 0)
        self.assertFalse(AlertaSOS.objects.exists())
        EntregaAviso.objects.update(siguiente=timezone.now())
        procesar_lote()
        entrega = EntregaAviso.objects.get()
        self.assertEqual(entrega.estado, "ACEPTADA")
        msg = self.post.call_args.kwargs["json"]["message"]
        self.assertEqual(msg["data"], {"tipo":"aviso", "entrega":str(entrega.pk)})
        self.assertEqual(msg["android"]["priority"], "HIGH")
        self.assertTrue(self.datos(entrega).json()["prueba"])
        self.assertEqual(self.client.get(f"/push/android/datos/aviso/{entrega.pk}/").status_code, 404)
        self.client.post("/push/desactivar/")
        self.assertEqual(self.datos(entrega).status_code, 404)

    def test_panel_no_muestra_token_sesion_ni_huella_de_alta(self):
        self.client.post("/push/android/preparar/")
        enlace = EnlaceAndroid.objects.get()
        administrador = User.objects.create_superuser("admin-avisos")
        self.gestion.force_login(administrador)
        for objeto in (enlace, self.sub):
            respuesta = self.gestion.get(reverse(f"admin:comunidad_{objeto._meta.model_name}_change", args=[objeto.pk]))
            for secreto in (self.sub.session_key, self.sub.datos["token"], self.sub.endpoint_hash, enlace.huella):
                self.assertNotContains(respuesta, secreto)

    def test_ingreso_solo_para_responsable_antes_y_despues_del_envio(self):
        guardia = User.objects.create_user("vigilante", rol="GUARDIA")
        visita = Visita.objects.create(casa=self.casa, creado_por=self.residente, nombre_visitante="Prueba",
                                       fecha_inicio=timezone.now(), temporalidad="MULTIPLE", max_usos=2)
        ingreso = RegistroAcceso.objects.create(visita=visita, registrado_por=guardia,
                                                datos_ingreso={"usuario_residente_id": self.residente.pk})
        encolar_ingreso(ingreso)
        entrega = EntregaIngreso.objects.get()
        self.assertEqual(self.datos(entrega, "ingreso").status_code, 404)
        procesar_lote()
        self.assertEqual(self.post.call_args.kwargs["json"]["message"]["android"]["priority"], "HIGH")
        self.assertEqual(self.post.call_args.kwargs["json"]["message"]["data"],
                         {"tipo": "ingreso", "entrega": str(entrega.pk)})
        self.assertEqual(self.datos(entrega, "ingreso").json()["url"],
                         reverse("visita_detalle", args=[self.casa.pk, visita.pk]) + "#ingresos")
        Casa.objects.filter(pk=self.casa.pk).update(responsable_actual=None)
        self.assertEqual(self.datos(entrega, "ingreso").status_code, 404)

    def test_escaneo_qr_es_solo_lectura_y_confirmacion_unica(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(RegistroAcceso._meta.get_field("foto"), "storage",
                                        FileSystemStorage(location=carpeta)))
        guardia = User.objects.create_user("vigilante", rol="GUARDIA")
        UsuarioColonia.objects.create(usuario=guardia, colonia=self.colonia)
        guard = Client()
        guard.force_login(guardia)
        visita = Visita.objects.create(casa=self.casa, creado_por=self.residente, nombre_visitante="Visita de prueba",
                                       fecha_inicio=timezone.now()-timedelta(minutes=1))
        enlace = reverse("visita_publica", args=[visita.token_publico])
        registrar = reverse("visita_registrar_acceso", args=[visita.pk])
        self.assertRedirects(guard.post(reverse("escanear_visita"), {"codigo": "http://testserver"+enlace}), registrar)
        operacion = uuid4()
        guard.post(registrar, {"operacion": operacion})
        self.assertFalse(EntregaIngreso.objects.exists())
        for _ in range(2):
            self.assertEqual(guard.post(registrar, {"operacion": operacion, "foto": foto_prueba()}).status_code, 302)
        procesar_lote()
        self.post.assert_called_once()
        item = EntregaIngreso.objects.get()
        self.assertEqual(item.suscripcion, self.sub)
        self.assertIn("Visita de prueba ingresó a Residencial", self.datos(item, "ingreso").json()["body"])
        self.assertNotIn("Visita de prueba", str(self.post.call_args.kwargs["json"]))

    def cuota_para_recordatorio(self):
        reloj = self.enterContext(patch("comunidad.recordatorios.timezone"))
        reloj.localtime.return_value = datetime(2025, 11, 30, 9, tzinfo=HONDURAS)
        return CuotaMensual.objects.create(colonia=self.colonia, casa=self.casa, responsable=self.persona,
                                           anio=2025, mes=11, monto_original=100, saldo=100)

    def test_programacion_por_fecha_de_honduras(self):
        for momento, aplica in [("2025-11-30T14:59:59+00:00", False), ("2025-11-30T15:00:00+00:00", True),
                                ("2025-12-01T05:00:00+00:00", True), ("2025-12-01T06:00:00+00:00", False),
                                ("2024-02-29T16:00:00+00:00", False), ("2025-12-31T16:00:00+00:00", False)]:
            with self.subTest(momento=momento), patch("django.utils.timezone.now", return_value=datetime.fromisoformat(momento)):
                self.assertEqual(bool(fecha_envio()), aplica)

    def test_recordatorio_mensual_unico_solo_android(self):
        cuota = self.cuota_para_recordatorio()
        SuscripcionPush.objects.create(usuario=self.residente, session_key=self.sub.session_key,
                                        avisos_residente=True, datos={"endpoint":"web"}, endpoint_hash="w"*64)
        for _ in range(2):
            call_command("procesar_push", verbosity=0)
        self.post.assert_called_once()
        item = EntregaAviso.objects.get()
        self.assertEqual((item.tipo, item.objeto_id, item.suscripcion), (Tipo.RECORDATORIO, cuota.pk, self.sub))
        msg = self.datos(item).json()
        self.assertIn("cordialmente", msg["body"])
        self.assertIn("noviembre de 2025", msg["body"])
        self.assertEqual(msg["url"], reverse("comprobante_enviar", args=[self.casa.pk]))
        self.assertNotIn("noviembre", str(self.post.call_args.kwargs["json"]))
        cuota.estado = "PAGADA"
        cuota.saldo = 0
        cuota.save()
        self.assertEqual(self.datos(item).status_code, 404)

    def test_sin_recordatorio_para_pagos_abonos_anulaciones_y_otros_meses(self):
        cuota = self.cuota_para_recordatorio()
        for estado, pagado in [("PAGADA", 100), ("PARCIAL", 50), ("ANULADA", 0)]:
            CuotaMensual.objects.filter(pk=cuota.pk).update(estado=estado, monto_pagado=pagado, saldo=100-pagado)
            programar_recordatorios()
        CuotaMensual.objects.filter(pk=cuota.pk).update(estado="PENDIENTE", mes=10)
        programar_recordatorios()
        self.assertFalse(EntregaAviso.objects.exists())

    def test_comprobante_ligado_o_antiguo_incluso_despues_de_encolar(self):
        cuota = self.cuota_para_recordatorio()
        c = ComprobantePago.objects.create(casa=self.casa, colonia=self.colonia, responsable=self.persona,
            enviado_por=self.residente, monto=100, archivo="prueba.jpg",
            periodos_solicitados=[{"anio":2025,"mes":10},{"anio":2025,"mes":11}])
        programar_recordatorios()
        self.assertFalse(EntregaAviso.objects.exists())
        c.periodos_solicitados = [{"anio":2025,"mes":10}]
        c.save()
        programar_recordatorios()
        self.assertEqual(EntregaAviso.objects.count(), 1)
        c.cuotas.add(cuota)
        procesar_lote()
        self.assertEqual(EntregaAviso.objects.get().estado, "CANCELADA")
        self.post.assert_not_called()

    def test_recordatorio_excluye_rechazado_y_cambio_de_responsable(self):
        cuota = self.cuota_para_recordatorio()
        c = ComprobantePago.objects.create(casa=self.casa, colonia=self.colonia, responsable=self.persona,
            enviado_por=self.residente, monto=100, archivo="prueba.jpg", estado="RECHAZADO")
        c.cuotas.add(cuota)
        programar_recordatorios()
        self.assertFalse(EntregaAviso.objects.exists())
        c.cuotas.clear()
        programar_recordatorios()
        Casa.objects.filter(pk=self.casa.pk).update(responsable_actual=None)
        procesar_lote()
        self.assertEqual(EntregaAviso.objects.get().estado, "CANCELADA")
        self.post.assert_not_called()

    def comunicado(self):
        return Comunicado.objects.create(colonia=self.colonia, publicado_por=self.tesorero,
                                         titulo="Reunión", contenido="Detalles privados")

    def test_comunicado_sin_duplicar_y_solo_residencial_activa(self):
        otra = Colonia.objects.create(nombre="Otra")
        otro = Comunicado.objects.create(colonia=otra, publicado_por=self.tesorero, titulo="Privado", contenido="Texto")
        encolar_aviso(otro, Tipo.COMUNICADO)
        self.assertFalse(EntregaAviso.objects.exists())
        self.assertEqual(self.gestion.post(reverse("comunicado_crear"), {
            "titulo": "Asamblea", "contenido": "Datos privados", "activo": "on",
        }).status_code, 302)
        aviso = Comunicado.objects.get(colonia=self.colonia)
        encolar_aviso(aviso, Tipo.COMUNICADO)
        procesar_lote()
        self.post.assert_called_once()
        item = EntregaAviso.objects.get()
        self.assertEqual(self.datos(item).json()["url"], reverse("comunicados_lista", args=[self.casa.pk]))
        aviso.activo = False
        aviso.save()
        self.assertEqual(self.datos(item).status_code, 404)

    def test_fcm_caducado_desactiva_y_error_temporal_reintenta(self):
        encolar_aviso(self.comunicado(), Tipo.COMUNICADO)
        resp = self.post.return_value
        resp.ok = False
        resp.status_code = 503
        resp.json.return_value = {"error":{"details":[{"errorCode":"UNAVAILABLE"}]}}
        procesar_lote()
        self.assertEqual(EntregaAviso.objects.get().estado, "PENDIENTE")
        EntregaAviso.objects.update(siguiente=timezone.now())
        resp.status_code = 404
        resp.json.return_value = {"error":{"details":[{"errorCode":"UNREGISTERED"}]}}
        procesar_lote()
        self.assertEqual(EntregaAviso.objects.get().estado, "FALLIDA")
        self.sub.refresh_from_db()
        self.assertFalse(self.sub.activa)

    def test_reasignacion_pierde_acceso_y_no_recibe_avisos(self):
        encolar_aviso(self.comunicado(), Tipo.COMUNICADO)
        self.casa.responsable_actual = None
        self.casa.save()
        procesar_lote()
        self.post.assert_not_called()
        self.assertEqual(EntregaAviso.objects.get().estado, "CANCELADA")

    def test_guardia_sos_y_prueba(self):
        guardia = User.objects.create_user("guardia", rol="GUARDIA")
        UsuarioColonia.objects.create(usuario=guardia, colonia=self.colonia)
        guard = Client()
        guard.force_login(guardia)
        self.vincular(guard, self.apk)
        otra = Colonia.objects.create(nombre="Otra")
        otro = User.objects.create_user("otro_guardia", rol="GUARDIA")
        UsuarioColonia.objects.create(usuario=otro, colonia=otra)
        guard2 = Client()
        guard2.force_login(otro)
        apk2 = Client(HTTP_AUTHORIZATION="Bearer " + "b"*43)
        self.vincular(guard2, apk2)
        respuesta = self.client.post(reverse("alerta_sos", args=[self.casa.pk]),
                                     {"mensaje":"Datos","colonia":otra.pk})
        self.assertEqual(respuesta.status_code, 302)
        alerta = AlertaSOS.objects.get()
        self.assertEqual(alerta.colonia, self.colonia)
        procesar_lote()
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.kwargs["json"]["message"]["data"]["tipo"], "sos")
        self.assertEqual(self.post.call_args.kwargs["json"]["message"]["android"]["priority"], "HIGH")
        entrega = EntregaSOS.objects.get()
        self.assertEqual(entrega.suscripcion.usuario, guardia)
        self.assertEqual(apk2.get(f"/push/android/datos/sos/{entrega.pk}/").status_code, 404)
        self.assertEqual(self.datos(entrega, "sos").json()["title"], "SOS · Casa A1")
        self.assertIn("Residencial", self.datos(entrega, "sos").json()["body"])
        self.assertEqual(self.datos(entrega, "sos").json()["url"], reverse("sos_guardia_detalle", args=[alerta.pk]))
        guard.post("/logout/")
        self.assertEqual(self.datos(entrega, "sos").status_code, 404)

    def test_solicitud_y_reserva(self):
        solicitud = SolicitudMensaje.objects.create(colonia=self.colonia, casa=self.casa, usuario=self.residente,
                                                     asunto="Luz", mensaje="Revisar")
        self.gestion.post(reverse("solicitud_responder", args=[solicitud.pk]), {"estado":"RESUELTO","respuesta":"Listo"})
        area = AreaComun.objects.create(colonia=self.colonia, nombre="Salón")
        reserva = Reserva.objects.create(area=area, casa=self.casa, usuario=self.residente, fecha=timezone.localdate(),
                                         hora_inicio="11:00", hora_fin="12:00")
        self.gestion.post(reverse("reserva_revisar", args=[reserva.pk]), {"estado":"APROBADA"})
        procesar_lote()
        self.assertEqual(self.post.call_count, 2)
        for tipo, destino in [(Tipo.RESERVA,"areas_lista"), (Tipo.SOLICITUD,"solicitudes_lista")]:
            item = EntregaAviso.objects.get(tipo=tipo)
            self.assertEqual(self.datos(item).json()["url"], reverse(destino, args=[self.casa.pk]))

    def test_pagos_rechazo_anulacion_y_rollback(self):
        fecha = timezone.localdate()
        cuota = CuotaMensual.objects.create(colonia=self.colonia, casa=self.casa, responsable=self.persona,
                                             anio=fecha.year, mes=fecha.month, monto_original=100, saldo=100)
        comprobante = ComprobantePago.objects.create(casa=self.casa, colonia=self.colonia, responsable=self.persona,
                                                     enviado_por=self.residente, monto=100, archivo="ejemplo.jpg")
        revisar_comprobante(comprobante.pk, {"estado":"RECHAZADO","comentario_revision":"Detalle"}, self.tesorero)
        datos = dict(casa=self.casa, responsable=self.persona, fecha_pago=fecha, monto_total=100,
                     metodo_pago="EFECTIVO", aplicaciones=[{"cuota_id":cuota.pk,"monto":100}], usuario=self.tesorero)
        with transaction.atomic():
            registrar_pago(**datos)
            transaction.set_rollback(True)
        self.assertFalse(EntregaAviso.objects.filter(tipo=Tipo.PAGO).exists())
        pago = registrar_pago(**datos)
        procesar_lote()
        self.assertEqual(self.post.call_count, 2)
        item = EntregaAviso.objects.get(tipo=Tipo.PAGO)
        self.assertEqual(self.datos(item).json()["url"], reverse("recibo_detalle", args=[pago.pk]))
        anular_pago(pago=pago, motivo="Error de registro", usuario=self.tesorero)
        procesar_lote()
        self.assertEqual(self.datos(item).status_code, 404)
        self.assertEqual(EntregaAviso.objects.get(tipo=Tipo.ANULACION).estado,"ACEPTADA")
