import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from django.conf import settings
from django.http import JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.views.decorators.http import require_POST, require_GET
from django.views.decorators.cache import never_cache
from .sos import cambiar_estado
from django.utils import timezone
from django.urls import reverse
from accounts.permissions import roles_requeridos, colonias_permitidas
from .models import AlertaSOS, SuscripcionPush


def servicio_worker(request):
    worker = (Path(__file__).parent / 'service-worker.js').read_text(encoding='utf-8')
    pagina = (settings.BASE_DIR / 'templates' / 'recuperacion.html').read_text(encoding='utf-8')
    response = HttpResponse(worker.replace('/*PANTALLA_RECUPERACION*/ ""', json.dumps(pagina)), content_type='application/javascript')
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/'
    return response


@roles_requeridos('GUARDIA', 'RESIDENTE')
@never_cache
@require_GET
def configuracion(request):
    if request.GET.get("android") == "1":
        from .android import suscripciones
        return JsonResponse({"configured": bool(settings.FCM_CREDENTIALS), "activo": suscripciones(request).exists()})
    return JsonResponse({'publicKey': settings.WEBPUSH_PUBLIC_KEY, 'configured': bool(settings.WEBPUSH_PUBLIC_KEY and settings.WEBPUSH_PRIVATE_KEY and settings.WEBPUSH_SUBJECT)})


@roles_requeridos('GUARDIA', 'RESIDENTE')
@require_POST
def suscribir(request):
    if request.user.rol not in ('GUARDIA', 'RESIDENTE'):
        return JsonResponse({'error': 'Esta cuenta no recibe avisos en el dispositivo.'}, status=403)
    try:
        if len(request.body) > 5000: raise ValueError()
        data = json.loads(request.body)
        endpoint = data['endpoint']
        url = urlsplit(endpoint)
        host = url.hostname or ''
        allowed = host in ('fcm.googleapis.com', 'updates.push.services.mozilla.com', 'web.push.apple.com') or host.endswith('.notify.windows.com')
        if not allowed or url.scheme != 'https' or url.port not in (None, 443) or url.username or url.password or url.fragment or len(endpoint)>2048:
            raise ValueError()
        keys = {key: data['keys'][key] for key in ('p256dh', 'auth')}
        for key,size in (('p256dh',65), ('auth',16)):
            value = keys[key]
            decoded = base64.urlsafe_b64decode(value+'='*((-len(value))%4))
            if len(decoded) != size: raise ValueError()
        payload = {'endpoint': endpoint, 'keys': keys}
    except (ValueError, TypeError, KeyError, AttributeError):
        return JsonResponse({'error': 'Suscripción inválida.'}, status=400)
    from .android import suscripciones
    if suscripciones(request).exists():
        return JsonResponse({'error': 'Este dispositivo ya usa notificaciones de Android.'}, status=409)
    SuscripcionPush.objects.update_or_create(endpoint_hash=hashlib.sha256(endpoint.encode()).hexdigest(), defaults={'usuario':request.user, 'session_key':request.session.session_key, 'datos':payload, 'activa':True, 'avisos_residente':False})
    return JsonResponse({'ok': True})


@roles_requeridos('GUARDIA', 'RESIDENTE')
@require_POST
def desactivar(request):
    from .models import EnlaceAndroid
    EnlaceAndroid.objects.filter(session_key=request.session.session_key).delete()
    SuscripcionPush.objects.filter(usuario=request.user, session_key=request.session.session_key).update(activa=False)
    return JsonResponse({'ok':True})


@roles_requeridos('RESIDENTE')
@never_cache
@require_GET
def datos_ingreso(request, pk):
    from visitas.models import RegistroAcceso
    ingreso = get_object_or_404(
        RegistroAcceso.objects.select_related("visita"), pk=pk,
        visita__creado_por=request.user, datos_ingreso__usuario_residente_id=request.user.pk,
        visita__casa__responsable_actual__usuario=request.user, visita__casa__activa=True,
        visita__casa__colonia__in=colonias_permitidas(request.user),
    )
    hora = timezone.localtime(ingreso.created_at).strftime("%H:%M")
    return JsonResponse({
        "body": f'{ingreso.datos_ingreso["visitante"]} ingresó a las {hora}.',
        "url": reverse("visita_detalle", args=[ingreso.visita.casa_id, ingreso.visita_id]) + "#ingresos",
    })


