from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from residentes.forms import PerfilResidenteForm

from .base import CSRF, VistaCasa
from .sesion import Perfil, perfil


class DatosPersonales(serializers.Serializer):
    nombre = serializers.CharField(max_length=150)
    apellido = serializers.CharField(max_length=150, required=False, allow_blank=True)
    correo = serializers.EmailField(required=False, allow_blank=True)
    telefono = serializers.CharField(max_length=30, required=False, allow_blank=True)
    banco = serializers.CharField(required=False, allow_blank=True)
    numero_cuenta = serializers.CharField(max_length=80, required=False, allow_blank=True)


class Banco(serializers.Serializer):
    valor = serializers.CharField()
    nombre = serializers.CharField()


class DatosPerfil(DatosPersonales):
    usuario = serializers.CharField()
    correo_requerido = serializers.BooleanField()
    bancos = Banco(many=True)


class EditarPerfil(DatosPersonales):
    password_actual = serializers.CharField(required=False, write_only=True, trim_whitespace=False)
    password_nueva = serializers.CharField(required=False, write_only=True, trim_whitespace=False)
    confirmar_password = serializers.CharField(required=False, write_only=True, trim_whitespace=False)


@method_decorator(sensitive_post_parameters(), name="dispatch")
class MiPerfil(VistaCasa):
    throttle_scope = "acceso_movil"

    def get_throttles(self):
        return [ScopedRateThrottle()] if self.request.method == "POST" else []

    @staticmethod
    def formulario(request, casa, datos=None):
        return PerfilResidenteForm(datos, usuario=request.user, responsable=casa.responsable_actual)

    @extend_schema(tags=["Residente"], responses=DatosPerfil, summary="Consultar mi perfil y los bancos disponibles")
    def get(self, request, casa_id):
        form = self.formulario(request, self.casa(request, casa_id))
        return Response(DatosPerfil({
            **form.initial,
            "usuario": request.user.username,
            "correo_requerido": form.fields["correo"].required,
            "bancos": [{"valor": v, "nombre": n} for v, n in form.fields["banco"].choices if v],
        }).data)

    @extend_schema(tags=["Residente"], request=EditarPerfil, parameters=[CSRF], responses=Perfil,
                   summary="Guardar mi perfil y devolver los datos de sesión actualizados")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        datos = EditarPerfil(data=request.data)
        datos.is_valid(raise_exception=True)
        anteriores = self.formulario(request, casa).initial
        form = self.formulario(request, casa, {**anteriores, **datos.validated_data})
        if not form.guardar(request._request):
            raise serializers.ValidationError(form.errors)
        return Response(perfil(request))
