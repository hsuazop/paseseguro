from concurrent.futures import ThreadPoolExecutor
from smtplib import SMTPException
from threading import Barrier
from unittest.mock import patch

from django.core import mail
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.models import Colonia
from colonias.superadmin import AccesoOperadorForm
from core.models import AuditLog


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class AccesoEquipoTests(TestCase):
    acciones = ("super_editar_acceso", "super_clave_manual", "super_clave_correo")

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("super-equipo")
        cls.colonia = Colonia.objects.create(nombre="Residencial del equipo")
        cls.tesorero = User.objects.create_user(
            "tesorero-equipo", email="tesoreria@example.com", rol=User.Rol.TESORERO, password="Clave-anterior-831"
        )
        cls.guardia = User.objects.create_user(
            "guardia-equipo", email="guardia@example.com", rol=User.Rol.GUARDIA, password="Clave-anterior-609"
        )
        for usuario in (cls.tesorero, cls.guardia):
            UsuarioColonia.objects.create(usuario=usuario, colonia=cls.colonia)

    def setUp(self):
        self.client.force_login(self.admin)

    def ruta(self, accion, usuario, colonia=None):
        return reverse(accion, args=[(colonia or self.colonia).pk, usuario.pk])

    def test_ficha_ofrece_las_tres_acciones_a_ambos_roles(self):
        ficha = self.client.get(reverse("super_detalle", args=[self.colonia.pk]))
        for usuario in (self.tesorero, self.guardia):
            for accion in self.acciones:
                with self.subTest(usuario=usuario.username, accion=accion):
                    self.assertContains(ficha, self.ruta(accion, usuario))

    def test_editar_usuario_y_correo_conserva_clave_y_asignacion(self):
        ruta = self.ruta("super_editar_acceso", self.guardia)
        self.assertContains(self.client.get(ruta), self.guardia.email)
        respuesta = self.client.post(ruta, {"username": "guardia-nuevo", "email": "turno@example.com"})
        self.assertRedirects(respuesta, reverse("super_detalle", args=[self.colonia.pk]))
        self.guardia.refresh_from_db()
        self.assertEqual(self.guardia.username, "guardia-nuevo")
        self.assertEqual(self.guardia.email, "turno@example.com")
        self.assertEqual(self.guardia.rol, User.Rol.GUARDIA)
        self.assertEqual(self.guardia.asignaciones_colonia.get().colonia, self.colonia)
        self.assertTrue(self.guardia.check_password("Clave-anterior-609"))
        self.assertFalse(self.guardia.debe_cambiar_password)
        self.assertFalse(mail.outbox)

    def test_editar_rechaza_usuario_y_correo_duplicados(self):
        ruta = self.ruta("super_editar_acceso", self.guardia)
        for datos, campo in (
            ({"username": self.tesorero.username, "email": self.guardia.email}, "username"),
            ({"username": self.guardia.username, "email": self.tesorero.email.upper()}, "email"),
        ):
            with self.subTest(campo=campo):
                respuesta = self.client.post(ruta, datos)
                self.assertEqual(respuesta.status_code, 200)
                self.assertIn(campo, respuesta.context["form"].errors)
        self.guardia.refresh_from_db()
        self.assertEqual(self.guardia.username, "guardia-equipo")
        self.assertEqual(self.guardia.email, "guardia@example.com")

    def test_clave_manual_valida_confirmacion_y_robustez_antes_de_cambiar(self):
        ruta = self.ruta("super_clave_manual", self.tesorero)
        clave = "Brisa-Lunar-406!"
        self.assertEqual(self.client.get(ruta).status_code, 200)
        for primera, segunda in ((clave, "Otra-clave-440"), ("x", "x")):
            with self.subTest(segunda=segunda):
                respuesta = self.client.post(ruta, {"new_password1": primera, "new_password2": segunda})
                self.assertEqual(respuesta.status_code, 200)
                self.assertTrue(respuesta.context["form"].errors)
                self.tesorero.refresh_from_db()
                self.assertTrue(self.tesorero.check_password("Clave-anterior-831"))
                self.assertFalse(self.tesorero.debe_cambiar_password)
        respuesta = self.client.post(ruta, {"new_password1": clave, "new_password2": clave})
        self.assertRedirects(respuesta, reverse("super_detalle", args=[self.colonia.pk]))
        self.tesorero.refresh_from_db()
        self.assertTrue(self.tesorero.check_password(clave))
        self.assertTrue(self.tesorero.debe_cambiar_password)
        self.assertFalse(mail.outbox)
        auditorias = AuditLog.objects.filter(usuario=self.admin, object_id=str(self.tesorero.pk))
        self.assertTrue(auditorias.exists())
        self.assertNotIn(clave, str(list(auditorias.values())))

    def test_restablecer_por_correo_envia_al_correo_editado_y_exige_cambio(self):
        self.client.post(self.ruta("super_editar_acceso", self.guardia), {
            "username": self.guardia.username, "email": "turno@example.com",
        })
        ruta = self.ruta("super_clave_correo", self.guardia)
        self.assertEqual(self.client.get(ruta).status_code, 405)
        self.assertFalse(mail.outbox)
        respuesta = self.client.post(ruta, {"correo_confirmado": "turno@example.com"})
        self.assertRedirects(respuesta, reverse("super_detalle", args=[self.colonia.pk]))
        self.assertEqual(len(mail.outbox), 1)
        aviso = mail.outbox[0]
        self.assertEqual(aviso.to, ["turno@example.com"])
        self.assertIn(self.guardia.username, aviso.body)
        linea_clave = next(linea for linea in aviso.body.splitlines() if linea.startswith("Contraseña temporal: "))
        clave = linea_clave.removeprefix("Contraseña temporal: ")
        self.guardia.refresh_from_db()
        self.assertTrue(self.guardia.check_password(clave))
        self.assertTrue(self.guardia.debe_cambiar_password)
        self.assertNotContains(self.client.get(reverse("super_detalle", args=[self.colonia.pk])), clave)

    def test_fallo_de_correo_conserva_el_acceso_vigente(self):
        ruta = self.ruta("super_clave_correo", self.guardia)
        with patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=SMTPException("sin servicio")):
            respuesta = self.client.post(ruta, {"correo_confirmado": self.guardia.email}, follow=True)
        self.assertEqual(respuesta.status_code, 200)
        self.guardia.refresh_from_db()
        self.assertTrue(self.guardia.check_password("Clave-anterior-609"))
        self.assertFalse(self.guardia.debe_cambiar_password)
        self.assertFalse(mail.outbox)

    def test_correo_cambiado_desde_que_se_abrio_la_ficha_requiere_confirmar_de_nuevo(self):
        ruta = self.ruta("super_clave_correo", self.guardia)
        self.assertContains(self.client.get(reverse("super_detalle", args=[self.colonia.pk])),
                            f'name="correo_confirmado" value="{self.guardia.email}"')
        User.objects.filter(pk=self.guardia.pk).update(email="otro-turno@example.com")
        respuesta = self.client.post(ruta, {"correo_confirmado": self.guardia.email})
        self.assertRedirects(respuesta, reverse("super_detalle", args=[self.colonia.pk]))
        self.guardia.refresh_from_db()
        self.assertEqual(self.guardia.email, "otro-turno@example.com")
        self.assertTrue(self.guardia.check_password("Clave-anterior-609"))
        self.assertFalse(self.guardia.debe_cambiar_password)
        self.assertFalse(mail.outbox)

    def test_solo_superadministracion_puede_gestionar_accesos(self):
        self.client.force_login(self.tesorero)
        for accion in self.acciones:
            with self.subTest(accion=accion):
                self.assertEqual(self.client.post(self.ruta(accion, self.guardia)).status_code, 403)
        self.assertFalse(mail.outbox)

    def test_cuenta_debe_ser_operativa_y_tener_asignacion_activa_en_la_residencial(self):
        otra = Colonia.objects.create(nombre="Otra residencial")
        UsuarioColonia.objects.create(colonia=otra, usuario=self.tesorero)
        residente = User.objects.create_user("vecino")
        staff = User.objects.create_user("guardia-staff", rol=User.Rol.GUARDIA, is_staff=True)
        for usuario in (residente, staff, self.admin):
            UsuarioColonia.objects.create(colonia=self.colonia, usuario=usuario)
        UsuarioColonia.objects.filter(usuario=self.tesorero, colonia=self.colonia).update(activa=False)
        objetivos = (
            (self.guardia, otra), (self.tesorero, self.colonia), (staff, self.colonia),
            (residente, self.colonia), (self.admin, self.colonia),
        )
        for usuario, colonia in objetivos:
            for accion in self.acciones:
                with self.subTest(usuario=usuario.username, colonia=colonia.pk, accion=accion):
                    self.assertEqual(self.client.post(self.ruta(accion, usuario, colonia)).status_code, 404)
        self.assertFalse(mail.outbox)