@roles_requeridos('GUARDIA')
@require_POST
def probar(request):
    """Send only to the requesting device; never create a real emergency."""
    from pywebpush import webpush
    from .push import habilitada
    if not all((settings.WEBPUSH_PRIVATE_KEY, settings.WEBPUSH_PUBLIC_KEY, settings.WEBPUSH_SUBJECT)):
        return JsonResponse({'error': 'El servidor no tiene configurado el envío push.'}, status=503)
    try:
        if len(request.body) > 5000:
            raise ValueError()
        endpoint = json.loads(request.body)['endpoint']
        digest = hashlib.sha256(endpoint.encode()).hexdigest()
    except (ValueError, TypeError, KeyError, AttributeError):
        return JsonResponse({'error': 'Activa primero las notificaciones en este dispositivo.'}, status=400)
    sub = SuscripcionPush.objects.filter(endpoint_hash=digest, usuario=request.user,
                                        session_key=request.session.session_key, activa=True).first()
    colonia = colonias_permitidas(request.user).first()
    if not sub or not colonia or not habilitada(sub, colonia.pk):
        return JsonResponse({'error': 'Activa las notificaciones con una cuenta de guardia asignada a una residencial.'}, status=403)
    now = timezone.now().timestamp()
    if now - request.session.get('push_prueba_en', 0) < 30:
        return JsonResponse({'error': 'Espera 30 segundos antes de repetir la prueba.'}, status=429)
    request.session['push_prueba_en'] = now
    try:
        webpush(subscription_info=sub.datos, data=json.dumps({'tipo': 'prueba'}),
                vapid_private_key=settings.WEBPUSH_PRIVATE_KEY,
                vapid_claims={'sub': settings.WEBPUSH_SUBJECT}, ttl=60,
                headers={'Urgency': 'high'}, timeout=10)
    except Exception as exc:
        code = getattr(getattr(exc, 'response', None), 'status_code', None)
        if code in (404, 410):
            sub.activa = False
            sub.save(update_fields=['activa'])
        return JsonResponse({'error': 'No se pudo enviar la prueba. Desactiva y vuelve a activar las notificaciones e inténtalo nuevamente.'}, status=502)
    return JsonResponse({'ok': True, 'mensaje': 'Prueba aceptada por el proveedor. Comprueba que aparece el aviso y que vibra tu teléfono; esto no crea un SOS.'})


def alertas_usuario(user):
    return AlertaSOS.objects.filter(colonia__in=colonias_permitidas(user)).select_related('usuario','casa','colonia','atendido_por')


@roles_requeridos('GUARDIA')
@never_cache
@require_GET
def datos_alerta(request, pk):
    alerta = get_object_or_404(alertas_usuario(request.user), pk=pk)
    if alerta.estado != 'NUEVA': return JsonResponse({'active':False})
    return JsonResponse({'active':True,'id':alerta.pk,'title':f'SOS · Casa {alerta.casa.codigo}', 'body':f'{alerta.usuario.nombre_completo} · {alerta.colonia.nombre} · Casa {alerta.casa.codigo}', 'url':f'/guardia/sos/{alerta.pk}/'})


@roles_requeridos('GUARDIA')
@never_cache
@require_GET
def lista(request):
    alerts = alertas_usuario(request.user).exclude(estado='CERRADA')
    if request.GET.get('format') == 'json':
        return JsonResponse({'alertas':[{'id':a.pk,'nombre':a.usuario.nombre_completo,'casa':a.casa.codigo,'estado':a.estado} for a in alerts[:100]]})
    return render(request,'comunidad/sos_guardia.html',{'alertas':alerts[:100]})


@roles_requeridos('GUARDIA')
@never_cache
def detalle(request, pk):
    alerta = get_object_or_404(alertas_usuario(request.user), pk=pk)
    if request.method == 'POST':
        action = request.POST.get('accion')
        cambiar_estado(alertas_usuario(request.user), pk, request.user, action)
        return redirect('sos_guardia_detalle',pk=pk)
    return render(request,'comunidad/sos_guardia_detalle.html',{'alerta':alerta})
