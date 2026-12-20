import re
from datetime import timedelta
from smtplib import SMTPException
from unittest.mock import patch

from django.contrib.auth import BACKEND_SESSION_KEY, SESSION_KEY
from django.contrib.auth.hashers import check_password
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from residentes.models import Responsable

from .models import RecuperacionClave, User


@override_settings(
    DEFAULT_FROM_EMAIL="Residencial Segura <notificaciones@example.org>",
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class RestablecerClaveTests(TestCase):
    anterior = "Acceso-anterior-29"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.usuario = User.objects.create_user(
            "vecina-ficticia", email="vecina@example.org", password=self.anterior,
        )

    def solicitar(self, correo, cliente=None):
        with self.captureOnCommitCallbacks(execute=True):
            return (cliente or self.client).post(reverse("restablecer_password"), {"correo": correo})

    def clave_del_correo(self, usuario, destino=None):
        mensaje, = [mensaje for mensaje in mail.outbox if f"Usuario: {usuario.username}" in mensaje.body.splitlines()]
        self.assertEqual(mensaje.to, [destino or usuario.email])
        pendiente = RecuperacionClave.objects.get(usuario=usuario)
        clave, = re.findall(r"^Contraseña: ([a-hjkmnp-z2-9]{8})$", mensaje.body, flags=re.MULTILINE)
        self.assertNotEqual(pendiente.clave_hash, clave)
        self.assertTrue(check_password(clave, pendiente.clave_hash))
        return clave

    def ingresar(self, cliente, usuario, clave):
        cliente.post(reverse("login"), {"username": usuario.username, "password": clave})
        return cliente.session.get(SESSION_KEY) == str(usuario.pk)

    def test_restablecer_desde_login_conserva_el_acceso_hasta_usar_la_clave_recibida(self):
        self.assertContains(self.client.get(reverse("login")), reverse("restablecer_password"))
        previa = Client()
        self.assertTrue(self.ingresar(previa, self.usuario, self.anterior))
        self.assertEqual(previa.session[BACKEND_SESSION_KEY], "django.contrib.auth.backends.ModelBackend")
        respuesta = self.solicitar(" VECINA@EXAMPLE.ORG ")
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(self.client.get(respuesta.url).context["enviado"])
        nueva = self.clave_del_correo(self.usuario)
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.check_password(self.anterior))
        self.assertTrue(self.ingresar(Client(), self.usuario, self.anterior))
        self.assertTrue(previa.get(reverse("login")).wsgi_request.user.is_authenticated)
        self.assertTrue(self.ingresar(Client(), self.usuario, nueva))
        self.usuario.refresh_from_db()
        self.assertTrue(self.usuario.check_password(nueva))
        self.assertFalse(self.usuario.debe_cambiar_password)
        self.assertFalse(self.ingresar(Client(), self.usuario, self.anterior))
        self.assertFalse(previa.get(reverse("login")).wsgi_request.user.is_authenticated)

    def test_misma_confirmacion_y_solo_correos_de_cuentas_activas_y_utilizables(self):
        buena = self.solicitar(self.usuario.email)
        User.objects.create_user("sin-uso", email="sin-uso@example.org", password=None)
        User.objects.create_user("inactiva", email="inactiva@example.org", password=self.anterior, is_active=False)
        User.objects.create_user("alias@example.org", email="", password=self.anterior)
        for correo in ("sin-uso@example.org", "inactiva@example.org", "alias@example.org", "ausente@example.org"):
            with self.subTest(correo=correo):
                respuesta = self.solicitar(correo)
                self.assertEqual((respuesta.status_code, respuesta.url), (buena.status_code, buena.url))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(list(RecuperacionClave.objects.values_list("usuario_id", flat=True)), [self.usuario.pk])

    def test_segunda_solicitud_inmediata_conserva_la_primera_clave(self):
        self.solicitar(self.usuario.email)
        nueva = self.clave_del_correo(self.usuario)
        self.solicitar(self.usuario.email.upper(), cliente=Client())
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(self.ingresar(Client(), self.usuario, nueva))

    def test_caducidad_a_los_treinta_minutos_conserva_la_clave_anterior(self):
        self.solicitar(self.usuario.email)
        nueva = self.clave_del_correo(self.usuario)
        pendiente = RecuperacionClave.objects.get(usuario=self.usuario)
        self.assertAlmostEqual((pendiente.expira_en - pendiente.creada_en).total_seconds(), 1800, delta=2)
        RecuperacionClave.objects.filter(pk=pendiente.pk).update(
            creada_en=timezone.now() - timedelta(minutes=31), expira_en=timezone.now() - timedelta(minutes=1),
        )
        self.assertFalse(self.ingresar(Client(), self.usuario, nueva))
        self.assertTrue(self.ingresar(Client(), self.usuario, self.anterior))

    def test_cambiar_password_invalida_la_clave_recibida(self):
        self.solicitar(self.usuario.email)
        nueva = self.clave_del_correo(self.usuario)
        self.usuario.set_password("Cambio-del-perfil-82")
        self.usuario.save(update_fields=["password"])
        self.assertFalse(self.ingresar(Client(), self.usuario, nueva))
        self.assertTrue(self.ingresar(Client(), self.usuario, "Cambio-del-perfil-82"))

    def test_cambiar_correo_invalida_la_clave_recibida(self):
        self.solicitar(self.usuario.email)
        nueva = self.clave_del_correo(self.usuario)
        self.usuario.email = "actualizada@example.org"
        self.usuario.save(update_fields=["email"])
        self.assertFalse(self.ingresar(Client(), self.usuario, nueva))
        self.assertTrue(self.ingresar(Client(), self.usuario, self.anterior))

    def test_fallo_de_correo_conserva_la_contrasena(self):
        with patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=SMTPException("Prueba")):
            respuesta = self.solicitar(self.usuario.email)
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(self.client.get(respuesta.url).context["enviado"])
        self.assertFalse(mail.outbox)
        self.assertTrue(self.ingresar(Client(), self.usuario, self.anterior))

    def test_usuarios_que_comparten_correo_reciben_solo_sus_propias_claves(self):
        otra = User.objects.create_user("segunda-cuenta", email=self.usuario.email, password=self.anterior)
        self.solicitar(self.usuario.email)
        self.assertEqual(len(mail.outbox), 2)
        primera_clave = self.clave_del_correo(self.usuario)
        segunda_clave = self.clave_del_correo(otra)
        self.assertFalse(self.ingresar(Client(), otra, primera_clave))
        self.assertFalse(self.ingresar(Client(), self.usuario, segunda_clave))
        self.assertTrue(self.ingresar(Client(), self.usuario, primera_clave))
        self.assertTrue(self.ingresar(Client(), otra, segunda_clave))

    def test_residente_sin_correo_en_cuenta_usa_el_correo_de_su_ficha_activa(self):
        self.usuario.email = ""
        self.usuario.save(update_fields=["email"])
        ficha = Responsable.objects.create(usuario=self.usuario, nombre_completo="Vecina de prueba", correo="ficha@example.org")
        self.solicitar(ficha.correo.upper())
        nueva = self.clave_del_correo(self.usuario, destino=ficha.correo)
        self.assertTrue(self.ingresar(Client(), self.usuario, nueva))

    def test_cambio_de_correo_en_la_ficha_invalida_la_recuperacion_previa(self):
        self.usuario.email = ""
        self.usuario.save(update_fields=["email"])
        ficha = Responsable.objects.create(usuario=self.usuario, nombre_completo="Vecina de prueba", correo="previa@example.org")
        self.solicitar(ficha.correo)
        nueva = self.clave_del_correo(self.usuario, destino=ficha.correo)
        ficha.correo = "nueva@example.org"
        ficha.save(update_fields=["correo"])
        self.assertFalse(self.ingresar(Client(), self.usuario, nueva))
        self.assertTrue(self.ingresar(Client(), self.usuario, self.anterior))

    def test_correo_principal_prevalece_y_correo_de_ficha_no_recupera_cuenta_staff_o_inactiva(self):
        ficha = Responsable.objects.create(usuario=self.usuario, nombre_completo="Vecina de prueba", correo="ficha@example.org")
        staff = User.objects.create_user("staff-ficticio", password=self.anterior, email="", is_staff=True)
        Responsable.objects.create(usuario=staff, nombre_completo="Personal de prueba", correo="ficha-staff@example.org")
        inactiva = User.objects.create_user("ficha-inactiva", password=self.anterior, email="")
        Responsable.objects.create(usuario=inactiva, nombre_completo="Ficha inactiva", correo="inactiva@example.org", activo=False)
        for correo in (ficha.correo, "ficha-staff@example.org", "inactiva@example.org"):
            with self.subTest(correo=correo):
                respuesta = self.solicitar(correo)
                self.assertEqual(respuesta.status_code, 302)
                self.assertFalse(mail.outbox)
        self.solicitar(self.usuario.email)
        self.assertTrue(self.ingresar(Client(), self.usuario, self.clave_del_correo(self.usuario)))