class EdicionesSimultaneasTests(TransactionTestCase):
    def test_dos_residenciales_no_pueden_asignar_el_mismo_correo(self):
        if connection.vendor != "postgresql":
            self.skipTest("La serialización de identificadores simultáneos usa PostgreSQL.")
        solicitudes = []
        correo = "turno-compartido@example.com"
        for nombre in ("Norte", "Sur"):
            colonia = Colonia.objects.create(nombre=nombre)
            admin = User.objects.create_superuser("super-" + nombre)
            guardia = User.objects.create_user("guardia-" + nombre, rol=User.Rol.GUARDIA,
                                              email=nombre.lower() + "@example.com")
            UsuarioColonia.objects.create(usuario=guardia, colonia=colonia)
            cliente = Client()
            cliente.force_login(admin)
            ruta = reverse("super_editar_acceso", args=[colonia.pk, guardia.pk])
            solicitudes.append((cliente, ruta, guardia.username))

        inicio_validacion = Barrier(2, timeout=15)
        validar_formulario = AccesoOperadorForm.clean

        def validar_simultaneamente(form):
            # Ambas vistas deben haber abierto sus transacciones antes de comprobar el correo.
            inicio_validacion.wait()
            return validar_formulario(form)

        def enviar(solicitud):
            cliente, ruta, username = solicitud
            try:
                return cliente.post(ruta, {"username": username, "email": correo})
            finally:
                connections.close_all()

        with patch.object(AccesoOperadorForm, "clean", validar_simultaneamente):
            with ThreadPoolExecutor(max_workers=2) as ejecutor:
                respuestas = list(ejecutor.map(enviar, solicitudes))
        self.assertCountEqual([respuesta.status_code for respuesta in respuestas], [302, 200])
        rechazada = next(respuesta for respuesta in respuestas if respuesta.status_code == 200)
        self.assertContains(rechazada, "Ya está registrado en otra cuenta.")
        self.assertEqual(User.objects.filter(email__iexact=correo).count(), 1)
