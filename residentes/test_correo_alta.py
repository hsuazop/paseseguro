import re

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.utils.html import escape, strip_tags

from accounts.models import User
from colonias.models import Colonia
from residentes.services import enviar_credenciales_residente


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    DEFAULT_FROM_EMAIL="avisos@example.com",
)
class CorreoAltaResidenteTests(SimpleTestCase):
    enlace = "https://example.com/login/"
    clave = "p<r&8>q"
    aviso_correo = "Tu correo electrónico es tu usuario"

    def enviar(self, username, correo, *, rol=User.Rol.RESIDENTE, restablecida=False):
        usuario = User(username=username, email=correo, first_name="Ana <Sol>", rol=rol)
        colonia = Colonia(nombre="Residencial Pinos & Robles")
        self.assertTrue(enviar_credenciales_residente(usuario, self.clave, colonia, self.enlace, restablecida=restablecida))
        return mail.outbox[-1]

    def test_alta_con_correo_entrega_html_y_texto_con_los_datos_reales_de_acceso(self):
        mensaje = self.enviar("ana@example.com", "ana@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mensaje.subject, "Tu acceso a Pinos & Robles")
        self.assertEqual(mensaje.from_email, "avisos@example.com")
        self.assertEqual(mensaje.to, ["ana@example.com"])
        self.assertEqual(mensaje.content_subtype, "plain")
        self.assertEqual(len(mensaje.alternatives), 1)
        html, tipo = mensaje.alternatives[0]
        self.assertEqual(tipo, "text/html")
        for texto in (self.aviso_correo, "ana@example.com"):
            self.assertIn(texto, mensaje.body)
            self.assertIn(texto, strip_tags(html))
        self.assertIn("contraseña", strip_tags(html).casefold())
        for dato in ("ana@example.com", self.clave):
            valor = re.escape(escape(dato))
            self.assertRegex(html, rf'<strong\b[^>]*font-size:\s*24px\b[^>]*>\s*{valor}\s*</strong>')
        for texto in ("Ana <Sol>", "Residencial Pinos & Robles", self.clave):
            self.assertIn(texto, mensaje.body)
            self.assertIn(escape(texto), html)
            self.assertNotIn(texto, html)
        self.assertIn(self.enlace, mensaje.body)
        self.assertIn(f'href="{self.enlace}"', html)

    def test_una_direccion_de_contacto_distinta_no_se_presenta_como_usuario(self):
        indicacion = "Usa este correo electrónico como usuario"
        for username, es_correo in (("residente-123", False), ("otro-acceso@example.com", True)):
            with self.subTest(username=username):
                mensaje = self.enviar(username, "contacto@example.com")
                self.assertEqual(mensaje.to, ["contacto@example.com"])
                for texto in (mensaje.body, strip_tags(mensaje.alternatives[0].content)):
                    self.assertIn(username, texto)
                    self.assertNotIn(self.aviso_correo, texto)
                    self.assertEqual(indicacion in texto, es_correo)

    def test_los_restablecimientos_y_altas_de_operadores_conservan_su_mensaje(self):
        casos = (
            (User.Rol.RESIDENTE, True, "Tesorería generó una nueva contraseña", "Puedes cambiarla cuando quieras desde tu perfil."),
            (User.Rol.TESORERO, False, "Te has registrado exitosamente", "Cambia tu contraseña al primer ingreso."),
            (User.Rol.GUARDIA, True, "Superadministración generó una nueva contraseña", "Cambia tu contraseña al primer ingreso."),
        )
        for rol, restablecida, aviso, indicacion in casos:
            with self.subTest(rol=rol, restablecida=restablecida):
                mensaje = self.enviar("usuario@example.com", "usuario@example.com", rol=rol, restablecida=restablecida)
                self.assertFalse(mensaje.alternatives)
                self.assertIn(aviso, mensaje.body)
                self.assertIn(indicacion, mensaje.body)
                self.assertNotIn(self.aviso_correo, mensaje.body)
