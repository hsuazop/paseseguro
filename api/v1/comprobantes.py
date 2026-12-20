"""Comprobantes del residente. La aprobación corresponde exclusivamente a Tesorería."""
from django.core.exceptions import ValidationError as ErrorFormulario
from django.db import DatabaseError
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response

from facturacion.forms import ComprobantePagoForm
from facturacion.models import ComprobantePago, Pago
from facturacion.services.comprobantes import registrar_comprobante_residente
from .base import CSRF, ErrorDetalle, VistaCasa


class Envio(serializers.Serializer):
    periodos = serializers.CharField(max_length=2048, help_text="Meses consecutivos en formato AAAA-MM separados por coma.")
    monto = serializers.DecimalField(max_digits=12, decimal_places=2, help_text="Importe en lempiras.")
    metodo_pago = serializers.ChoiceField(choices=Pago.Metodo.choices)
    archivo = serializers.FileField(help_text="Una imagen de hasta 128 MB o un PDF de hasta 8 MB.")
    banco = serializers.ChoiceField(choices=ComprobantePago.Banco.choices, required=False, allow_blank=True)
    numero_cuenta = serializers.CharField(required=False, allow_blank=True, max_length=80)
    comentario = serializers.CharField(required=False, allow_blank=True)


class Recibido(serializers.ModelSerializer):
    class Meta:
        model = ComprobantePago
        fields = ("id", "estado", "monto", "created_at", "periodos_solicitados")


class Mes(serializers.Serializer):
    periodo = serializers.CharField()
    saldo_centavos = serializers.IntegerField()


class Opcion(serializers.Serializer):
    codigo = serializers.CharField()
    nombre = serializers.CharField()


class Formulario(serializers.Serializer):
    casa = serializers.CharField()
    meses = Mes(many=True)
    metodos = Opcion(many=True)
    bancos = Opcion(many=True)
    enviados = Recibido(many=True)


def meses_disponibles(form):
    """Resuelve las vigencias del selector web sin crear cuotas ni saltar meses."""
    calendario = form.calendario
    importes = form.importes
    primero = calendario["primero"]
    ultimo = max(calendario["fin_anio_siguiente"], primero)
    bloqueados = set(calendario["pagados"]) | set(calendario["anulados"])
    # El campo del portal admite 2048 caracteres, como máximo 256 meses.
    for indice in range(primero, min(ultimo + 1, primero + 256)):
        if indice in bloqueados:
            break
        saldo = importes["registrados"].get(indice)
        if saldo is None:
            saldo = next((valor for desde, valor in reversed(importes["estimados"]) if desde <= indice), None)
        if not saldo or saldo <= 0:
            break
        anio, mes = divmod(indice, 12)
        yield {"periodo": f"{anio:04d}-{mes + 1:02d}", "saldo_centavos": saldo}


class Comprobantes(VistaCasa):
    parser_classes = [MultiPartParser]

    @extend_schema(tags=["Comprobantes"], responses=Formulario,
                   summary="Consultar meses, métodos, bancos y los últimos 20 envíos propios de la casa")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        enviados = ComprobantePago.objects.filter(
            casa=casa, colonia=casa.colonia, responsable=casa.responsable_actual, enviado_por=request.user,
        ).order_by("-created_at", "-id")[:20]
        return Response(Formulario({
            "casa": casa.codigo,
            "meses": list(meses_disponibles(ComprobantePagoForm(casa=casa))),
            "metodos": [{"codigo": c, "nombre": n} for c, n in Pago.Metodo.choices],
            "bancos": [{"codigo": c, "nombre": n} for c, n in ComprobantePago.Banco.choices],
            "enviados": enviados,
        }).data)

    @extend_schema(tags=["Comprobantes"], request=Envio, parameters=[CSRF],
                   responses={201: Recibido, 403: ErrorDetalle, 404: ErrorDetalle},
                   summary="Enviar una foto o un PDF para revisión sin acreditar el pago")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        entrada = Envio(data=request.data)
        entrada.is_valid(raise_exception=True)
        if sum(len(items) for _, items in request.FILES.lists()) != 1:
            raise ValidationError({"archivo": ["Adjuntá un solo comprobante."]})
        form = ComprobantePagoForm(entrada.validated_data, request.FILES, casa=casa)
        form.anonimizar_archivo = True
        if not form.is_valid():
            raise ValidationError(form.errors)
        try:
            item, _ = registrar_comprobante_residente(casa=casa, usuario=request.user, form=form)
        except ErrorFormulario as exc:
            raise ValidationError({"detail": " ".join(exc.messages)}) from exc
        except (DatabaseError, OSError) as exc:
            raise APIException("No se pudo guardar el comprobante. Revisá los envíos recientes.") from exc
        return Response(Recibido(item).data, status=201)
