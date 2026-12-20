from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.core import mail
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from colonias.models import Casa, Colonia
from residentes.models import Responsable
from residentes.services import crear_usuario_residente


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AccesosResidentesTests(TestCase):
    def test_preferencia_y_telefono_compartido(self):
        def alta(**datos):
            persona = Responsable.objects.create(nombre_completo="Prueba", **datos)
            user, clave = crear_usuario_residente(persona)
            self.assertRegex(clave, r"\A[abcdefghjkmnpqrstuvwxyz23456789]{8}\Z")
            self.assertTrue(any(c.isalpha() for c in clave) and any(c.isdigit() for c in clave))
            self.assertTrue(user.check_password(clave))
            self.assertFalse(user.debe_cambiar_password)
            return user.username, persona.pk
        self.assertEqual(alta(correo="Ana@Example.COM", identidad="00081", telefono="9876-1234")[0], "ana@example.com")
        self.assertEqual(alta(identidad="00082", telefono="9876-1234")[0], "00082")
        self.assertEqual(alta(telefono="9876-1234")[0], "98761234")
        for campos in ({"telefono":"9876-1234"}, {}):
            nombre, pk = alta(**campos)
            self.assertEqual(nombre, f"residente-{pk}")

    def test_django_admin_envia_usuario_real(self):
        self.client.force_login(User.objects.create_superuser("admin-accesos"))
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse("admin:residentes_responsable_add"),{
                "nombre_completo":"Residente", "activo":"on", "etapa_sector":"1",
                "identidad":"54321", "correo":"Vecino@example.com", "_save":"Guardar",
            })
        self.assertEqual(respuesta.status_code,200)
        usuario=Responsable.objects.get().usuario
        self.assertEqual(usuario.username,"vecino@example.com")
        self.assertFalse(Casa.objects.exists())
        self.assertEqual(len(mail.outbox),1)
        self.assertIn("Usuario: vecino@example.com", mail.outbox[0].body)

    def test_django_admin_alta_con_direccion_parcial(self):
        colonia = Colonia.objects.create(nombre="La Paz")
        self.client.force_login(User.objects.create_superuser("admin-vivienda"))
        url = reverse("admin:residentes_responsable_add")
        formulario = self.client.get(url)
        for campo in ("calle", "avenida", "bloque", "numero"):
            self.assertContains(formulario, f'name="{campo}"')
        self.client.post(url, {
            "nombre_completo": "Ana López", "etapa_sector": "1", "activo": "on", "_save": "Guardar",
            "colonia": colonia.pk, "avenida": "Los Laureles", "numero": "004-B",
        })
        casa = Casa.objects.get(colonia=colonia)
        self.assertEqual(casa.responsable_actual.nombre_completo, "Ana López")
        self.assertEqual((casa.calle, casa.avenida, casa.bloque, casa.numero), ("", "Los Laureles", "", "004-B"))

    def test_migracion_libera_primer_ingreso_y_conserva_clave_y_cuentas_protegidas(self):
        clave = "m5p4r8qa"
        usuario = User.objects.create_user("cuenta-anterior", password=clave, debe_cambiar_password=True)
        vecino = Responsable.objects.create(nombre_completo="Cuenta anterior", usuario=usuario)
        colonia = Colonia.objects.create(nombre="Colonia de prueba")
        casa = Casa.objects.create(colonia=colonia, codigo="A1", responsable_actual=vecino)
        protegidos = [
            User.objects.create_user(rol.lower(), rol=rol, debe_cambiar_password=True)
            for rol in (User.Rol.GUARDIA, User.Rol.TESORERO, User.Rol.ADMINISTRADOR)
        ]
        protegidos.append(User.objects.create_user("staff", rol=User.Rol.RESIDENTE, is_staff=True, debe_cambiar_password=True))
        protegidos.append(User.objects.create_superuser("superusuario", debe_cambiar_password=True))
        con_grupo = User.objects.create_user("con-grupo", debe_cambiar_password=True)
        con_grupo.groups.add(Group.objects.create(name="Operadores"))
        con_permiso = User.objects.create_user("con-permiso", debe_cambiar_password=True)
        con_permiso.user_permissions.add(Permission.objects.get(content_type__app_label="accounts", codename="change_user"))
        protegidos.extend([con_grupo, con_permiso])
        hash_original = usuario.password
        migracion = import_module("accounts.migrations.0006_ingreso_directo_residentes").Migration
        migracion.operations[0].code(apps, connection.schema_editor())
        usuario.refresh_from_db()
        self.assertEqual(usuario.password, hash_original)
        self.assertFalse(usuario.debe_cambiar_password)
        for operador in protegidos:
            with self.subTest(usuario=operador.username):
                operador.refresh_from_db()
                self.assertTrue(operador.debe_cambiar_password)
                self.client.force_login(operador)
                self.assertRedirects(self.client.get(reverse("inicio")), reverse("cambiar_password_obligatorio"),
                                     fetch_redirect_response=False)
        self.client.logout()
        portal = self.client.post(reverse("login"), {"username": usuario.username, "password": clave}, follow=True)
        self.assertEqual(portal.request["PATH_INFO"], reverse("portal_residente", args=[casa.pk]))
        anterior = self.client.get(reverse("cambiar_password_obligatorio"), follow=True)
        self.assertEqual(anterior.request["PATH_INFO"], reverse("portal_residente", args=[casa.pk]))

    def test_residente_sin_correo_puede_cambiar_su_clave_desde_perfil(self):
        vecino = Responsable.objects.create(nombre_completo="Ana Sol", identidad="1234500")
        usuario, clave = crear_usuario_residente(vecino)
        colonia = Colonia.objects.create(nombre="Residencial de prueba")
        casa = Casa.objects.create(colonia=colonia, codigo="A1", responsable_actual=vecino)
        self.client.force_login(usuario)
        perfil = reverse("configurar_perfil", args=[casa.pk])
        nueva = "NuevaClaveDePrueba824!"
        self.assertRedirects(self.client.post(perfil, {
            "nombre": "Ana", "apellido": "Sol", "password_actual": clave, "password_nueva": nueva,
            "confirmar_password": nueva,
        }), perfil)
        usuario.refresh_from_db()
        self.assertTrue(usuario.check_password(nueva))
