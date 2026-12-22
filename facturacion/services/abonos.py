"""Calendario y distribución explícita de comprobantes de la app."""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils import timezone

from facturacion.models import ComprobantePago, CuotaMensual
from .cuotas import importes_selector


def meses_en_revision(casa, *, solo_distribuidos=False):
    pendientes = ComprobantePago.objects.filter(
        colonia_id=casa.colonia_id, responsable_id=casa.responsable_actual_id,
        estado=ComprobantePago.Estado.PENDIENTE, pago__isnull=True,
    )
    if solo_distribuidos:
        pendientes = pendientes.filter(periodos_solicitados__0__monto__isnull=False)
    # Las inscripciones antiguas pueden no tener cuota vinculada todavía.
    meses = set(pendientes.filter(cuotas__isnull=False).values_list("cuotas__anio", "cuotas__mes"))
    for periodos in pendientes.filter(cuotas__isnull=True).values_list("periodos_solicitados", flat=True):
        meses.update((p["anio"], p["mes"]) for p in periodos)
    return meses


def calendario_residente(casa):
    """Solo lectura. El año de referencia y los vencimientos son de Honduras."""
    hoy = timezone.localdate()
    cuotas = CuotaMensual.objects.filter(
        colonia_id=casa.colonia_id, responsable_id=casa.responsable_actual_id,
        anio__range=(hoy.year - 1, hoy.year + 1),
    )
    tarifas = importes_selector(casa, cuotas, permitir_atrasos=True)["estimados"]
    existentes = {(c.anio, c.mes): c for c in cuotas}
    pendientes = meses_en_revision(casa)
    meses = []
    for anio in range(hoy.year - 1, hoy.year + 2):
        for mes in range(1, 13):
            periodo = (anio, mes)
            cuota = existentes.get(periodo)
            indice = anio * 12 + mes - 1
            importe = None
            if cuota and cuota.estado == CuotaMensual.Estado.ANULADA:
                estado = "ANULADA"
            elif cuota and (cuota.estado == CuotaMensual.Estado.PAGADA or cuota.saldo <= 0):
                estado = "PAGADA"
            elif periodo in pendientes:
                estado = "EN_REVISION"
            elif cuota and (cuota.estado == CuotaMensual.Estado.PARCIAL or cuota.monto_pagado > 0):
                # No sugerir el remanente, ni siquiera como valor inicial del campo.
                estado = "PARCIAL"
            elif cuota:
                importe = int(cuota.monto_original * 100)
                vencida = cuota.fecha_vencimiento < hoy if cuota.fecha_vencimiento else periodo < (hoy.year, hoy.month)
                estado = "VENCIDA" if vencida else "DISPONIBLE"
            else:
                # Una estimación no es una deuda. No generar 36 cargos al abrir la pantalla.
                importe = next((m for desde, m in reversed(tarifas) if desde <= indice), None)
                estado = "DISPONIBLE" if importe and importe > 0 else "SIN_TARIFA"
            meses.append({"periodo": f"{anio:04d}-{mes:02d}", "estado": estado, "monto_centavos": importe})
    return {"actual": hoy.strftime("%Y-%m"), "meses": meses}


def validar_seleccion(casa, seleccion, *, distribuido):
    anio = timezone.localdate().year
    if distribuido and (not seleccion or any(abs(a - anio) > 1 or not 1 <= m <= 12 for a, m in seleccion)):
        raise ValidationError("Elegí meses del año anterior, actual o siguiente.")
    # También impedir que un cliente anterior duplique un abono pendiente de la app nueva.
    if meses_en_revision(casa, solo_distribuidos=not distribuido).intersection(seleccion):
        raise ValidationError("Hay un comprobante en revisión para uno de esos meses. Revisá los envíos recientes.")


def aplicaciones_por_mes(cuotas, periodos, total):
    """Validar también al aprobar. Nunca redistribuir si cambió una cuota."""
    try:
        montos = {(p["anio"], p["mes"]): Decimal(p["monto"]) for p in periodos}
    except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
        raise ValidationError("La distribución del comprobante no es válida.") from exc
    if (not montos or len(montos) != len(periodos)
            or set(montos) != {(c.anio, c.mes) for c in cuotas}
            or any(not m.is_finite() or m <= 0 or m.as_tuple().exponent < -2 for m in montos.values())
            or sum(montos.values()) != total):
        raise ValidationError("Revisá los meses y la suma de los abonos del comprobante.")
    aplicaciones = []
    for cuota in cuotas:
        monto = montos[cuota.anio, cuota.mes]
        if monto > cuota.saldo or cuota.estado in (CuotaMensual.Estado.ANULADA, CuotaMensual.Estado.PAGADA):
            raise ValidationError(f"Revisá el monto de {cuota.periodo}. No se puede aplicar ese abono.")
        aplicaciones.append({"cuota_id": cuota.pk, "monto": monto})
    return aplicaciones
