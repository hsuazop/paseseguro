"""Registro nativo. El alcance depende de la sesión y la residencial vigente."""
import time

from django.conf import settings
from django.db import transaction
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from comunidad.android import huella
from comunidad.models import SuscripcionPush

from .base import CSRF, VistaMovil, contexto


class Registro(serializers.Serializer):
    avisos_residente = serializers.BooleanField(default=False, help_text="Incluir ingresos y avisos del residente en Android.")
    instalacion = serializers.RegexField(r"^[A-Za-z0-9_-]{43}$", write_only=True)
    token = serializers.RegexField(r"^[A-Za-z0-9_.:-]{32,4096}$", write_only=True)


class EstadoAndroid(serializers.Serializer):
    activo = serializers.BooleanField()


def disponible():
    if settings.SETTINGS_MODULE != "myproject.settings_movil_local":
        return bool(settings.FCM_CREDENTIALS)
    try:
        return time.time() - (settings.DATOS_DEMO / "push.activo").stat().st_mtime < 45
    except OSError:
        return False


@method_decorator(sensitive_post_parameters(), name="dispatch")
class AndroidSOS(VistaMovil):
    @extend_schema(tags=["SOS"], request=Registro, responses=EstadoAndroid, parameters=[CSRF],
                   summary="Activar o renovar SOS y avisos de esta instalación Android")
    @transaction.atomic
    def post(self, request):
        colonia = contexto(request)
        datos = Registro(data=request.data)
        datos.is_valid(raise_exception=True)
        if not disponible():
            return Response({"detail": "El envío de notificaciones no está disponible."}, status=503)
        token = datos.validated_data["token"]
        identificador = huella("android:" + datos.validated_data["instalacion"])
        sesion = request.session.session_key
        avisos = request.user.rol == "RESIDENTE" and datos.validated_data["avisos_residente"]
        anteriores = SuscripcionPush.objects.filter(activa=True, datos__canal="android")
        anteriores.filter(datos__token=token).exclude(endpoint_hash=identificador).update(activa=False)
        anteriores.filter(session_key=sesion, datos__has_key="solo_sos").exclude(endpoint_hash=identificador).update(activa=False)
        SuscripcionPush.objects.update_or_create(endpoint_hash=identificador, defaults={
            "usuario": request.user, "session_key": sesion, "activa": True, "avisos_residente": avisos,
            "datos": {"canal": "android", "solo_sos": not avisos, "token": token, "residencial": colonia.pk},
        })
        return Response({"activo": True})

    @extend_schema(tags=["SOS"], parameters=[CSRF], responses={204: None},
                   summary="Desvincular notificaciones de esta sesión")
    def delete(self, request):
        SuscripcionPush.objects.filter(
            usuario=request.user, session_key=request.session.session_key, datos__canal="android", datos__has_key="solo_sos",
        ).update(activa=False)
        return Response(status=204)
