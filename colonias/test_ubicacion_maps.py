from django.test import TestCase
from django.urls import reverse

from accounts.models import User, UsuarioColonia
from colonias.forms import ColoniaForm
from colonias.models import Colonia


class UbicacionMapsTests(TestCase):
    enlace_compartido = "https://maps.app.goo.gl/Abc123Xyz"
    enlace_punto = "https://www.google.com/maps/search/?api=1&query=14.0818,-87.2068"

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin-mapas", rol=User.Rol.ADMINISTRADOR)

    def setUp(self):
        self.client.force_login(self.admin)

    def test_alta_con_y_sin_referencia_de_ubicacion(self):
        alta = reverse("colonia_crear")
        formulario = self.client.get(alta)
        self.assertContains(formulario, 'name="google_maps_url"')
        self.assertFalse(formulario.context["form"].fields["google_maps_url"].required)
        for nombre, campo in (
            ("Sin punto de referencia", {}),
            ("Con enlace compartido", {"google_maps_url": self.enlace_compartido}),
            ("Con un punto en el mapa", {"google_maps_url": self.enlace_punto}),
        ):
            with self.subTest(nombre=nombre):
                respuesta = self.client.post(alta, {"nombre": nombre, "cuota_casa": "500", "activa": "on", **campo})
                self.assertEqual(respuesta.status_code, 302)
                creada = Colonia.objects.get(nombre=nombre)
                self.assertEqual(creada.google_maps_url, campo.get("google_maps_url", ""))

    def test_edicion_reemplaza_y_permite_quitar_el_enlace(self):
        colonia = Colonia.objects.create(nombre="Residencial asignada", google_maps_url=self.enlace_compartido)
        UsuarioColonia.objects.create(usuario=self.admin, colonia=colonia)
        editar = reverse("colonia_editar", args=[colonia.pk])
        self.assertContains(self.client.get(editar), self.enlace_compartido)
        datos = {"nombre": colonia.nombre, "cuota_casa": "500", "activa": "on"}
        anterior = self.client.post(editar, datos)
        self.assertEqual(anterior.status_code, 302)
        colonia.refresh_from_db()
        self.assertEqual(colonia.google_maps_url, self.enlace_compartido)
        for valor in (self.enlace_punto, ""):
            with self.subTest(valor=valor):
                self.assertRedirects(
                    self.client.post(editar, {**datos, "google_maps_url": valor}),
                    reverse("colonia_detalle", args=[colonia.pk]),
                )
                colonia.refresh_from_db()
                self.assertEqual(colonia.google_maps_url, valor)

    def test_validacion_de_enlaces_largos_cortos_y_hosts_ajenos(self):
        datos = {"nombre": "Residencial de prueba", "cuota_casa": "500"}
        for enlace in (
            self.enlace_compartido,
            self.enlace_punto,
            "https://goo.gl/maps/Abc123",
            "https://www.google.com/maps/place/Tegucigalpa/@14.1,-87.2,15z",
        ):
            with self.subTest(enlace=enlace):
                form = ColoniaForm(data={**datos, "google_maps_url": enlace})
                self.assertTrue(form.is_valid(), form.errors)
        for enlace in (
            "https://example.com/maps/place/Tegucigalpa",
            "https://maps.app.goo.gl.example.com/Abc123",
            "https://www.google.com@example.com/maps/place/Tegucigalpa",
            "https://www.google.com/url?q=https://example.com",
        ):
            with self.subTest(enlace=enlace):
                form = ColoniaForm(data={**datos, "google_maps_url": enlace})
                self.assertFalse(form.is_valid())
                self.assertIn("google_maps_url", form.errors)

    def test_cambiar_cuota_individual_conserva_la_ubicacion(self):
        superadmin = User.objects.create_superuser("super-mapas", password=None)
        self.client.force_login(superadmin)
        crear = self.client.post(reverse("super_crear"), {
            "nombre": "Residencial con ubicación", "cuota_casa": "500", "activa": "on",
            "google_maps_url": self.enlace_compartido,
        })
        self.assertEqual(crear.status_code, 302)
        colonia = Colonia.objects.get(nombre="Residencial con ubicación")
        configurar = reverse("super_editar", args=[colonia.pk])
        self.assertContains(self.client.get(configurar), self.enlace_compartido)
        cuota = self.client.post(reverse("super_cuota_vivienda", args=[colonia.pk, "casa"]), {"monto": "600"})
        self.assertEqual(cuota.status_code, 302)
        colonia.refresh_from_db()
        self.assertEqual(colonia.google_maps_url, self.enlace_compartido)
