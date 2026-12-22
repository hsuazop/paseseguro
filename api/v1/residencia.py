from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from facturacion.models import CuotaMensual
from facturacion.services.cuotas import obtener_saldo_casa
from .base import VistaCasa


class Cuota(serializers.ModelSerializer):
    saldo = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    monto_original = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    monto_pagado = serializers.DecimalField(max_digits=12, decimal_places=2, allow_null=True)
    class Meta:
        model = CuotaMensual
        fields = ("anio", "mes", "monto_original", "monto_pagado", "saldo", "estado")


class EstadoCuenta(serializers.Serializer):
    saldo_total = serializers.DecimalField(max_digits=20, decimal_places=2, allow_null=True)
    cuotas = Cuota(many=True)


class Cuenta(VistaCasa):
    @extend_schema(tags=["Residencia"], responses=EstadoCuenta,
                   parameters=[OpenApiParameter("vista", str, enum=["meses"], description="Ocultar importes parciales y el total si hay abonos.")],
                   summary="Consultar saldo en HNL y las últimas 24 cuotas del responsable en esta residencial")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        historial = casa.responsable_actual.cuotas.filter(colonia=casa.colonia).exclude(
            estado=CuotaMensual.Estado.ANULADA
        )
        cuotas = list(historial.order_by("-anio", "-mes")[:24].values(
            "anio", "mes", "monto_original", "monto_pagado", "saldo", "estado"))
        total = obtener_saldo_casa(casa)
        if request.query_params.get("vista") == "meses":
            if historial.filter(estado=CuotaMensual.Estado.PARCIAL).exists():
                total = None
            for cuota in cuotas:
                if cuota["estado"] == CuotaMensual.Estado.PARCIAL:
                    cuota.update(saldo=None, monto_original=None, monto_pagado=None)
                    total = None
        return Response(EstadoCuenta({"saldo_total": total, "cuotas": cuotas}).data)
