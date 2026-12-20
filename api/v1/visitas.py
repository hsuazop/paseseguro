from django.db import DatabaseError, IntegrityError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from visitas.enlaces import url_qr_visita
from visitas.forms import IngresoVisitaForm, VisitaForm
from visitas.models import RegistroAcceso, Visita
from visitas.servicios import buscar_pase, registrar_ingreso, visitas_permitidas
from .base import CSRF, Conflicto, ErrorDetalle, VistaCasa, VistaGuardia


class NuevoPase(serializers.Serializer):
    nombre_visitante = serializers.CharField(max_length=180)
    fecha_inicio = serializers.DateField(help_text="Día de ingreso en Honduras.")
    tipo = serializers.ChoiceField(choices=Visita.Tipo.choices, default=Visita.Tipo.VISITA)
    max_usos = serializers.IntegerField(min_value=1, max_value=100, default=1)

    def validate_fecha_inicio(self, value):
        if value < timezone.localdate():
            raise ValidationError("Elegí hoy o una fecha futura.")
        return value


class Pase(serializers.ModelSerializer):
    vigente = serializers.BooleanField(read_only=True)
    qr = serializers.SerializerMethodField()

    def get_qr(self, obj) -> str:
        return url_qr_visita(self.context["request"], obj.token_publico)

    class Meta:
        model = Visita
        fields = ("id", "nombre_visitante", "fecha_inicio", "fecha_fin", "tipo", "activa",
                  "vigente", "max_usos", "usos_actuales", "qr", "clave_acceso")


class Pases(VistaCasa):
    @extend_schema(tags=["Visitas"], responses=Pase(many=True), summary="Consultar mis últimos 50 pases de la casa")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        visitas = casa.visitas.filter(creado_por=request.user).order_by("-created_at", "-pk")
        return Response(Pase(visitas[:50], many=True, context={"request": request}).data)

    @extend_schema(tags=["Visitas"], parameters=[CSRF], request=NuevoPase, responses={201: Pase},
                   summary="Crear un pase válido durante el día elegido")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        entrada = NuevoPase(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        temporalidad = Visita.Temporalidad.MULTIPLE if datos["max_usos"] > 1 else Visita.Temporalidad.UNICA
        form = VisitaForm({**datos, "temporalidad": temporalidad})
        if not form.is_valid():
            raise ValidationError(form.errors)
        visita = form.save(commit=False)
        visita.casa = casa
        visita.creado_por = request.user
        visita.full_clean()
        visita.save()
        return Response(Pase(visita, context={"request": request}).data, status=201)


class CancelarPase(VistaCasa):
    @extend_schema(tags=["Visitas"], parameters=[CSRF], responses={204: None}, summary="Desactivar un pase propio")
    def delete(self, request, casa_id, pk):
        casa = self.casa(request, casa_id)
        visita = get_object_or_404(casa.visitas, pk=pk, creado_por=request.user)
        visita.activa = False
        visita.save(update_fields=["activa", "updated_at"])
        return Response(status=204)


class Codigo(serializers.Serializer):
    codigo = serializers.CharField(max_length=600, help_text="Enlace del QR o clave de ocho caracteres.")


class PaseCaseta(serializers.ModelSerializer):
    casa = serializers.CharField(source="casa.codigo")
    vigente = serializers.BooleanField(read_only=True)

    class Meta:
        model = Visita
        fields = ("id", "casa", "tipo", "nombre_visitante", "vigente", "max_usos", "usos_actuales")


class VerificarPase(VistaGuardia):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "consulta_pase"

    @extend_schema(tags=["Guardia"], parameters=[CSRF], request=Codigo, responses={200: PaseCaseta},
                   summary="Verificar un QR o código sin registrar una entrada")
    def post(self, request):
        residencial = self.residencial(request)
        entrada = Codigo(data=request.data)
        entrada.is_valid(raise_exception=True)
        visitas = visitas_permitidas(request.user).filter(casa__activa=True, casa__colonia=residencial)
        visita = buscar_pase(request, entrada.validated_data["codigo"], visitas)
        if visita is None:
            raise NotFound("No se encontró este pase en tu residencial.")
        return Response(PaseCaseta(visita).data)


class FotoEntrada(serializers.Serializer):
    operacion = serializers.UUIDField(help_text="Conservar este UUID al reintentar el mismo ingreso.")
    foto = serializers.FileField(help_text="JPG, PNG o WebP, máximo 8 MB.")


class Entrada(serializers.ModelSerializer):
    class Meta:
        model = RegistroAcceso
        fields = ("id", "created_at", "operacion")


class RegistrarIngreso(VistaGuardia):
    parser_classes = [MultiPartParser]

    @extend_schema(tags=["Guardia"], parameters=[CSRF], request=FotoEntrada,
                   responses={200: Entrada, 409: ErrorDetalle}, summary="Registrar con foto y encolar el aviso al residente")
    def post(self, request, pk):
        residencial = self.residencial(request)
        visitas = visitas_permitidas(request.user).filter(casa__activa=True, casa__colonia=residencial)
        form = IngresoVisitaForm(request.data, request.FILES)
        if not form.is_valid():
            raise ValidationError(form.errors)
        try:
            ingreso = registrar_ingreso(visitas, pk, request.user, **form.cleaned_data)
        except IntegrityError as exc:
            raise Conflicto("Operación no disponible. Revisá el registro.") from exc
        except (DatabaseError, OSError) as exc:
            raise APIException("No se pudo guardar la entrada. Reintentá con la misma operación.") from exc
        if ingreso is None:
            raise Conflicto("El pase ya no está vigente.")
        return Response(Entrada(ingreso).data)
