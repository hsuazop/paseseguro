"""Pruebas de las operaciones de caseta que requieren bloqueo real de filas."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.files.storage import FileSystemStorage
from django.db import connections
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from accesos.test_uploads import foto_prueba
from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from comunidad.models import AlertaSOS
from comunidad.sos import cambiar_estado
from residentes.models import Responsable
from visitas.models import RegistroAcceso, Visita
from visitas.servicios import registrar_ingreso, visitas_permitidas


@skipUnlessDBFeature("has_select_for_update_of")
class CasetaConcurrenteTests(TransactionTestCase):
    def setUp(self):
        self.colonia = Colonia.objects.create(nombre="Prueba")
        self.usuario = User.objects.create_user("vecino")
        persona = Responsable.objects.create(usuario=self.usuario, nombre_completo="Residente")
        self.casa = Casa.objects.create(colonia=self.colonia, responsable_actual=persona, codigo="B-12")
        self.guardias = [User.objects.create_user(alias, rol="GUARDIA") for alias in ("uno", "dos")]
        for guardia in self.guardias:
            UsuarioColonia.objects.create(usuario=guardia, colonia=self.colonia)

    def competir(self, accion):
        listos = Barrier(2, timeout=10)

        def ejecutar(guardia):
            try:
                listos.wait()
                return accion(guardia) is not None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as equipo:
            self.assertCountEqual(list(equipo.map(ejecutar, self.guardias)), [True, False])

    def test_solo_un_guardia_toma_la_alerta(self):
        alerta = AlertaSOS.objects.create(
            usuario=self.usuario, casa=self.casa, colonia=self.colonia, mensaje="Simulación"
        )
        self.competir(lambda guardia: cambiar_estado(
            AlertaSOS.objects.filter(colonia=self.colonia), alerta.pk, guardia, "atender"
        ))
        alerta.refresh_from_db()
        self.assertIn(alerta.atendido_por, self.guardias)

    def test_solo_un_ingreso_con_el_ultimo_uso(self):
        carpeta = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(RegistroAcceso._meta.get_field("foto"), "storage", FileSystemStorage(carpeta)))
        visita = Visita.objects.create(
            creado_por=self.usuario, casa=self.casa, nombre_visitante="Prueba", max_usos=1,
            fecha_inicio=timezone.now() - timedelta(minutes=5), fecha_fin=timezone.now() + timedelta(hours=1),
        )
        self.competir(lambda guardia: registrar_ingreso(
            visitas_permitidas(guardia), visita.pk, guardia, foto_prueba(), uuid4()
        ))
        visita.refresh_from_db()
        self.assertEqual(visita.usos_actuales, 1)
        self.assertEqual(visita.accesos.count(), 1)
