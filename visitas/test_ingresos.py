from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
import base64
import json
from uuid import uuid4

from django.core.files.storage import FileSystemStorage
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accesos.test_uploads import foto_prueba
from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from residentes.models import Responsable
from visitas.models import RegistroAcceso, Visita
from comunidad.models import EntregaIngreso
from comunidad.push import procesar_lote


class IngresoQRTests(TestCase):
    def setUp(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(RegistroAcceso._meta.get_field("foto"), "storage", FileSystemStorage(location=carpeta)))
        self.colonia = Colonia.objects.create(nombre="Residencial A")
        self.otra = Colonia.objects.create(nombre="Residencial B")
        creador = User.objects.create_user("residente", rol="RESIDENTE")
        self.persona = Responsable.objects.create(nombre_completo="Residente que invitó", usuario=creador)
        otra_persona = Responsable.objects.create(nombre_completo="Ocupante posterior")
        casa = Casa.objects.create(colonia=self.colonia, codigo="A15", responsable_actual=otra_persona)
        self.visita = Visita.objects.create(casa=casa, creado_por=creador, nombre_visitante="Persona invitada",
                                            fecha_inicio=timezone.now()-timedelta(minutes=1), temporalidad="MULTIPLE", max_usos=2)
        self.guardia = self.usuario("guardia", "GUARDIA", self.colonia)
        self.tesorero = self.usuario("tesorero", "TESORERO", self.colonia)
        self.url = reverse("visita_registrar_acceso", args=[self.visita.pk])
        self.enlace = reverse("visita_publica", args=[self.visita.token_publico])
        self.lector = reverse("escanear_visita")

    def usuario(self, nombre, rol, colonia):
        usuario = User.objects.create_user(nombre, rol=rol)
        UsuarioColonia.objects.create(usuario=usuario, colonia=colonia)
        return usuario

    def test_qr_confirmacion_foto_y_consulta_del_tesorero(self):
        png = reverse("imagen_qr_visita", args=[self.visita.token_publico])
        self.assertContains(self.client.get(self.enlace), png)
        self.assertTrue(self.client.get(png).content.startswith(b"\x89PNG"))
        self.client.force_login(self.guardia)
        self.assertContains(self.client.get(reverse("dashboard_guardia")), self.lector)
        self.assertRedirects(self.client.get(self.enlace), self.url)
        self.assertRedirects(self.client.post(self.lector, {"codigo": "http://testserver"+self.enlace}), self.url)
        self.assertRedirects(self.client.post(self.lector, {"codigo": self.visita.clave_acceso}), self.url)
        form = self.client.get(self.url)
        self.assertContains(form, self.persona.nombre_completo)
        self.assertNotContains(form, "Ocupante posterior")
        op = form.context["form"]["operacion"].value()
        self.assertIn("foto", self.client.post(self.url, {"operacion": op}).context["form"].errors)
        for _ in range(2):
            self.assertEqual(self.client.post(self.url, {"operacion": op, "foto": foto_prueba()}).status_code, 302)
        ingreso = RegistroAcceso.objects.get()
        self.visita.refresh_from_db()
        self.assertEqual(self.visita.usos_actuales, 1)
        detalle = reverse("detalle_ingreso_visita", args=[ingreso.pk])
        foto = reverse("foto_ingreso_visita", args=[ingreso.pk])
        self.persona.nombre_completo = "Nombre actualizado"
        self.persona.save()
        self.client.force_login(self.tesorero)
        self.assertContains(self.client.get(reverse("historial_accesos"), {"tipo":"programadas","q":"invitó"}), detalle)
        datos = self.client.get(detalle)
        self.assertContains(datos, "Residente que invitó")
        self.assertContains(datos, foto)
        self.assertTrue(b"".join(self.client.get(foto).streaming_content).startswith(b"\xff\xd8"))
        self.assertEqual(self.client.get(self.lector).status_code, 403)
        for rol in ("GUARDIA", "TESORERO"):
            self.client.force_login(self.usuario(rol, rol, self.otra))
            self.assertEqual(self.client.get(detalle).status_code, 404)
            self.assertEqual(self.client.get(foto).status_code, 404)
        self.client.force_login(self.usuario("externo", "GUARDIA", self.otra))
        self.assertEqual(self.client.get(self.enlace).status_code, 404)
        self.assertContains(self.client.post(self.lector, {"codigo":self.visita.clave_acceso}), "No se encontró")

    def test_caducada_o_cancelada_no_guarda_la_foto(self):
        self.client.force_login(self.guardia)
        for campos in ({"activa":False}, {"activa":True, "fecha_inicio":timezone.now()-timedelta(days=5)}):
            Visita.objects.filter(pk=self.visita.pk).update(**campos)
            respuesta = self.client.post(self.url, {"operacion":uuid4(),"foto":foto_prueba()})
            self.assertContains(respuesta, "no está vigente")
        self.assertFalse(RegistroAcceso.objects.exists())

    @override_settings(WEBPUSH_PRIVATE_KEY="test", WEBPUSH_PUBLIC_KEY="test", WEBPUSH_SUBJECT="mailto:prueba@example.com")
    @patch("pywebpush.webpush")
    def test_aviso_solo_para_quien_invito_tras_confirmar_el_ingreso(self, enviar):
        residente = Client()
        residente.force_login(self.visita.creado_por)
        otro = User.objects.create_user("otro", rol="RESIDENTE")
        otro_cliente = Client()
        otro_cliente.force_login(otro)
        otra_persona = Responsable.objects.create(usuario=otro, nombre_completo="Otro vecino")
        Casa.objects.create(colonia=self.colonia, codigo="A16", responsable_actual=otra_persona)
        self.visita.casa.responsable_actual = self.persona
        self.visita.casa.save()
        keys = {k:base64.urlsafe_b64encode(b"x"*n).decode() for k,n in (("p256dh",65),("auth",16))}
        for cliente, dispositivo in ((residente, "creador"), (otro_cliente, "vecino")):
            r = cliente.post("/push/suscribir/", {"endpoint":"https://fcm.googleapis.com/"+dispositivo,
                                                 "keys":keys}, content_type="application/json")
            self.assertEqual(r.status_code, 200)
        self.client.force_login(self.guardia)
        operacion = uuid4()
        self.client.get(self.enlace)
        self.client.post(self.url, {"operacion":operacion})
        self.assertFalse(EntregaIngreso.objects.exists())
        for _ in range(2):
            self.client.post(self.url, {"operacion":operacion,"foto":foto_prueba()})
        entrega = EntregaIngreso.objects.get()
        self.assertEqual(entrega.suscripcion.usuario, self.visita.creado_por)
        procesar_lote()
        procesar_lote()
        enviar.assert_called_once()
        self.assertEqual(json.loads(enviar.call_args.kwargs["data"]), {"tipo":"ingreso_visita","ingreso":entrega.ingreso_id})
        aviso = reverse("aviso_ingreso_visita", args=[entrega.ingreso_id])
        datos = residente.get(aviso).json()
        self.assertIn("Persona invitada ingresó", datos["body"])
        self.assertContains(residente.get(datos["url"].split("#")[0]), "Ingresos registrados")
        self.assertContains(residente.get(reverse("portal_residente", args=[self.visita.casa_id])), "Persona invitada ingresó")
        self.assertEqual(otro_cliente.get(aviso).status_code, 404)
        self.client.post(self.url, {"operacion":uuid4(),"foto":foto_prueba()})
        residente.post("/logout/")
        procesar_lote()
        enviar.assert_called_once()
        self.assertEqual(EntregaIngreso.objects.filter(estado="CANCELADA").count(), 1)
