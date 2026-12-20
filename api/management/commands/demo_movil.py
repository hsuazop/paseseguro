"""Crear dos cuentas de prueba confinadas a la base SQLite de la app móvil."""
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from comunidad.models import Clasificado, Comunicado
from facturacion.models import CuotaMensual
from residentes.models import Responsable
from visitas.models import Visita


class Command(BaseCommand):
    help = "Preparar una muestra local de Residencial Segura sin enviar correos ni notificaciones."

    def handle(self, **options):
        esperado = settings.BASE_DIR / "tmp" / "movil" / "demo.sqlite3"
        if (settings.SETTINGS_MODULE != "myproject.settings_movil_local" or not settings.DEBUG
                or connection.vendor != "sqlite" or Path(connection.settings_dict["NAME"]).resolve() != esperado.resolve()):
            raise CommandError("Este comando solo funciona con myproject.settings_movil_local.")
        self.preparar()
        self.stdout.write("Demo local lista. Usuarios: residente.demo y guardia.demo. Clave local: PruebaLocal-26")

    @transaction.atomic
    def preparar(self):
        colonia, _ = Colonia.objects.get_or_create(nombre="Jardines del Valle")
        usuarios = []
        for rol, alias, nombre in [(User.Rol.RESIDENTE, "residente.demo", "Ana Martínez"),
                                     (User.Rol.GUARDIA, "guardia.demo", "Luis Cruz")]:
            u, creado = User.objects.get_or_create(username=alias, defaults={"rol": rol, "first_name": nombre})
            if creado:
                u.set_password("PruebaLocal-26")
                u.save(update_fields=["password"])
            usuarios.append(u)
        residente, guardia = usuarios
        UsuarioColonia.objects.get_or_create(colonia=colonia, usuario=guardia)
        responsable, _ = Responsable.objects.get_or_create(
            usuario=residente, defaults={"nombre_completo": residente.nombre_completo}
        )
        casa, _ = Casa.objects.get_or_create(colonia=colonia, codigo="B-12", defaults={
            "responsable_actual": responsable, "bloque": "B", "numero": "12",
        })
        hoy = timezone.localdate()
        CuotaMensual.objects.get_or_create(colonia=colonia, responsable=responsable, anio=hoy.year, mes=hoy.month,
                                         defaults={"casa": casa, "monto_original": 700, "saldo": 700})
        Comunicado.objects.get_or_create(colonia=colonia, titulo="Mantenimiento del acceso principal", defaults={
            "contenido": "El sábado, de 8 a 10 a. m., usá el portón norte para entrar y salir de la residencial.",
            "publicado_por": guardia,
        })
        Clasificado.objects.get_or_create(colonia=colonia, usuario=residente, titulo="Bicicleta de paseo", defaults={
            "descripcion": "En buen estado, con canasta y timbre. Anuncio de ejemplo para la demo.",
            "precio": "1800.00",
        })
        Visita.objects.get_or_create(casa=casa, creado_por=residente, nombre_visitante="Elena Rivera",
                                     fecha_inicio__date=hoy, defaults={
                                         "fecha_inicio": timezone.now(),
                                         "fecha_fin": timezone.now() + timedelta(hours=8),
                                     })
