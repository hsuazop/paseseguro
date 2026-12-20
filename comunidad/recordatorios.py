"""Recordatorio mensual de comprobante para instalaciones Android."""
from collections import defaultdict
from datetime import datetime, time
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from facturacion.models import ComprobantePago, CuotaMensual
from .models import EntregaAviso, SuscripcionPush
from .push import vinculo


HONDURAS = ZoneInfo("America/Tegucigalpa")
HORA_ENVIO = time(9)


def fecha_envio():
    ahora = timezone.localtime(timezone=HONDURAS)
    if ahora.day != 30 or ahora.time() < HORA_ENVIO:
        return None
    return datetime.combine(ahora.date(), HORA_ENVIO, tzinfo=HONDURAS)


def cuotas_pendientes(fecha):
    return CuotaMensual.objects.filter(
        anio=fecha.year, mes=fecha.month, estado=CuotaMensual.Estado.PENDIENTE,
        saldo__gt=0, monto_pagado=0, comprobantes__isnull=True,
        responsable__activo=True, responsable__usuario__is_active=True,
        responsable__usuario__rol="RESIDENTE", colonia__activa=True, casa__activa=True,
        casa__colonia_id=F("colonia_id"), casa__responsable_actual_id=F("responsable_id"),
    )


def con_comprobante_sin_cuota(fecha, **filtros):
    # Las inscripciones antiguas guardaban meses solicitados sin enlazar la cuota.
    solicitudes = ComprobantePago.objects.filter(
        cuotas__isnull=True, **filtros,
    ).exclude(periodos_solicitados=[]).values_list("responsable_id", "colonia_id", "periodos_solicitados")
    return {
        (persona, colonia) for persona, colonia, periodos in solicitudes.iterator()
        if any(isinstance(p, dict) and str(p.get("anio")) == str(fecha.year)
               and str(p.get("mes")).zfill(2) == f"{fecha.month:02}" for p in periodos)
    }


def programar_recordatorios():
    fecha = fecha_envio()
    if not fecha or not settings.FCM_CREDENTIALS:
        return
    subs = defaultdict(list)
    for sub in SuscripcionPush.objects.filter(
        activa=True, avisos_residente=True, datos__canal="android",
        usuario__rol="RESIDENTE", usuario__is_active=True,
    ).only("pk", "usuario_id", "session_key").iterator():
        subs[sub.usuario_id].append(sub)
    if not subs:
        return
    previos = con_comprobante_sin_cuota(fecha)
    cuotas = cuotas_pendientes(fecha).filter(responsable__usuario_id__in=subs.keys())
    tipo = EntregaAviso.Tipo.RECORDATORIO
    existentes = set(EntregaAviso.objects.filter(tipo=tipo, version=fecha).values_list("objeto_id", "suscripcion_id"))
    lote = []
    for pk, persona, colonia, usuario in cuotas.values_list(
        "pk", "responsable_id", "colonia_id", "responsable__usuario_id",
    ).iterator():
        if (persona, colonia) in previos:
            continue
        for sub in subs[usuario]:
            if (pk, sub.pk) not in existentes:
                lote.append(EntregaAviso(suscripcion=sub, tipo=tipo, objeto_id=pk, colonia_id=colonia,
                                         version=fecha, siguiente=fecha, vinculo=vinculo(sub)))
                if len(lote) >= 500:
                    EntregaAviso.objects.bulk_create(lote, ignore_conflicts=True)
                    lote.clear()
    # La clave única de la entrega evita duplicados tras reinicios y ejecuciones concurrentes.
    EntregaAviso.objects.bulk_create(lote, ignore_conflicts=True)


def datos_recordatorio(item):
    fecha = fecha_envio()
    if not fecha or item.version != fecha or not item.suscripcion.android:
        return None
    cuota = cuotas_pendientes(fecha).filter(
        pk=item.objeto_id, colonia_id=item.colonia_id, responsable__usuario_id=item.suscripcion.usuario_id,
    ).first()
    if not cuota or con_comprobante_sin_cuota(
        fecha, responsable_id=cuota.responsable_id, colonia_id=cuota.colonia_id,
    ):
        return None
    return {
        "title": f"Comprobante de {cuota.get_mes_display().lower()}",
        "body": f"Te invitamos cordialmente a subir tu comprobante de pago de {cuota.get_mes_display().lower()} de {cuota.anio}.",
        "url": reverse("comprobante_enviar", args=[cuota.casa_id]),
    }
