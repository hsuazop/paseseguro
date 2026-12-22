"""Ingresos de visitantes sin pase. No crean ni consumen códigos QR."""
from django.core.exceptions import ValidationError as ErrorFormulario
from django.db import DatabaseError, IntegrityError
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from accesos.entrada_service import guardar_entrada
from accesos.forms import RegistroEntradaForm
from accesos.fotos import MAX_BYTES_FOTO, MAX_FOTOS_ENTRADA
from accesos.models import EntradaManual, RegistroVehicular
from colonias.models import Casa
from .base import CSRF, Conflicto, ErrorDetalle, VistaGuardia


class Destino(serializers.Serializer):
    id = serializers.IntegerField()
    codigo = serializers.CharField()


class VisitaSinPase(serializers.Serializer):
    operacion = serializers.UUIDField()
    conductor = serializers.CharField(max_length=180)
    identidad_conductor = serializers.CharField(max_length=30, required=False, allow_blank=True)
    placa = serializers.CharField(max_length=20)
    marca_modelo = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    color = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    casa_destino = serializers.IntegerField(min_value=1, required=False)
    personas = serializers.IntegerField(min_value=1, max_value=32767, required=False)
    observaciones = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    fotos = serializers.ListField(child=serializers.FileField(), min_length=1, max_length=MAX_FOTOS_ENTRADA,
                                  help_text="Repetir fotos por cada JPG, PNG o WebP de hasta 8 MB.")


class RegistroManual(serializers.ModelSerializer):
    class Meta:
        model = RegistroVehicular
        fields = ("id", "fecha_entrada")


class VisitaManual(VistaGuardia):
    parser_classes = [MultiPartParser]

    @extend_schema(tags=["Guardia"], responses=Destino(many=True),
                   summary="Códigos de viviendas activas para un ingreso sin QR")
    def get(self, request):
        colonia = self.residencial(request)
        casas = Casa.objects.filter(colonia=colonia, activa=True).order_by("codigo").values("id", "codigo")
        return Response(Destino(casas, many=True).data)

    @extend_schema(tags=["Guardia"], parameters=[CSRF], request=VisitaSinPase,
                   responses={200: RegistroManual, 409: ErrorDetalle},
                   summary="Registrar visita vehicular sin pase con una o varias fotos privadas")
    def post(self, request):
        colonia = self.residencial(request)
        entrada = VisitaSinPase(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        fotos = datos.pop("fotos")
        if set(request.FILES) != {"fotos"} or any(f.size > MAX_BYTES_FOTO for f in fotos):
            raise ValidationError("Adjuntá únicamente fotos de hasta 8 MB cada una.")
        manual = {campo: datos.pop(campo) for campo in ("operacion", "marca_modelo", "color")}
        datos["tipo_acceso"] = RegistroVehicular.TipoAcceso.VISITANTE
        form = RegistroEntradaForm(datos, request.FILES, colonia=colonia)
        if not form.is_valid():
            raise ValidationError(form.errors)

        def anterior():
            return EntradaManual.objects.select_related("registro").filter(
                operacion=manual["operacion"], registro__colonia=colonia, registro__guardia_entrada=request.user,
            ).first()

        def reintento(previo):
            if (not previo or any(getattr(previo.registro, k) != getattr(form.instance, k)
                                  for k in RegistroEntradaForm.Meta.fields)
                    or previo.marca_modelo != manual["marca_modelo"] or previo.color != manual["color"]
                    or previo.registro.fotos.count() != len(fotos)):
                raise Conflicto("La operación ya existe. Revisá el historial antes de continuar.")
            return Response(RegistroManual(previo.registro).data)

        if previo := anterior():
            return reintento(previo)
        try:
            registro = guardar_entrada(form, colonia, request.user, manual=manual)
        except ErrorFormulario as exc:
            raise ValidationError({"detail": " ".join(exc.messages)}) from exc
        except IntegrityError:
            return reintento(anterior())
        except (OSError, DatabaseError) as exc:
            raise APIException("No se pudo guardar la entrada. Reintentá con la misma operación.") from exc
        return Response(RegistroManual(registro).data)
