from django.conf import settings
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.views import APIView

from accounts.models import User
from accounts.permissions import colonia_actual
from residentes.access import casa_del_residente


CSRF = OpenApiParameter(
    "X-CSRFToken", str, OpenApiParameter.HEADER, required=True,
    description="Token CSRF actual de la misma sesión. Se renueva al iniciar sesión.",
)


class Conflicto(APIException):
    status_code = 409
    default_detail = "El estado cambió. Actualizá la pantalla."


class ErrorDetalle(serializers.Serializer):
    detail = serializers.CharField()


class VistaMovil(APIView):
    """Una sesión por dispositivo. No se admite ningún id de usuario del cliente."""

    def initial(self, request, *args, **kwargs):
        if not settings.API_MOVIL_ACTIVA:
            raise Http404
        super().initial(request, *args, **kwargs)

    def get_authenticate_header(self, request):
        return "Session"

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


def contexto(request):
    usuario = request.user
    if usuario.rol not in (User.Rol.RESIDENTE, User.Rol.GUARDIA) or usuario.es_superadmin:
        raise PermissionDenied("Este acceso es para residentes y guardias.")
    if usuario.rol == User.Rol.RESIDENTE:
        responsable = getattr(usuario, "responsable", None)
        if not responsable or not responsable.activo:
            raise PermissionDenied("No tenés un responsable activo vinculado.")
    _, colonia = colonia_actual(request)
    if not colonia:
        raise PermissionDenied("No tenés una residencial activa asignada.")
    return colonia


class VistaCasa(VistaMovil):
    def casa(self, request, casa_id):
        if request.user.rol != User.Rol.RESIDENTE:
            raise PermissionDenied()
        colonia = contexto(request)
        casa = casa_del_residente(request.user, casa_id)
        if casa.colonia_id != colonia.pk:
            self.permission_denied(request)
        return casa


class VistaGuardia(VistaMovil):
    def residencial(self, request):
        if request.user.rol != User.Rol.GUARDIA:
            raise PermissionDenied()
        return contexto(request)
