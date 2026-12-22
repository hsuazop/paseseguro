import json
from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accesos.models import EntradaManual, FotoEntrada, RegistroVehicular, Vehiculo
from accesos.test_uploads import aislar_fotos, foto_prueba
from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from comunidad.models import Clasificado, Comunicado, EntregaAviso, EntregaIngreso, EntregaSOS, SuscripcionPush
from core.models import AuditLog
from facturacion.models import ComprobantePago, CuotaMensual, Pago
from facturacion.services.comprobantes import revisar_comprobante
from residentes.models import Responsable
from visitas.models import RegistroAcceso, Visita


@override_settings(API_MOVIL_ACTIVA=True, PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class MovilTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.colonia = Colonia.objects.create(nombre="Propia")
        cls.otra = Colonia.objects.create(nombre="Otra")
        cls.residente = User.objects.create_user("residente", password="prueba")
        cls.persona = Responsable.objects.create(nombre_completo="Residente", usuario=cls.residente)
        cls.casa = Casa.objects.create(colonia=cls.colonia, codigo="A1", responsable_actual=cls.persona)
        cls.otra_casa = Casa.objects.create(colonia=cls.otra, codigo="A1")
        cls.guardia = User.objects.create_user("guardia", rol="GUARDIA", password="prueba")
        cls.otro = User.objects.create_user("otro", rol="GUARDIA", password="prueba")
        UsuarioColonia.objects.create(usuario=cls.guardia, colonia=cls.colonia)
        UsuarioColonia.objects.create(usuario=cls.otro, colonia=cls.otra)
        cls.ruta = f"/api/v1/casas/{cls.casa.pk}/"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.vecino = self.sesion("residente")
        self.caseta = self.sesion("guardia")
        self.ajeno = self.sesion("otro")

    def sesion(self, nombre):
        cliente = APIClient(enforce_csrf_checks=True)
        cliente.credentials(HTTP_X_CSRFTOKEN=cliente.get("/api/v1/csrf/").json()["csrf"])
        r = cliente.post("/api/v1/sesion/iniciar/", {"username": nombre, "password": "prueba"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        cliente.credentials(HTTP_X_CSRFTOKEN=cliente.cookies["csrftoken"].value)
        return cliente

    def suscribir(self, cliente, usuario):
        SuscripcionPush.objects.create(usuario=usuario, session_key=cliente.session.session_key,
                                      datos={"canal": "android"}, endpoint_hash=str(uuid4()))

    def test_sesion_y_csrf(self):
        cliente = APIClient(enforce_csrf_checks=True)
        self.assertEqual(cliente.get("/api/v1/sesion/").status_code, 401)
        self.assertEqual(cliente.post("/api/v1/sesion/iniciar/", {}, format="json").status_code, 403)
        self.assertEqual(self.vecino.get("/api/v1/sesion/").json()["casas"][0]["codigo"], "A1")
        self.assertIn("no-store", self.vecino.get("/api/v1/sesion/")["Cache-Control"])
        self.vecino.credentials()
        self.assertEqual(self.vecino.delete("/api/v1/sesion/").status_code, 403)
        self.vecino.credentials(HTTP_X_CSRFTOKEN=self.vecino.cookies["csrftoken"].value)
        self.assertEqual(self.vecino.delete("/api/v1/sesion/").status_code, 204)
        self.assertEqual(self.vecino.get("/api/v1/sesion/").status_code, 401)

    def test_temporal_inactivo_y_reasignacion(self):
        self.residente.debe_cambiar_password = True
        self.residente.save()
        self.assertEqual(self.vecino.get("/api/v1/sesion/").status_code, 403)
        self.assertEqual(self.vecino.delete("/api/v1/sesion/").status_code, 204)
        self.guardia.asignaciones_colonia.update(activa=False)
        self.assertEqual(self.caseta.get("/api/v1/guardia/sos/").status_code, 403)
        self.otro.is_active = False
        self.otro.save()
        self.assertEqual(self.ajeno.get("/api/v1/sesion/").status_code, 401)

    def test_casas_y_roles(self):
        for ruta in ("cuenta/", "visitas/", "sos/", "comunicados/", "comprobantes/",
                     "perfil/", "vehiculos/", "clasificados/"):
            self.assertEqual(self.caseta.get(self.ruta + ruta).status_code, 403)
            ajena = f"/api/v1/casas/{self.otra_casa.pk}/{ruta}"
            self.assertEqual(self.vecino.get(ajena, {"colonia": self.otra.pk}).status_code, 404)
        self.assertEqual(self.vecino.get("/api/v1/guardia/sos/").status_code, 403)
        self.casa.responsable_actual = None
        self.casa.save()
        self.assertEqual(self.vecino.get(self.ruta + "cuenta/").status_code, 403)

    def test_saldo_y_comunicados(self):
        for colonia, casa in [(self.colonia, self.casa), (self.otra, self.otra_casa)]:
            Comunicado.objects.create(colonia=colonia, titulo=colonia.nombre, contenido="aviso", publicado_por=self.guardia)
            CuotaMensual.objects.create(colonia=colonia, casa=casa, responsable=self.persona, mes=1, anio=2026,
                                        monto_original=900, monto_pagado=200, saldo=700, estado="PARCIAL")
        self.assertEqual(self.vecino.get(self.ruta + "cuenta/").json()["saldo_total"], "700.00")
        publicaciones = self.vecino.get(self.ruta + "comunicados/").json()
        self.assertEqual([x["titulo"] for x in publicaciones], ["Propia"])

    def test_perfil_propio_y_cambio_de_clave(self):
        ruta = self.ruta + "perfil/"
        respuesta = self.vecino.get(ruta)
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertNotIn("password", respuesta.content.decode())
        banco = respuesta.json()["bancos"][0]["valor"]
        datos = {"nombre": "Olga", "apellido": "Rivera", "correo": "o@example.org", "banco": banco,
                 "numero_cuenta": "0012", "telefono": "555", "usuario": self.guardia.pk, "rol": "GUARDIA"}
        self.assertEqual(self.caseta.post(ruta, datos, format="json").status_code, 403)
        self.assertEqual(self.vecino.post(ruta, datos, format="json").json()["nombre"], "Olga Rivera")
        self.persona.refresh_from_db()
        self.assertEqual((self.persona.nombre_completo, self.persona.telefono, self.persona.banco),
                         ("Olga Rivera", "555", banco))
        sesion = self.vecino.session.session_key
        clave = "Limon.4071Verde"
        cambio = {"nombre": "Ana", "password_actual": "mal", "password_nueva": clave,
                  "confirmar_password": clave}
        self.assertEqual(self.vecino.post(ruta, cambio, format="json").status_code, 400)
        self.assertEqual(self.vecino.get(ruta).json()["nombre"], "Olga")
        cambio["password_actual"] = "prueba"
        self.assertEqual(self.vecino.post(ruta, cambio, format="json").status_code, 200)
        self.assertNotEqual(sesion, self.vecino.session.session_key)
        self.assertEqual(self.vecino.get(ruta).json()["numero_cuenta"], "0012")
        self.residente.refresh_from_db()
        self.assertTrue(self.residente.check_password(clave))
        self.assertEqual(self.residente.rol, "RESIDENTE")
        self.assertEqual(self.residente.username, "residente")

    def test_correo_de_ingreso_unico(self):
        ruta = self.ruta + "perfil/"
        User.objects.filter(pk=self.residente.pk).update(username="uno@example.org")
        User.objects.filter(pk=self.guardia.pk).update(email="dos@example.org")
        datos = {"nombre": "Eva", "correo": "dos@example.org"}
        self.assertEqual(self.vecino.post(ruta, datos, format="json").status_code, 400)
        datos["correo"] = "Tres@example.org"
        self.assertEqual(self.vecino.post(ruta, datos, format="json").status_code, 200)
        self.assertEqual(self.vecino.get(ruta).json()["usuario"], "tres@example.org")

    def test_vehiculos_privados_placa_unica(self):
        ruta = self.ruta + "vehiculos/"
        datos = {"placa": " haa 444 ", "tipo": "PICKUP", "marca": "Ford", "casa": self.otra_casa.pk,
                 "colonia": self.otra.pk, "activo": False}
        self.assertEqual(self.caseta.post(ruta, datos, format="json").status_code, 403)
        alta = self.vecino.post(ruta, datos, format="json")
        self.assertEqual(alta.status_code, 201, alta.content)
        vehiculo = Vehiculo.objects.get(pk=alta.json()["id"])
        self.assertEqual((vehiculo.casa, vehiculo.responsable, vehiculo.colonia, vehiculo.placa),
                         (self.casa, self.persona, self.colonia, "HAA444"))
        datos["placa"] = "HAA444"
        self.assertEqual(self.vecino.post(ruta, datos, format="json").status_code, 409)
        segunda = Casa.objects.create(colonia=self.colonia, codigo="A2", responsable_actual=self.persona)
        Vehiculo.objects.create(colonia=self.colonia, casa=segunda, responsable=self.persona, placa="ABC")
        self.assertEqual(self.vecino.get(ruta).json(), [alta.json()])
        vehiculo.activo = False
        vehiculo.save()
        self.assertEqual(self.vecino.get(ruta).json(), [])

    def test_clasificados_con_foto_y_separacion(self):
        ruta = self.ruta + "clasificados/"
        datos = {"titulo": "Mesa de madera", "descripcion": "Redonda", "precio": "125.75",
                 "usuario": self.otro.pk, "colonia": self.otra.pk, "activo": False}
        self.assertEqual(self.caseta.post(ruta, datos, format="json").status_code, 403)
        self.assertEqual(self.vecino.post(ruta, {**datos, "precio": "0"}, format="json").status_code, 400)
        falsa = SimpleUploadedFile("imagen.jpg", b"texto")
        self.assertEqual(self.vecino.post(ruta, {**datos, "imagen": falsa}).status_code, 400)
        with TemporaryDirectory() as temporal, self.settings(MEDIA_ROOT=temporal):
            r = self.vecino.post(ruta, {**datos, "imagen": foto_prueba()}, format="multipart")
            self.assertEqual(r.status_code, 201, r.content)
            item = Clasificado.objects.get()
            self.assertEqual((item.usuario, item.colonia), (self.residente, self.colonia))
            self.assertTrue(r.json()["tiene_imagen"])
            self.assertNotIn("imagen", r.json())
            self.assertEqual(self.vecino.get(ruta).json(), [r.json()])
            foto = f"{ruta}{item.pk}/imagen/"
            respuesta = self.vecino.get(foto)
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn("no-store", respuesta["Cache-Control"])
            self.assertTrue(b"".join(respuesta.streaming_content))
            self.assertEqual(self.caseta.get(foto).status_code, 403)
            item.colonia = self.otra
            item.save()
            self.assertEqual(self.vecino.get(foto).status_code, 404)
            self.assertEqual(self.vecino.get(ruta).json(), [])
            item.colonia, item.activo = self.colonia, False
            item.save()
            self.assertEqual(self.vecino.get(foto).status_code, 404)
            self.assertEqual(self.vecino.get(ruta).json(), [])

    def test_comunicados_solo_lectura_con_archivo(self):
        ruta = self.ruta + "comunicados/"
        self.assertEqual(self.vecino.post(ruta, {}, format="json").status_code, 405)
        with TemporaryDirectory() as temporal, self.settings(MEDIA_ROOT=temporal):
            aviso = Comunicado.objects.create(colonia=self.colonia, titulo="Cierre", contenido="Lunes",
                                             publicado_por=self.guardia,
                                             adjunto=SimpleUploadedFile("interno.pdf", b"PDF"))
            contenido = self.vecino.get(ruta).json()[0]
            self.assertEqual(contenido["adjunto"], f"comunicado-{aviso.pk}.pdf")
            self.assertEqual(self.vecino.get(ruta, {"pagina": 2}).json(), [])
            self.assertEqual(self.vecino.get(ruta, {"pagina": 0}).status_code, 400)
            archivo = f"{ruta}{aviso.pk}/adjunto/"
            self.assertEqual(b"".join(self.vecino.get(archivo).streaming_content), b"PDF")
            self.assertEqual(self.vecino.get(f"{ruta}{aviso.pk}/imagen/").status_code, 404)
            aviso.activo = False
            aviso.save()
            self.assertEqual(self.vecino.get(archivo).status_code, 404)

    def test_sos_sin_caseta_suscrita_no_promete_entrega(self):
        r = self.vecino.post(self.ruta + "sos/", {"mensaje": "Prueba"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.json()["aviso_encolado"])
        self.assertEqual(self.caseta.get("/api/v1/guardia/sos/").json()[0]["id"], r.json()["id"])

    def test_sos_aislado_y_cierre(self):
        self.suscribir(self.caseta, self.guardia)
        self.suscribir(self.ajeno, self.otro)
        r = self.vecino.post(self.ruta + "sos/", {"mensaje": "Simulación", "colonia": self.otra.pk}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(EntregaSOS.objects.get().suscripcion.usuario_id, self.guardia.pk)
        self.assertTrue(r.json()["aviso_encolado"])
        url = "/api/v1/guardia/sos/"
        detalle = url + str(r.json()["id"]) + "/"
        self.assertEqual(self.ajeno.get(url).json(), [])
        self.assertEqual(self.ajeno.post(detalle, {"accion": "atender"}, format="json").status_code, 404)
        self.assertEqual(self.caseta.get(url).json()[0]["casa"], "A1")
        for accion, codigo in [("cerrar", 409), ("atender", 200), ("atender", 409), ("cerrar", 200)]:
            self.assertEqual(self.caseta.post(detalle, {"accion": accion}, format="json").status_code, codigo)
        self.assertEqual(self.caseta.get(url).json(), [])

    @patch("api.v1.android.disponible", return_value=True)
    def test_android_sos_y_confirmacion_privados(self, _disponible):
        movil = "/api/v1/android/sos/"
        activas = "/api/v1/sos/activas/"
        for cliente, clave in [(self.vecino, "v"), (self.caseta, "g"), (self.ajeno, "a")]:
            datos = {"instalacion": clave * 43, "token": clave * 80, "colonia": self.otra.pk,
                     "avisos_residente": True}
            for _ in range(2):
                self.assertEqual(cliente.post(movil, datos, format="json").json(), {"activo": True})
        self.assertEqual(SuscripcionPush.objects.filter(activa=True).count(), 3)
        self.assertEqual(SuscripcionPush.objects.get(avisos_residente=True).usuario, self.residente)
        alerta = self.vecino.post(self.ruta + "sos/", {"mensaje": "Prueba"}, format="json").json()
        self.assertEqual(self.ajeno.get(activas).json(), [])
        self.assertEqual(self.caseta.get(activas).json()[0]["casa_id"], self.casa.pk)
        self.assertEqual(self.vecino.get(activas).json()[0]["estado"], "NUEVA")
        entrega = EntregaSOS.objects.get()
        self.assertEqual(entrega.suscripcion.usuario, self.guardia)
        entrega.estado = "ACEPTADA"
        entrega.save()
        def leer(tipo, pk, clave):
            return self.client.get(f"/push/android/datos/{tipo}/{pk}/", HTTP_AUTHORIZATION="Bearer " + clave * 43)
        self.assertEqual(leer("sos", entrega.pk, "a").status_code, 404)
        self.assertEqual(leer("sos", entrega.pk, "g").json()["sos_id"], alerta["id"])
        ruta = f"/api/v1/guardia/sos/{alerta['id']}/"
        self.assertEqual(self.ajeno.post(ruta, {"accion": "atender"}, format="json").status_code, 404)
        self.assertFalse(EntregaAviso.objects.exists())
        for codigo in (200, 409):
            self.assertEqual(self.caseta.post(ruta, {"accion": "atender"}, format="json").status_code, codigo)
        self.assertEqual(leer("sos", entrega.pk, "g").status_code, 404)
        self.assertEqual(self.vecino.get(activas).json()[0]["estado"], "ATENDIENDO")
        confirmacion = EntregaAviso.objects.get()
        self.assertEqual(confirmacion.tipo, "SOS_ATENDIDO")
        self.assertEqual(confirmacion.suscripcion.usuario, self.residente)
        confirmacion.estado = "ACEPTADA"
        confirmacion.save()
        self.assertEqual(leer("aviso", confirmacion.pk, "v").json()["sos_id"], alerta["id"])
        self.assertEqual(leer("aviso", confirmacion.pk, "g").status_code, 404)
        self.assertEqual(self.caseta.post(ruta, {"accion": "cerrar"}, format="json").status_code, 200)
        self.assertEqual(self.vecino.get(activas).json(), [])
        self.assertEqual(leer("aviso", confirmacion.pk, "v").status_code, 404)
        self.assertEqual(self.caseta.delete(movil).status_code, 204)
        self.assertEqual(self.vecino.delete("/api/v1/sesion/").status_code, 204)
        self.assertEqual(SuscripcionPush.objects.get(activa=True).usuario, self.otro)

    def pase(self):
        datos = {"nombre_visitante": "Invitada", "fecha_inicio": timezone.localdate().isoformat()}
        r = self.vecino.post(self.ruta + "visitas/", datos, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return r.json()

    @patch("api.v1.android.disponible", return_value=True)
    def test_ingreso_android_solo_para_instalaciones_con_avisos(self, _disponible):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(RegistroAcceso._meta.get_field("foto"), "storage", FileSystemStorage(carpeta)))
        datos = {"instalacion": "x" * 43, "token": "x" * 80}
        for habilitar in (False, True):
            if habilitar:
                datos["avisos_residente"] = True
            self.assertEqual(self.vecino.post("/api/v1/android/sos/", datos, format="json").status_code, 200)
            pase = self.pase()
            ingreso = f"/api/v1/guardia/visitas/{pase['id']}/ingresos/"
            self.assertEqual(self.caseta.post(ingreso, {"operacion": str(uuid4()), "foto": foto_prueba()}).status_code, 200)
            self.assertEqual(EntregaIngreso.objects.count(), int(habilitar))
        entrega = EntregaIngreso.objects.get()
        entrega.estado = "ACEPTADA"
        entrega.save()
        url = f"/push/android/datos/ingreso/{entrega.pk}/"
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION="Bearer " + "y" * 43).status_code, 404)
        self.assertIn("Invitada", self.client.get(url, HTTP_AUTHORIZATION="Bearer " + "x" * 43).json()["body"])
        self.assertEqual(self.vecino.delete("/api/v1/android/sos/").status_code, 204)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION="Bearer " + "x" * 43).status_code, 404)

    def test_consulta_e_ingreso_idempotente(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(RegistroAcceso._meta.get_field("foto"), "storage", FileSystemStorage(carpeta)))
        self.suscribir(self.vecino, self.residente)
        pase = self.pase()
        consulta = "/api/v1/guardia/visitas/verificar/"
        for valor in [pase["qr"], pase["clave_acceso"]]:
            self.assertTrue(self.caseta.post(consulta, {"codigo": valor}, format="json").json()["vigente"])
            self.assertEqual(self.ajeno.post(consulta, {"codigo": valor}, format="json").status_code, 404)
        self.assertFalse(RegistroAcceso.objects.exists())
        ingreso = f"/api/v1/guardia/visitas/{pase['id']}/ingresos/"
        operacion = str(uuid4())
        self.assertEqual(self.caseta.post(ingreso, {"operacion": operacion}).status_code, 400)
        for cliente, codigo, op in [(self.ajeno, 404, operacion), (self.caseta, 200, operacion),
                                    (self.caseta, 200, operacion), (self.caseta, 409, str(uuid4()))]:
            r = cliente.post(ingreso, {"operacion": op, "foto": foto_prueba()})
            self.assertEqual(r.status_code, codigo, r.content)
        self.assertEqual(EntregaIngreso.objects.count(), 1)
        self.assertEqual(RegistroAcceso.objects.count(), 1)
        self.assertEqual(Visita.objects.get().usos_actuales, 1)

    def test_cancelar_pase(self):
        pase = self.pase()
        r = self.vecino.delete(self.ruta + f"visitas/{pase['id']}/")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(Visita.objects.get().vigente)
        datos = {"nombre_visitante": "Ayer", "fecha_inicio": (timezone.localdate() - timedelta(days=1)).isoformat()}
        self.assertEqual(self.vecino.post(self.ruta + "visitas/", datos, format="json").status_code, 400)

    def preparar_envio(self):
        carpeta = self.enterContext(TemporaryDirectory())
        storage = FileSystemStorage(carpeta)
        self.enterContext(patch.object(ComprobantePago._meta.get_field("archivo"), "storage", storage))
        hoy = timezone.localdate()
        self.cuota = CuotaMensual.objects.create(
            colonia=self.colonia, casa=self.casa, responsable=self.persona, mes=hoy.month, anio=hoy.year,
            monto_original=700, monto_pagado=200, saldo=500, estado="PARCIAL",
        )
        self.envios = self.ruta + "comprobantes/"
        self.datos = {"periodos": hoy.strftime("%Y-%m"), "monto": "300.25", "metodo_pago": "TRANSFERENCIA"}
        self.almacen = storage

    def test_subir_imagen_queda_pendiente_sin_cambiar_cuota(self):
        self.preparar_envio()
        meses = self.vecino.get(self.envios).json()["meses"]
        self.assertEqual(meses[0], {"periodo": self.datos["periodos"], "saldo_centavos": 50000})
        datos = {**self.datos, "archivo": foto_prueba(), "estado": "APROBADO", "colonia": self.otra.pk,
                 "comentario": "Prueba", "banco": "BAC", "numero_cuenta": "123456"}
        respuesta = self.vecino.post(self.envios, datos, format="multipart")
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        item = ComprobantePago.objects.get()
        self.assertEqual(item.estado, "PENDIENTE")
        self.assertEqual(item.casa, self.casa)
        self.assertEqual(item.colonia, self.colonia)
        self.assertEqual(item.enviado_por, self.residente)
        self.assertEqual(item.cuotas.get(), self.cuota)
        self.assertTrue(item.archivo.storage.exists(item.archivo.name))
        self.assertTrue(AuditLog.objects.filter(accion="ENVIO_COMPROBANTE", usuario=self.residente).exists())
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.saldo, 500)
        self.assertFalse(Pago.objects.exists())
        enviados = self.vecino.get(self.envios).json()["enviados"]
        self.assertEqual(enviados, [respuesta.json()])
        for dato in ("archivo", "numero_cuenta", "banco"):
            self.assertNotIn(dato, enviados[0])

    def test_comprobante_pdf_varios_meses(self):
        self.preparar_envio()
        hoy = timezone.localdate()
        siguiente = (hoy.replace(day=28) + timedelta(days=4)).replace(day=1)
        CuotaMensual.objects.create(colonia=self.colonia, casa=self.casa, responsable=self.persona,
                                   mes=siguiente.month, anio=siguiente.year, monto_original=700, saldo=700)
        datos = {**self.datos, "periodos": self.datos["periodos"] + siguiente.strftime(",%Y-%m"),
                 "monto": "550.00", "archivo": SimpleUploadedFile("abono.pdf", b"%PDF-1.4\n%%EOF")}
        respuesta = self.vecino.post(self.envios, datos, format="multipart")
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertEqual(ComprobantePago.objects.get().cuotas.count(), 2)

    def test_rechazar_envios_invalidos_y_ajenos(self):
        self.preparar_envio()
        ajena = f"/api/v1/casas/{self.otra_casa.pk}/comprobantes/"
        for cliente, ruta, estado in ((self.caseta, self.envios, 403), (self.vecino, ajena, 404)):
            self.assertEqual(cliente.post(ruta, {**self.datos, "archivo": foto_prueba()}).status_code, estado)
        for cambios in ({"monto": "501"}, {"periodos": "2021-07"}, {"archivo": None},
                        {"archivo": SimpleUploadedFile("falso.pdf", b"invalido")},
                        {"archivo": [foto_prueba(), foto_prueba()]}):
            datos = {**self.datos, "archivo": foto_prueba(), **cambios}
            if datos["archivo"] is None:
                del datos["archivo"]
            self.assertEqual(self.vecino.post(self.envios, datos, format="multipart").status_code, 400)
        self.assertFalse(ComprobantePago.objects.exists())
        self.assertEqual(CuotaMensual.objects.count(), 1)

    def test_fallo_transaccional_elimina_archivo(self):
        self.preparar_envio()
        with patch("facturacion.services.comprobantes.registrar_auditoria", side_effect=OSError):
            r = self.vecino.post(self.envios, {**self.datos, "archivo": foto_prueba()}, format="multipart")
        self.assertEqual(r.status_code, 500)
        self.assertFalse(ComprobantePago.objects.exists())
        from pathlib import Path
        self.assertFalse(any(p.is_file() for p in Path(self.almacen.location).rglob("*")))

    def enviar_abonos(self, meses, monto):
        return self.vecino.post(self.envios + "calendario/", {
            "abonos": json.dumps([{"periodo": periodo, "monto": importe} for periodo, importe in meses]),
            "monto": monto, "metodo_pago": "TRANSFERENCIA", "archivo": foto_prueba(),
        }, format="multipart")

    def test_calendario_y_aprobacion_de_meses_no_consecutivos_con_abono(self):
        self.preparar_envio()
        ruta = self.envios + "calendario/"
        hoy = timezone.localdate()
        actual = hoy.strftime("%Y-%m")
        futuro = f"{hoy.year + 1}-02"
        otro = f"{hoy.year + 1}-06"
        inicial = self.vecino.get(ruta).json()
        self.assertEqual(inicial["actual"], actual)
        self.assertEqual(len(inicial["meses"]), 36)
        self.assertEqual(inicial["meses"][0]["periodo"], f"{hoy.year - 1}-01")
        self.assertEqual(inicial["meses"][-1]["periodo"], f"{hoy.year + 1}-12")
        self.assertEqual(CuotaMensual.objects.count(), 1)
        self.assertEqual(self.caseta.get(ruta).status_code, 403)
        self.assertEqual(self.vecino.get(f"/api/v1/casas/{self.otra_casa.pk}/comprobantes/calendario/").status_code, 404)
        respuesta = self.enviar_abonos([(otro, "700"), (futuro, "300.35")], "1000.35")
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        pk = respuesta.json()["id"]
        def meses():
            return {m["periodo"]: m for m in self.vecino.get(ruta).json()["meses"]}
        self.assertEqual(meses()[futuro]["estado"], "EN_REVISION")
        self.assertEqual(self.enviar_abonos([(futuro, "3")], "3").status_code, 400)
        tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        UsuarioColonia.objects.create(usuario=tesorero, colonia=self.colonia)
        self.client.force_login(tesorero)
        self.assertContains(self.client.get(reverse("comprobantes_gestion")), "L 300.35")
        detalle = self.client.get(reverse("comprobante_revisar", args=[pk]))
        self.assertContains(detalle, "L 300.35")
        self.assertNotContains(detalle, 'name="mes"')
        aceptar = {"estado": "APROBADO", "comentario_revision": ""}
        revision = self.client.post(reverse("comprobante_revisar", args=[pk]), aceptar)
        self.assertRedirects(revision, reverse("comprobantes_gestion"), fetch_redirect_response=False)
        self.assertEqual(meses()[otro]["estado"], "PAGADA")
        self.assertEqual(meses()[futuro]["estado"], "PARCIAL")
        self.assertIsNone(meses()[futuro]["monto_centavos"])
        self.assertEqual(CuotaMensual.objects.get(anio=hoy.year + 1, mes=2).saldo, Decimal("399.65"))
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.saldo, 500)
        self.assertEqual(Pago.objects.count(), 1)
        cuenta = self.vecino.get(self.ruta + "cuenta/?vista=meses").json()
        self.assertIsNone(cuenta["saldo_total"])
        self.assertNotIn("399.65", str(cuenta))
        with self.assertRaises(ValidationError):
            revisar_comprobante(pk, aceptar, tesorero)
        self.assertEqual(self.enviar_abonos([(otro, "1")], "1").status_code, 400)
        exceso = self.enviar_abonos([(futuro, "400")], "400")
        self.assertEqual(exceso.status_code, 400)
        self.assertNotIn("399.65", str(exceso.content))
        segundo = self.enviar_abonos([(futuro, "399.65")], "399.65").json()["id"]
        with self.assertRaises(ValidationError):
            revisar_comprobante(segundo, {**aceptar, "anio": hoy.year, "mes": hoy.month}, tesorero)
        revisar_comprobante(segundo, aceptar, tesorero)
        self.assertEqual(meses()[futuro]["estado"], "PAGADA")
        self.assertEqual(Pago.objects.count(), 2)

    def test_abonos_invalidos_no_crean_cargos_y_saldos_cambiados_no_se_reparten(self):
        self.preparar_envio()
        anio = timezone.localdate().year
        mes = f"{anio - 1}-10"
        siguiente = f"{anio + 1}-05"
        for meses, monto in [
            ([], "1"), ([(mes, "1"), (mes, "1")], "2"), ([(mes, "1")], "2"),
            ([(mes, "1.234")], "1.23"), ([(mes, "0")], "0"), ([(mes, "701")], "701"),
            ([(f"{anio - 2}-12", "1")], "1"), ([(f"{anio + 2}-01", "1")], "1"),
        ]:
            self.assertEqual(self.enviar_abonos(meses, monto).status_code, 400, meses)
        self.assertEqual(CuotaMensual.objects.count(), 1)
        self.assertFalse(ComprobantePago.objects.exists())
        pk = self.enviar_abonos([(mes, "5"), (siguiente, "20")], "25").json()["id"]
        CuotaMensual.objects.filter(anio=anio + 1, mes=5).update(saldo=10, estado="PARCIAL")
        tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        with self.assertRaises(ValidationError):
            revisar_comprobante(pk, {"estado": "APROBADO", "comentario_revision": ""}, tesorero)
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(ComprobantePago.objects.get(pk=pk).estado, "PENDIENTE")
        revisar_comprobante(pk, {"estado": "RECHAZADO", "comentario_revision": "Revisar"}, tesorero)
        self.assertEqual(self.enviar_abonos([(mes, "2")], "2").status_code, 201)

    def test_dos_versiones_no_pueden_duplicar_un_abono_en_revision(self):
        self.preparar_envio()
        periodo = self.datos["periodos"]
        self.assertEqual(self.enviar_abonos([(periodo, "100")], "100").status_code, 201)
        legado = self.vecino.post(self.envios, {**self.datos, "archivo": foto_prueba()}, format="multipart")
        self.assertEqual(legado.status_code, 400)
        self.assertEqual(ComprobantePago.objects.count(), 1)
        self.assertFalse(Pago.objects.exists())

    def test_reasignacion_conserva_comprobante_y_no_traslada_pago_a_otro_residente(self):
        self.preparar_envio()
        anio = timezone.localdate().year
        pk = self.enviar_abonos([(f"{anio + 1}-01", "150")], "150").json()["id"]
        item = ComprobantePago.objects.get(pk=pk)
        original = item.cuotas.get()
        titular = Responsable.objects.create(nombre_completo="Nuevo titular")
        Casa.objects.filter(pk=self.casa.pk).update(responsable_actual=titular)
        tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        with self.assertRaises(ValidationError):
            revisar_comprobante(pk, {"estado": "APROBADO", "comentario_revision": ""}, tesorero)
        item.refresh_from_db()
        self.assertEqual(item.estado, "PENDIENTE")
        self.assertEqual(item.cuotas.get(), original)
        self.assertEqual(original.responsable, self.persona)
        self.assertFalse(Pago.objects.exists())
        self.assertTrue(item.archivo.storage.exists(item.archivo.name))

    def test_visita_sin_qr_privada_con_fotos_y_reintento(self):
        aislar_fotos(self)
        ruta = "/api/v1/guardia/visitas/manual/"
        self.assertEqual(self.vecino.get(ruta).status_code, 403)
        self.assertEqual(self.caseta.get(ruta).json(), [{"id": self.casa.pk, "codigo": self.casa.codigo}])
        destino = Casa.objects.create(colonia=self.colonia, codigo="B2")
        Vehiculo.objects.create(colonia=self.colonia, casa=self.casa, responsable=self.persona, placa="ABC123")
        datos = {"conductor": "Visita de prueba", "placa": "abc123", "personas": 2,
                 "operacion": str(uuid4()), "marca_modelo": "Auto", "color": "Azul", "casa_destino": destino.pk}
        def enviar(**cambios):
            return self.caseta.post(ruta, {**datos, "fotos": [foto_prueba(), foto_prueba()], **cambios},
                                    format="multipart")
        for cambio in [{"casa_destino": self.otra_casa.pk}, {"placa": ""}, {"conductor": ""},
                       {"fotos": []}, {"fotos": [foto_prueba() for _ in range(9)]},
                       {"fotos": [SimpleUploadedFile("falsa.jpg", b"no")] }]:
            self.assertEqual(enviar(**cambio).status_code, 400)
        self.assertFalse(RegistroVehicular.objects.exists())
        respuesta = enviar()
        self.assertEqual(respuesta.status_code, 200, respuesta.content)
        self.assertEqual(enviar().json(), respuesta.json())
        self.assertEqual(enviar(placa="OTRA").status_code, 409)
        registro = RegistroVehicular.objects.get()
        self.assertEqual(registro.tipo_acceso, "VISITANTE")
        self.assertEqual(registro.casa_destino, destino)
        self.assertEqual(registro.guardia_entrada, self.guardia)
        self.assertEqual(registro.manual.color, "Azul")
        self.assertEqual(registro.fotos.count(), 2)
        self.client.force_login(self.guardia)
        fotos_url = reverse("fotos_entrada", args=[registro.pk])
        self.assertContains(self.client.get(fotos_url), "Visita de prueba")
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(fotos_url).status_code, 404)
        self.assertFalse(Visita.objects.exists())
        self.assertFalse(RegistroAcceso.objects.exists())
        with patch.object(FotoEntrada, "save", side_effect=OSError):
            self.assertEqual(enviar(operacion=str(uuid4())).status_code, 500)
        self.assertEqual(EntradaManual.objects.count(), 1)
        self.assertEqual(FotoEntrada.objects.count(), 2)
        for foto in registro.fotos.all():
            self.assertTrue(foto.archivo.storage.exists(foto.archivo.name))

    def test_semilla_rechaza_base_ajena(self):
        with self.assertRaises(CommandError):
            call_command("demo_movil")

    @override_settings(API_MOVIL_ACTIVA=False)
    def test_ninguna_operacion_sin_habilitacion_explicita(self):
        self.assertEqual(self.vecino.get("/api/v1/csrf/").status_code, 404)
        self.assertEqual(self.vecino.get(self.ruta + "cuenta/").status_code, 404)
        self.assertEqual(self.vecino.post(self.ruta + "sos/", {"mensaje": "Prueba"}, format="json").status_code, 404)
        self.assertFalse(self.casa.alertas_sos.exists())
