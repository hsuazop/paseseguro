"""Avisos del portal. El proveedor recibe únicamente el identificador de entrega."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Case, When
from django.urls import reverse
from django.utils import timezone

from colonias.models import Casa
from facturacion.models import ComprobantePago, Pago
from reservas.models import Reserva
from .models import AlertaSOS, Comunicado, EntregaAviso, EntregaIngreso, EntregaSOS, SolicitudMensaje, SuscripcionPush
from .push import enviar, habilitada, vinculo
from .recordatorios import datos_recordatorio


Tipo = EntregaAviso.Tipo
DEMORA_PRUEBA = 10


def encolar_aviso(objeto, tipo):
    """Registrar en la misma transacción que el evento, sin acceder a la red."""
    subs = SuscripcionPush.objects.filter(
        activa=True, avisos_residente=True, usuario__is_active=True, usuario__rol="RESIDENTE",
    )
    version = objeto.updated_at
    if tipo == Tipo.SOS_ATENDIDO:
        colonia_id = objeto.colonia_id
        version = objeto.atendido_en
        subs = SuscripcionPush.objects.filter(
            usuario_id=objeto.usuario_id, activa=True, datos__canal="android",
            datos__has_key="solo_sos", datos__residencial=colonia_id,
        )
    elif tipo == Tipo.COMUNICADO:
        if not objeto.activo:
            return
        colonia_id = objeto.colonia_id
        subs = subs.filter(usuario__responsable__casas_actuales__colonia_id=colonia_id,
                           usuario__responsable__casas_actuales__activa=True).distinct()
        version = objeto.publicado_en
    else:
        colonia_id = objeto.casa.colonia_id
        if tipo in (Tipo.PAGO, Tipo.ANULACION, Tipo.RECHAZO):
            usuario_id = objeto.responsable.usuario_id
            if tipo == Tipo.RECHAZO:
                version = objeto.revisado_en
        else:
            usuario_id = objeto.usuario_id
        subs = subs.filter(usuario_id=usuario_id)
    entregas = [
        EntregaAviso(suscripcion=sub, tipo=tipo, objeto_id=objeto.pk, version=version,
                     colonia_id=colonia_id, vinculo=vinculo(sub), siguiente=max(timezone.now(), version))
        for sub in subs.only("id", "usuario_id", "session_key")
    ]
    EntregaAviso.objects.bulk_create(entregas, ignore_conflicts=True, batch_size=500)


def programar_prueba(sub, colonia):
    ahora = timezone.now()
    return EntregaAviso.objects.create(
        suscripcion=sub, colonia=colonia, tipo=Tipo.PRUEBA, objeto_id=sub.pk,
        version=ahora, vinculo=vinculo(sub), siguiente=ahora + timedelta(seconds=DEMORA_PRUEBA),
    )


def datos_vigentes(item):
    """Revalidar tanto al despachar como al recibir. Omitir eventos sustituidos."""
    sub = item.suscripcion
    prueba = item.tipo == Tipo.PRUEBA
    rol = sub.usuario.rol if prueba else "RESIDENTE"
    duracion = timedelta(minutes=2) if prueba else timedelta(hours=24)
    if (item.vinculo != vinculo(sub) or rol not in ("RESIDENTE", "GUARDIA")
            or item.creada < timezone.now() - duracion
            or not habilitada(sub, item.colonia_id, rol)):
        return None
    if prueba:
        return {"title": "Residencial Segura · Prueba", "body": "Este dispositivo recibió el aviso de prueba.",
                "url": "/", "prueba": True}
    if item.tipo == Tipo.SOS_ATENDIDO:
        alerta = AlertaSOS.objects.filter(
            pk=item.objeto_id, colonia_id=item.colonia_id, usuario_id=sub.usuario_id,
            casa__activa=True, casa__colonia_id=item.colonia_id, casa__responsable_actual__usuario_id=sub.usuario_id,
            casa__responsable_actual__activo=True, atendido_en=item.version,
            estado=AlertaSOS.Estado.ATENDIENDO,
        ).select_related("casa").first()
        if (not alerta or not sub.android or "solo_sos" not in sub.datos
                or sub.datos.get("residencial") != item.colonia_id
                or alerta.atendido_en < timezone.now() - timedelta(minutes=15)):
            return None
        return {"title": f"Seguridad en atención · Casa {alerta.casa.codigo}",
                "body": "El guardia confirmó que está atendiendo tu SOS.",
                "sos_id": alerta.pk, "casa_id": alerta.casa_id, "url": "/"}
    if not sub.avisos_residente:
        return None
    if item.tipo == Tipo.RECORDATORIO:
        return datos_recordatorio(item)

    casas = Casa.objects.filter(colonia_id=item.colonia_id, activa=True,
                                responsable_actual__usuario_id=sub.usuario_id, responsable_actual__activo=True)
    if item.tipo == Tipo.COMUNICADO:
        if not Comunicado.objects.filter(pk=item.objeto_id, colonia_id=item.colonia_id, activo=True,
                                         publicado_en=item.version, publicado_en__lte=timezone.now()).exists():
            return None
        casa_id = casas.order_by("pk").values_list("pk", flat=True).first()
        if casa_id:
            return {"title": "Nuevo comunicado", "body": "Tu residencial publicó un comunicado.",
                    "url": reverse("comunicados_lista", args=[casa_id])}
        return None

    filtros = {"pk": item.objeto_id, "casa__in": casas}
    if item.tipo in (Tipo.PAGO, Tipo.ANULACION, Tipo.RECHAZO):
        filtros.update(colonia_id=item.colonia_id, responsable__usuario_id=sub.usuario_id)
        if item.tipo == Tipo.RECHAZO:
            comprobante = ComprobantePago.objects.filter(
                **filtros, revisado_en=item.version, estado=ComprobantePago.Estado.RECHAZADO,
            ).first()
            if comprobante:
                return {"title": "Comprobante rechazado", "body": "Revisa la observación de tesorería.",
                        "url": reverse("comprobantes_residente", args=[comprobante.casa_id])}
        elif Pago.objects.filter(**filtros, anulado=item.tipo == Tipo.ANULACION).exists():
            return {"title": item.get_tipo_display(), "body": "Consulta el recibo en tu cuenta.",
                    "url": reverse("recibo_detalle", args=[item.objeto_id])}
    elif item.tipo == Tipo.SOLICITUD:
        solicitud = SolicitudMensaje.objects.filter(
            **filtros, colonia_id=item.colonia_id, usuario_id=sub.usuario_id, updated_at=item.version,
            respondido_en__isnull=False,
        ).first()
        if solicitud:
            return {"title": "Respuesta a tu solicitud", "body": "La administración respondió tu mensaje.",
                    "url": reverse("solicitudes_lista", args=[solicitud.casa_id])}
    elif item.tipo == Tipo.RESERVA:
        reserva = Reserva.objects.filter(
            **filtros, area__colonia_id=item.colonia_id, usuario_id=sub.usuario_id, updated_at=item.version,
            estado__in=(Reserva.Estado.APROBADA, Reserva.Estado.RECHAZADA),
        ).first()
        if reserva:
            return {"title": f"Reservación {reserva.get_estado_display().lower()}",
                    "body": "Consulta los detalles en tus reservaciones.",
                    "url": reverse("areas_lista", args=[reserva.casa_id])}
    return None


def procesar_avisos():
    pendientes = EntregaAviso.objects.filter(estado="PENDIENTE", siguiente__lte=timezone.now())
    procesadas = 0
    prioridad = Case(When(tipo=Tipo.SOS_ATENDIDO, then=-1), When(tipo=Tipo.RECORDATORIO, then=1), default=0)
    for pk in pendientes.order_by(prioridad, "siguiente", "pk").values_list("pk", flat=True)[:10]:
        # Ceder el siguiente envío al SOS o al ingreso que llegue durante el lote mensual.
        if any(modelo.objects.filter(estado="PENDIENTE", siguiente__lte=timezone.now()).exists()
               for modelo in (EntregaSOS, EntregaIngreso)):
            break
        with transaction.atomic():
            item = pendientes.select_for_update().select_related("suscripcion__usuario").filter(pk=pk).first()
            if not item:
                continue
            if datos_vigentes(item) is None:
                item.estado = "CANCELADA"
            else:
                urgente = item.tipo in (Tipo.PRUEBA, Tipo.SOS_ATENDIDO)
                enviar(item, {"tipo": "aviso", "id": item.pk}, ttl=60 if urgente else 3600,
                       urgencia="high" if urgente else "normal")
            item.save()
            procesadas += 1
    return procesadas
