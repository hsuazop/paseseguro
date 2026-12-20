from django.contrib.auth import SESSION_KEY, logout
from django.contrib.sessions.models import Session
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.utils import timezone
from django.utils.crypto import salted_hmac, constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from comunidad.models import SuscripcionPush


@require_safe
@never_cache
def pantalla(request):
    response = HttpResponse(status=204) if request.method == "HEAD" else render(request, "recuperacion.html")
    response["X-Residencial-Disponible"] = "1"
    return response


@never_cache
@require_http_methods(["GET", "POST"])
def sesion(request):
    usuario = request.user
    marca = salted_hmac("recuperacion.sesion", request.session.session_key or "").hexdigest()
    if request.method == "GET":
        return JsonResponse({"csrf": get_token(request), "sesion": marca})
    if not constant_time_compare(marca, request.POST.get("sesion", "")):
        return JsonResponse({"error": "La sesión cambió."}, status=409)
    if usuario.is_authenticated:
        with transaction.atomic():
            claves = []
            for registro in Session.objects.filter(expire_date__gt=timezone.now()).iterator(chunk_size=256):
                if registro.get_decoded().get(SESSION_KEY) == str(usuario.pk):
                    claves.append(registro.pk)
            Session.objects.filter(pk__in=claves).delete()
            SuscripcionPush.objects.filter(usuario=usuario, activa=True).update(activa=False)
            logout(request)
    return JsonResponse({"login": "/login/"})
