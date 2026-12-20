"""Control de ingreso con foto compartido entre el portal y la app móvil."""
import logging
import re

from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone

from accounts.permissions import colonias_permitidas
from comunidad.push import encolar_ingreso
from .enlaces import token_desde_url_visita
from .models import RegistroAcceso, Visita


def visitas_permitidas(usuario):
    return Visita.objects.filter(casa__colonia__in=colonias_permitidas(usuario)).select_related(
        "casa__colonia", "creado_por__responsable"
    )


def datos_de_visita(visita):
    persona = getattr(visita.creado_por, "responsable", None)
    return {
        "usuario_residente_id": visita.creado_por_id,
        "residente": persona.nombre_completo if persona else visita.creado_por.nombre_completo,
        "residencial": visita.casa.colonia.nombre,
        "casa": visita.casa.codigo,
        "visitante": visita.nombre_visitante,
        "tipo": visita.get_tipo_display(),
        "temporalidad": visita.get_temporalidad_display(),
        "fecha": timezone.localtime(visita.fecha_inicio).strftime("%d/%m/%Y"),
        "max_usos": visita.max_usos,
    }


def buscar_pase(request, codigo, visitas):
    if re.fullmatch(r"[0-9a-fA-F]{8}", codigo):
        return visitas.filter(clave_acceso=codigo.upper()).first()
    token = token_desde_url_visita(request, codigo)
    if token is not None:
        return visitas.filter(token_publico=token).first()
    return None


def registrar_ingreso(visitas, pk, guardia, foto, operacion):
    """Una sola entrada por operación. Revierte y limpia la foto si falla la transacción."""
    ingreso = None
    try:
        with transaction.atomic():
            visita = get_object_or_404(visitas.select_for_update(of=("self",)), pk=pk)
            anterior = visita.accesos.filter(operacion=operacion, registrado_por=guardia).first()
            if anterior:
                return anterior
            if not visita.vigente:
                return None
            ingreso = RegistroAcceso(
                visita=visita, registrado_por=guardia, foto=foto, operacion=operacion,
                datos_ingreso=datos_de_visita(visita),
            )
            ingreso.save()
            visita.usos_actuales += 1
            visita.save(update_fields=["usos_actuales", "updated_at"])
            encolar_ingreso(ingreso)
        return ingreso
    except (DatabaseError, OSError):
        if ingreso and ingreso.foto._committed:
            try:
                ingreso.foto.delete(save=False)
            except OSError:
                logging.getLogger(__name__).exception("No se pudo limpiar la foto del ingreso fallido")
        raise
