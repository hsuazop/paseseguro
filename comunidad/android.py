"""Vínculo de un solo uso entre la sesión Django y la instalación Android."""
import hashlib
import json
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from accounts.permissions import colonias_permitidas, roles_requeridos
from .avisos import datos_vigentes, programar_prueba, Tipo
from .fcm import TIPOS
from .models import EnlaceAndroid, SuscripcionPush
from .push import habilitada


def huella(valor):
    return hashlib.sha256(valor.encode()).hexdigest()


def dispositivo(request):
    credencial = request.headers.get("Authorization", "")
    if not re.fullmatch(r"Bearer [\w-]{43}", credencial, re.ASCII):
        raise Http404
    return huella("android:" + credencial[7:])


def suscripciones(request):
    return SuscripcionPush.objects.filter(usuario=request.user, session_key=request.session.session_key,
                                          activa=True, datos__canal="android")


@roles_requeridos("GUARDIA", "RESIDENTE")
@require_POST
@never_cache
def preparar(request):
    if not settings.FCM_CREDENTIALS:
        return JsonResponse({"error": "El envío para Android aún no está configurado."}, status=503)
    if request.user.rol not in ("GUARDIA", "RESIDENTE") or not colonias_permitidas(request.user).exists():
        return JsonResponse({"error": "Necesitas una residencial activa."}, status=403)
    ahora = timezone.now()
    codigo = secrets.token_urlsafe(32)
    EnlaceAndroid.objects.filter(vence__lt=ahora).delete()
    EnlaceAndroid.objects.update_or_create(
        session_key=request.session.session_key,
        defaults={"usuario": request.user, "huella": huella(codigo), "vence": ahora + timedelta(minutes=3)},
    )
    return JsonResponse({"codigo": codigo})


def leer_token(request):
    if request.content_type != "application/json" or len(request.body) > 5000:
        raise Http404
    try:
        datos = json.loads(request.body)
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{32,4096}", datos["token"]):
            raise Http404
        return datos
    except (ValueError, KeyError, TypeError):
        raise Http404


# Las dos operaciones nativas no aceptan cookies como autenticación. Requieren
# una clave aleatoria de la instalación y, en el alta, un código de un solo uso.
@csrf_exempt
@require_POST
@transaction.atomic
def vincular(request):
    identificador = dispositivo(request)
    datos = leer_token(request)
    codigo = datos.get("codigo")
    if not isinstance(codigo, str) or not settings.FCM_CREDENTIALS:
        raise Http404
    enlace = get_object_or_404(EnlaceAndroid.objects.select_for_update().select_related("usuario"),
                               huella=huella(codigo), vence__gt=timezone.now())
    usuario = enlace.usuario
    sub = SuscripcionPush(usuario=usuario, session_key=enlace.session_key)
    colonia = colonias_permitidas(usuario).first()
    if (usuario.rol not in ("GUARDIA", "RESIDENTE") or not colonia
            or not habilitada(sub, colonia.pk, usuario.rol)):
        raise Http404
    SuscripcionPush.objects.filter(usuario=usuario, session_key=sub.session_key, activa=True).update(activa=False)
    SuscripcionPush.objects.update_or_create(endpoint_hash=identificador, defaults={
        "usuario": usuario, "session_key": sub.session_key, "activa": True,
        "avisos_residente": usuario.rol == "RESIDENTE",
        "datos": {"canal": "android", "token": datos["token"]},
    })
    enlace.delete()
    return JsonResponse({"ok": True})


@csrf_exempt
@require_POST
@transaction.atomic
def renovar(request):
    token = leer_token(request)["token"]
    sub = SuscripcionPush.objects.select_for_update().filter(
        endpoint_hash=dispositivo(request), activa=True, datos__canal="android",
    ).first()
    if not sub:
        raise Http404
    sub.datos["token"] = token
    sub.save(update_fields=["datos", "actualizada"])
    return JsonResponse({"ok": True})


@roles_requeridos("GUARDIA", "RESIDENTE")
@require_POST
def probar(request):
    sub = suscripciones(request).first()
    colonia = colonias_permitidas(request.user).first()
    if not sub or not colonia or not habilitada(sub, colonia.pk, request.user.rol):
        return JsonResponse({"error": "Activa primero las notificaciones en este Android."}, status=403)
    if sub.entregaaviso_set.filter(tipo=Tipo.PRUEBA, creada__gt=timezone.now()-timedelta(seconds=30)).exists():
        return JsonResponse({"error": "Espera 30 segundos para repetir la prueba."}, status=429)
    programar_prueba(sub, colonia)
    return JsonResponse({"mensaje": "Bloquea la pantalla. En 10 segundos enviaremos un aviso solo a este teléfono."})


@never_cache
@require_GET
@transaction.atomic
def datos(request, tipo, pk):
    modelo = TIPOS.get(tipo)
    if not modelo:
        raise Http404
    # FCM puede despertar el teléfono antes del commit del trabajador.
    # Esperar su bloqueo antes de verificar el estado definitivo de la entrega.
    item = get_object_or_404(
        modelo.objects.select_for_update(of=("self",)).select_related("suscripcion__usuario"), pk=pk,
        suscripcion__endpoint_hash=dispositivo(request), suscripcion__datos__canal="android",
    )
    if item.estado != "ACEPTADA":
        raise Http404
    sub = item.suscripcion
    if tipo == "aviso":
        resultado = datos_vigentes(item)
        if not resultado:
            raise Http404
        if item.tipo == Tipo.PRUEBA:
            resultado["vibrar"] = sub.usuario.rol == "GUARDIA"
        return JsonResponse(resultado)
    if tipo == "sos":
        alerta = item.alerta
        if (alerta.estado != "NUEVA" or alerta.created_at < timezone.now()-timedelta(minutes=15)
                or alerta.casa.colonia_id != alerta.colonia_id
                or not habilitada(sub, alerta.colonia_id)):
            raise Http404
        return JsonResponse({"title": f"SOS · Casa {alerta.casa.codigo}",
                             "body": f"Un residente activó el SOS en {alerta.colonia.nombre}. Toca para atender la alerta.",
                             "sos_id": alerta.pk, "casa_id": alerta.casa_id,
                             "url": reverse("sos_guardia_detalle", args=[alerta.pk])})
    ingreso = item.ingreso
    visita = ingreso.visita
    if (ingreso.created_at < timezone.now()-timedelta(hours=24)
            or visita.creado_por_id != sub.usuario_id or not visita.casa.activa
            or (ingreso.datos_ingreso or {}).get("usuario_residente_id") != sub.usuario_id
            or not visita.casa.responsable_actual_id or visita.casa.responsable_actual.usuario_id != sub.usuario_id
            or not habilitada(sub, visita.casa.colonia_id, "RESIDENTE")):
        raise Http404
    visitante = " ".join((ingreso.datos_ingreso.get("visitante") or visita.nombre_visitante).split())
    hora = timezone.localtime(ingreso.created_at).strftime("%H:%M")
    return JsonResponse({"title": f"Ingreso de visita · {hora}",
                         "body": f"{visitante} ingresó a {visita.casa.colonia.nombre}. El guardia registró su entrada.",
                         "url": reverse("visita_detalle", args=[visita.casa_id, visita.pk]) + "#ingresos"})
