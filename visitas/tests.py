from datetime import time, timedelta
from io import BytesIO

from PIL import Image

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from colonias.models import Casa, Colonia
from residentes.models import Responsable
from visitas.models import Visita
from visitas.tokens import crear_token_residente, leer_token_residente


class VisitasSeguridadTests(TestCase):
    def setUp(self):
        self.colonia = Colonia.objects.create(nombre="Colonia Prueba")
        self.usuario = User.objects.create_user(
            username="0801000000001",
            identidad="0801000000001",
            password="ClaveSegura2026!",
            rol=User.Rol.RESIDENTE,
        )
        self.responsable = Responsable.objects.create(
            nombre_completo="Residente Uno",
            identidad="0801000000001",
            usuario=self.usuario,
        )
        self.casa = Casa.objects.create(
            colonia=self.colonia,
            codigo="001",
            numero="1",
            responsable_actual=self.responsable,
        )
        otro_usuario = User.objects.create_user(
            username="0801000000002",
            identidad="0801000000002",
            password="ClaveSegura2026!",
            rol=User.Rol.RESIDENTE,
        )
        otro = Responsable.objects.create(
            nombre_completo="Residente Dos",
            identidad="0801000000002",
            usuario=otro_usuario,
        )
        self.otra_casa = Casa.objects.create(colonia=self.colonia, codigo="002", numero="2", responsable_actual=otro)

    def test_residente_no_puede_listar_visitas_de_otra_casa(self):
        self.client.force_login(self.usuario)
        response = self.client.get(reverse("visitas_lista", kwargs={"casa_id": self.otra_casa.pk}))
        self.assertEqual(response.status_code, 404)

    def test_crear_visita_la_asocia_a_casa_y_usuario(self):
        self.client.force_login(self.usuario)
        dia = timezone.localdate() + timedelta(days=1)
        url = reverse("visita_crear", kwargs={"casa_id": self.casa.pk})
        formulario = self.client.get(url)
        self.assertEqual(list(formulario.context["form"].fields),
                         ["tipo", "temporalidad", "nombre_visitante", "fecha_inicio", "max_usos"])
        self.assertContains(formulario, f'value="{timezone.localdate().isoformat()}"')
        response = self.client.post(
            url,
            {
                "tipo": Visita.Tipo.VISITA,
                "temporalidad": Visita.Temporalidad.UNICA,
                "nombre_visitante": "Carlos Visitante",
                "fecha_inicio": dia.isoformat(),
                "max_usos": 1,
            },
        )
        self.assertEqual(response.status_code, 302)
        visita = Visita.objects.get()
        self.assertEqual(visita.casa, self.casa)
        self.assertEqual(visita.creado_por, self.usuario)
        self.assertEqual(timezone.localtime(visita.fecha_inicio).date(), dia)
        self.assertEqual(timezone.localtime(visita.fecha_inicio).time(), time.min)
        self.assertEqual(timezone.localtime(visita.fecha_fin).date(), dia)
        self.assertEqual(timezone.localtime(visita.fecha_fin).time(), time.max)

    def test_varias_entradas_respeta_el_maximo_del_codigo(self):
        self.client.force_login(self.usuario)
        url = reverse("visita_crear", args=[self.casa.pk])
        datos = {"tipo": "SERVICIO", "nombre_visitante": "Proveedor", "fecha_inicio": timezone.localdate(),
                 "max_usos": 3}
        respuesta = self.client.post(url, {**datos, "temporalidad": "UNICA"})
        self.assertIn("max_usos", respuesta.context["form"].errors)
        self.assertFalse(Visita.objects.exists())
        self.assertEqual(self.client.post(url, {**datos, "temporalidad": "MULTIPLE"}).status_code, 302)
        visita = Visita.objects.get()
        self.assertEqual(visita.max_usos, 3)
        self.assertTrue(visita.vigente)

    def test_pase_para_compartir_incluye_la_tarjeta_y_el_estado_actual(self):
        visita = Visita.objects.create(
            casa=self.casa, creado_por=self.usuario, nombre_visitante="Visitante de prueba",
            fecha_inicio=timezone.now() - timedelta(minutes=5),
        )
        tarjeta = reverse("tarjeta_visita", args=[visita.token_publico])
        self.client.force_login(self.usuario)
        detalle = self.client.get(reverse("visita_detalle", args=[self.casa.pk, visita.pk]))
        self.assertContains(detalle, f'src="{tarjeta}"')
        self.assertContains(detalle, f'href="{tarjeta}"')
        respuesta = self.client.get(tarjeta)
        self.assertEqual(respuesta["Content-Type"], "image/png")
        with Image.open(BytesIO(respuesta.content)) as imagen:
            self.assertEqual(imagen.format, "PNG")
            self.assertGreater(imagen.height, imagen.width)
        visita.activa = False
        visita.save(update_fields=["activa"])
        cancelada = self.client.get(tarjeta)
        self.assertEqual(cancelada.status_code, 200)
        self.assertIn("no-store", cancelada["Cache-Control"])
        self.assertNotEqual(cancelada.content, respuesta.content)

    def test_token_residente_contiene_solo_ids_verificables(self):
        token = crear_token_residente(usuario_id=self.usuario.pk, casa_id=self.casa.pk, instante=30)
        payload = leer_token_residente(token)
        self.assertEqual(payload["u"], self.usuario.pk)
        self.assertEqual(payload["c"], self.casa.pk)

