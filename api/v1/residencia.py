from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from facturacion.models import CuotaMensual
from facturacion.services.cuotas import obtener_saldo_casa
from .base import VistaCasa


class Cuota(serializers.ModelSerializer):
    class Meta:
        model = CuotaMensual
        fields = ("anio", "mes", "monto_original", "monto_pagado", "saldo", "estado")


class EstadoCuenta(serializers.Serializer):
    saldo_total = serializers.DecimalField(max_digits=20, decimal_places=2)
    cuotas = Cuota(many=True)


class Cuenta(VistaCasa):
    @extend_schema(tags=["Residencia"], responses=EstadoCuenta,
                   summary="Consultar saldo en HNL y las últimas 24 cuotas del responsable en esta residencial")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        cuotas = casa.responsable_actual.cuotas.filter(colonia=casa.colonia).exclude(
            estado=CuotaMensual.Estado.ANULADA
        ).order_by("-anio", "-mes")[:24]
        return Response(EstadoCuenta({"saldo_total": obtener_saldo_casa(casa), "cuotas": cuotas}).data)
