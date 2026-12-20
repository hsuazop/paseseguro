from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.permissions import colonias_permitidas
from colonias.models import Casa, Colonia
from facturacion.models import Pago

from .cuotas import distribuir_pago_tesoreria
from .pagos import registrar_pago


@transaction.atomic
def registrar_efectivo(*, colonia, usuario, datos, permitir_atrasos=True):
    if not colonias_permitidas(usuario).filter(pk=colonia.pk, activa=True).exists():
        raise PermissionDenied
    # Serializa altas y generación del mismo período dentro de esta residencial.
    Colonia.objects.select_for_update().get(pk=colonia.pk)
    casa = Casa.objects.select_for_update().get(
        pk=datos["casa"].pk, colonia=colonia, activa=True,
    )
    responsable = casa.responsable_actual
    if not responsable or not responsable.activo:
        raise ValidationError("La casa debe tener un vecino activo asignado.")
    aplicaciones = distribuir_pago_tesoreria(casa, datos, usuario, permitir_atrasos=permitir_atrasos)
    return registrar_pago(
        casa=casa, responsable=responsable, usuario=usuario,
        fecha_pago=datos["fecha_pago"], monto_total=datos["monto_total"],
        metodo_pago=datos.get("metodo_pago", Pago.Metodo.EFECTIVO), referencia=datos.get("referencia", ""), observaciones=datos["observaciones"],
        aplicaciones=aplicaciones,
    )
