from uuid import UUID, uuid4

from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import get_script_prefix, resolve, reverse, set_script_prefix
from django.utils import timezone

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from visitas.enlaces import token_desde_url_visita, url_qr_visita
from visitas.models import Visita


class EnlacesVisitaTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/", secure=True)

    def test_la_ruta_compacta_conserva_todos_los_bits(self):
        for token in (uuid4(), UUID(int=0), UUID(int=(1 << 128) - 1)):
            with self.subTest(token=token):
                ruta = reverse("visita_compacta", args=[token])
                self.assertRegex(ruta, r"^/V/[A-Z2-7]{26}$")
                self.assertEqual(reverse("visita_compacta", args=[str(token)]), ruta)
                self.assertEqual(resolve(ruta).kwargs["token"], token)
                enlace = url_qr_visita(self.request, token)
                self.assertEqual(enlace, "https://testserver" + ruta)
                self.assertEqual(token_desde_url_visita(self.request, enlace), token)

    def test_lector_admite_enlaces_anteriores_y_conserva_el_prefijo_de_montaje(self):
        prefijo = "/MiResidencial/"
        self.addCleanup(set_script_prefix, get_script_prefix())
        set_script_prefix(prefijo)
        token = uuid4()
        nuevo = url_qr_visita(self.request, token)
        self.assertIn(prefijo + "V/", nuevo)
        anterior = "http://testserver" + reverse("visita_publica", args=[token])
        for codigo in (nuevo, anterior, anterior.replace(str(token), str(token).upper())):
            self.assertEqual(token_desde_url_visita(self.request, codigo), token)
        for codigo in (nuevo.replace(prefijo, "/"), nuevo.replace("testserver", "otro.test"),
                       nuevo + "/", nuevo[:-1] + "B", nuevo.replace("https:", "ftp:")):
            self.assertIsNone(token_desde_url_visita(self.request, codigo))


class EscaneoVisitaCompactaTests(TestCase):
    def test_la_camara_externa_y_el_lector_respetan_la_residencial(self):
        colonia = Colonia.objects.create(nombre="Residencial del pase")
        otra = Colonia.objects.create(nombre="Otra residencial")
        residente = User.objects.create_user("residente-pase", rol=User.Rol.RESIDENTE)
        casa = Casa.objects.create(colonia=colonia, codigo="1")
        visita = Visita.objects.create(casa=casa, creado_por=residente, nombre_visitante="Visita de prueba",
                                       fecha_inicio=timezone.now())
        guardia = User.objects.create_user("guardia-pase", rol=User.Rol.GUARDIA)
        asignacion = UsuarioColonia.objects.create(usuario=guardia, colonia=colonia)
        ruta = reverse("visita_compacta", args=[visita.token_publico])
        lector = reverse("escanear_visita")
        formulario = reverse("visita_registrar_acceso", args=[visita.pk])

        self.assertContains(self.client.get(ruta), visita.nombre_visitante)
        self.client.force_login(guardia)
        self.assertRedirects(self.client.get(ruta), formulario, fetch_redirect_response=False)
        self.assertRedirects(self.client.post(lector, {"codigo": "https://testserver" + ruta}), formulario,
                             fetch_redirect_response=False)
        asignacion.colonia = otra
        asignacion.save(update_fields=["colonia"])
        self.assertEqual(self.client.get(ruta).status_code, 404)
        self.assertContains(self.client.post(lector, {"codigo": "https://testserver" + ruta}), "No se encontró")
