"""Cambios de estado compartidos por la web y la API móvil."""
from django.db import transaction
from django.utils import timezone

from .models import AlertaSOS
from .avisos import encolar_aviso, Tipo
from .push import encolar


@transaction.atomic
def registrar_alerta(alerta):
    alerta.save()
    encolar(alerta)
    return alerta


@transaction.atomic
def cambiar_estado(alertas, pk, guardia, accion):
    """Bloquea solo la alerta visible. Nadie puede tomar o cerrar una alerta ajena."""
    alerta = alertas.select_for_update(of=("self",)).get(pk=pk)
    estado = AlertaSOS.Estado
    if accion == "atender" and alerta.estado == estado.NUEVA:
        alerta.estado = estado.ATENDIENDO
        alerta.atendido_por = guardia
        alerta.atendido_en = timezone.now()
        alerta.save(update_fields=["estado", "atendido_por", "atendido_en", "updated_at"])
        encolar_aviso(alerta, Tipo.SOS_ATENDIDO)
    elif (accion == "cerrar" and alerta.estado == estado.ATENDIENDO
          and (alerta.atendido_por_id == guardia.pk or guardia.is_superuser)):
        alerta.estado = estado.CERRADA
        alerta.save(update_fields=["estado", "updated_at"])
    else:
        return None
    return alerta
