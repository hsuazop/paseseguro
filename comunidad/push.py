"""Cola de entregas FCM y Web Push vinculadas a una sesión."""
import json
import hashlib
from datetime import timedelta
from django.conf import settings
from django.contrib.sessions.models import Session
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from accounts.permissions import colonias_permitidas
from .models import SuscripcionPush, EntregaSOS, EntregaIngreso


def vinculo(sub):
    # Un mismo dispositivo puede pasar a otra cuenta o sesión.
    return hashlib.sha256(f"{sub.usuario_id}:{sub.session_key}".encode()).hexdigest()


def habilitada(sub, colonia_id, rol='GUARDIA'):
    user = sub.usuario
    if sub.datos and "solo_sos" in sub.datos and sub.datos.get("residencial") != colonia_id:
        return False
    if not sub.activa or not user.is_active or user.rol != rol or user.debe_cambiar_password:
        return False
    session = Session.objects.filter(session_key=sub.session_key, expire_date__gt=timezone.now()).first()
    data = session.get_decoded() if session else {}
    return (str(data.get('_auth_user_id')) == str(user.pk)
            and constant_time_compare(data.get('_auth_user_hash', ''), user.get_session_auth_hash())
            and colonias_permitidas(user).filter(pk=colonia_id).exists())


def encolar(alerta):
    suscripciones = SuscripcionPush.objects.filter(
        activa=True,
        usuario__rol='GUARDIA',
        usuario__is_active=True,
        usuario__asignaciones_colonia__colonia_id=alerta.colonia_id,
        usuario__asignaciones_colonia__activa=True,
    ).select_related('usuario')
    for sub in suscripciones:
        if habilitada(sub, alerta.colonia_id):
            EntregaSOS.objects.get_or_create(alerta=alerta, suscripcion=sub)


def encolar_ingreso(ingreso):
    suscripciones = SuscripcionPush.objects.filter(
        usuario_id=ingreso.visita.creado_por_id, usuario__rol="RESIDENTE", activa=True,
    ).exclude(datos__has_key="solo_sos", avisos_residente=False)
    EntregaIngreso.objects.bulk_create([
        EntregaIngreso(ingreso=ingreso, suscripcion_id=pk)
        for pk in suscripciones.values_list("pk", flat=True)
    ], ignore_conflicts=True)


def enviar(item, payload, *, ttl, urgencia):
    from .fcm import enviar_android, ErrorFCM
    sub = item.suscripcion
    item.intentos += 1
    try:
        if sub.android:
            enviar_android(item, ttl=ttl, urgencia=urgencia)
        else:
            from pywebpush import webpush
            webpush(subscription_info=sub.datos, data=json.dumps(payload),
                    vapid_private_key=settings.WEBPUSH_PRIVATE_KEY,
                    vapid_claims={'sub': settings.WEBPUSH_SUBJECT}, ttl=ttl,
                    headers={'Urgency': urgencia}, timeout=10)
        item.estado = 'ACEPTADA'  # Push provider accepted, not proof of device receipt.
        item.codigo_error = ''
    except Exception as exc:
        response = getattr(exc, 'response', None)
        status = getattr(response, 'status_code', None)
        item.codigo_error = exc.codigo if isinstance(exc, ErrorFCM) else str(status or type(exc).__name__)[:40]
        if (not sub.android and status in (404, 410)) or item.codigo_error == "UNREGISTERED":
            sub.activa = False
            sub.save(update_fields=['activa'])
        if not sub.activa or status in (400, 401, 403, 404, 410) or item.intentos >= 5:
            item.estado = 'FALLIDA'
        else:
            demora = max(60 if status == 429 else 0, min(120, 5*2**item.intentos))
            item.siguiente = timezone.now() + timedelta(seconds=demora)


def procesar_ingresos():
    procesadas = 0
    pendientes = EntregaIngreso.objects.filter(estado="PENDIENTE", siguiente__lte=timezone.now())
    for pk in pendientes.order_by("pk").values_list("pk", flat=True)[:5]:
        with transaction.atomic():
            item = pendientes.select_for_update().select_related(
                "suscripcion__usuario", "ingreso__visita__casa",
            ).filter(pk=pk).first()
            if not item:
                continue
            ingreso = item.ingreso
            visita = ingreso.visita
            sub = item.suscripcion
            if (sub.usuario_id != visita.creado_por_id or sub.usuario_id != (ingreso.datos_ingreso or {}).get("usuario_residente_id")
                    or not visita.casa.activa or not visita.casa.responsable_actual_id
                    or visita.casa.responsable_actual.usuario_id != sub.usuario_id
                    or ingreso.created_at < timezone.now() - timedelta(hours=24)
                    or not habilitada(sub, visita.casa.colonia_id, "RESIDENTE")):
                item.estado = "CANCELADA"
            else:
                enviar(item, {"tipo": "ingreso_visita", "ingreso": ingreso.pk}, ttl=3600,
                       urgencia="high" if sub.android else "normal")
            item.save()
            procesadas += 1
    return procesadas


def procesar_lote():
    from .avisos import procesar_avisos
    demo = settings.SETTINGS_MODULE == "myproject.settings_movil_local" and hasattr(settings, "FCM_ENVIO_DEMO")
    if not demo and not settings.FCM_CREDENTIALS and not all((settings.WEBPUSH_PRIVATE_KEY, settings.WEBPUSH_PUBLIC_KEY, settings.WEBPUSH_SUBJECT)):
        return 0
    processed = 0
    for pk in EntregaSOS.objects.filter(estado='PENDIENTE', siguiente__lte=timezone.now()).values_list('pk', flat=True)[:50]:
        # A row lock avoids duplicate sends with multiple workers. Network timeout is bounded.
        with transaction.atomic():
            item = EntregaSOS.objects.select_for_update().select_related('alerta', 'suscripcion__usuario').get(pk=pk)
            if item.estado != 'PENDIENTE' or item.siguiente > timezone.now():
                continue
            sub = item.suscripcion
            if item.alerta.estado != 'NUEVA' or item.alerta.created_at < timezone.now()-timedelta(minutes=15) or not habilitada(sub, item.alerta.colonia_id):
                item.estado = 'CANCELADA'
            else:
                enviar(item, {'alerta': item.alerta_id}, ttl=120, urgencia='high')
            item.save()
            processed += 1
    return processed + procesar_ingresos() + procesar_avisos()
