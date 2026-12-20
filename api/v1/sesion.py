from django.conf import settings
from django.contrib.auth import login, logout
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters
from django.utils.decorators import method_decorator
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from accounts.forms import LoginForm
from accounts.models import User
from colonias.models import Casa, Colonia
from .base import CSRF, ErrorDetalle, VistaMovil, contexto


class Credenciales(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(trim_whitespace=False, write_only=True, max_length=4096)


class Residencial(serializers.ModelSerializer):
    class Meta:
        model = Colonia
        fields = ("id", "nombre")


class Vivienda(serializers.ModelSerializer):
    class Meta:
        model = Casa
        fields = ("id", "codigo", "bloque", "numero")


class Perfil(serializers.Serializer):
    nombre = serializers.CharField()
    rol = serializers.ChoiceField(choices=[User.Rol.RESIDENTE, User.Rol.GUARDIA])
    residencial = Residencial()
    casas = Vivienda(many=True)
    hoy = serializers.DateField(help_text="Fecha del servidor en Honduras.")


class TokenCSRF(serializers.Serializer):
    csrf = serializers.CharField()
    demo_local = serializers.BooleanField(help_text="Solo es verdadero con la configuración de pruebas móviles.")


def perfil(request):
    residencial = contexto(request)
    usuario = request.user
    casas = []
    if usuario.rol == User.Rol.RESIDENTE:
        casas = residencial.casas.filter(activa=True, responsable_actual__usuario=usuario).order_by("codigo")
    return Perfil({
        "nombre": usuario.nombre_completo, "rol": usuario.rol, "residencial": residencial,
        "casas": casas, "hoy": timezone.localdate(),
    }).data


class Csrf(VistaMovil):
    permission_classes = [AllowAny]

    @extend_schema(tags=["Sesión"], responses=TokenCSRF, summary="Obtener cookie y token CSRF")
    def get(self, request):
        return Response({
            "csrf": get_token(request._request),
            "demo_local": settings.DEBUG and settings.SETTINGS_MODULE == "myproject.settings_movil_local",
        })


@method_decorator(sensitive_post_parameters("password"), name="dispatch")
class IniciarSesion(VistaMovil):
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "acceso_movil"

    @extend_schema(
        tags=["Sesión"], request=Credenciales, parameters=[CSRF],
        responses={200: Perfil, 401: ErrorDetalle, 403: ErrorDetalle, 429: ErrorDetalle},
        summary="Iniciar sesión y rotar el token CSRF",
    )
    def post(self, request):
        # DRF solo valida automáticamente CSRF en peticiones ya autenticadas.
        SessionAuthentication().enforce_csrf(request)
        datos = Credenciales(data=request.data)
        datos.is_valid(raise_exception=True)
        form = LoginForm(request=request._request, data=datos.validated_data)
        if not form.is_valid():
            raise AuthenticationFailed("Usuario o contraseña incorrectos.")
        usuario = form.get_user()
        if usuario.debe_cambiar_password:
            raise PermissionDenied("Actualizá tu contraseña temporal en el portal antes de ingresar.")
        request.user = usuario
        resultado = perfil(request)
        login(request._request, usuario)
        return Response(resultado)


class Sesion(VistaMovil):
    @extend_schema(tags=["Sesión"], responses={200: Perfil, 401: ErrorDetalle, 403: ErrorDetalle},
                   summary="Consultar perfil y viviendas vigentes")
    def get(self, request):
        return Response(perfil(request))

    @extend_schema(tags=["Sesión"], parameters=[CSRF], responses={204: None}, summary="Cerrar esta sesión")
    def delete(self, request):
        logout(request._request)
        return Response(status=204)
