from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from accesos.models import Vehiculo

from .base import CSRF, Conflicto, ErrorDetalle, VistaCasa


class DatosVehiculo(serializers.ModelSerializer):
    tipo_nombre = serializers.CharField(source="get_tipo_display", read_only=True)
    tipo = serializers.ChoiceField(choices=Vehiculo.Tipo.choices)

    class Meta:
        model = Vehiculo
        fields = ("id", "placa", "tipo", "tipo_nombre", "marca", "modelo", "color", "descripcion")

    def validate_placa(self, value):
        placa = value.upper().replace(" ", "")
        if len(placa) > 20:
            raise serializers.ValidationError("La placa debe tener como máximo 20 caracteres.")
        return placa


class MisVehiculos(VistaCasa):
    @extend_schema(tags=["Residente"], responses=DatosVehiculo(many=True),
                   summary="Consultar mis vehículos activos de la vivienda seleccionada")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        items = Vehiculo.objects.filter(casa=casa, colonia=casa.colonia,
                                        responsable=casa.responsable_actual, activo=True)
        return Response(DatosVehiculo(items, many=True).data)

    @extend_schema(tags=["Residente"], parameters=[CSRF], request=DatosVehiculo,
                   responses={201: DatosVehiculo, 409: ErrorDetalle}, summary="Agregar un vehículo a mi vivienda")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        datos = DatosVehiculo(data=request.data)
        datos.is_valid(raise_exception=True)
        vehiculo = Vehiculo(casa=casa, colonia=casa.colonia, responsable=casa.responsable_actual,
                            **datos.validated_data)
        try:
            with transaction.atomic():
                vehiculo.full_clean(validate_constraints=False)
                vehiculo.save()
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        except IntegrityError as exc:
            if Vehiculo.objects.filter(colonia=casa.colonia, placa=vehiculo.placa).exists():
                raise Conflicto("Esa placa ya está registrada en la residencial.") from exc
            raise
        return Response(DatosVehiculo(vehiculo).data, status=201)
