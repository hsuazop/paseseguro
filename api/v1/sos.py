from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from comunidad.models import AlertaSOS
from comunidad.sos import cambiar_estado, registrar_alerta
from .base import CSRF, Conflicto, ErrorDetalle, VistaCasa, VistaGuardia, VistaMovil, contexto


class Mensaje(serializers.Serializer):
    mensaje = serializers.CharField(max_length=1000)


class Accion(serializers.Serializer):
    accion = serializers.ChoiceField(choices=["atender", "cerrar"])


class Alerta(serializers.ModelSerializer):
    casa_id = serializers.IntegerField(read_only=True)
    casa = serializers.CharField(source="casa.codigo")
    residente = serializers.CharField(source="usuario.nombre_completo")
    asignada_a_mi = serializers.SerializerMethodField()

    def get_asignada_a_mi(self, obj) -> bool:
        return obj.atendido_por_id == self.context["usuario"].pk

    class Meta:
        model = AlertaSOS
        fields = ("id", "casa", "casa_id", "residente", "mensaje", "estado", "created_at", "asignada_a_mi")


class AlertaRegistrada(Alerta):
    aviso_encolado = serializers.BooleanField(
        help_text="Hay una entrega para caseta. No acredita recepción ni atención.", read_only=True,
    )

    class Meta(Alerta.Meta):
        fields = Alerta.Meta.fields + ("aviso_encolado",)


class Seguimiento(VistaMovil):
    @extend_schema(tags=["SOS"], responses=Alerta(many=True),
                   summary="Seguimiento en primer plano según el rol y la residencial activa")
    def get(self, request):
        colonia = contexto(request)
        items = AlertaSOS.objects.filter(colonia=colonia, casa__colonia=colonia).exclude(
            estado=AlertaSOS.Estado.CERRADA
        )
        if request.user.rol == "RESIDENTE":
            items = items.filter(usuario=request.user, casa__activa=True,
                                 casa__responsable_actual__usuario=request.user)
        items = items.select_related("casa", "usuario").order_by("-updated_at", "-pk")[:100]
        return Response(Alerta(items, many=True, context={"usuario": request.user}).data)


class MisAlertas(VistaCasa):
    @extend_schema(tags=["SOS"], responses=Alerta(many=True), summary="Consultar mis últimos 20 SOS de esta casa")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        alertas = casa.alertas_sos.filter(usuario=request.user, colonia=casa.colonia).select_related("casa", "usuario")
        return Response(Alerta(alertas[:20], many=True, context={"usuario": request.user}).data)

    @extend_schema(tags=["SOS"], parameters=[CSRF], request=Mensaje, responses={201: AlertaRegistrada},
                   summary="Registrar SOS y encolar avisos a guardias de la misma residencial")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        datos = Mensaje(data=request.data)
        datos.is_valid(raise_exception=True)
        alerta = registrar_alerta(AlertaSOS(
            casa=casa, usuario=request.user, colonia=casa.colonia, **datos.validated_data
        ))
        alerta.aviso_encolado = alerta.entregasos_set.exists()
        return Response(AlertaRegistrada(alerta, context={"usuario": request.user}).data, status=201)


class Bandeja(VistaGuardia):
    def alertas(self, request):
        return AlertaSOS.objects.filter(colonia=self.residencial(request)).select_related("casa", "usuario")

    @extend_schema(tags=["Guardia"], responses=Alerta(many=True),
                   summary="Consultar hasta 100 alertas abiertas en mi residencial")
    def get(self, request):
        items = self.alertas(request).exclude(estado=AlertaSOS.Estado.CERRADA)
        return Response(Alerta(items[:100], many=True, context={"usuario": request.user}).data)


class GestionAlerta(VistaGuardia):
    @extend_schema(tags=["Guardia"], parameters=[CSRF], request=Accion,
                   responses={200: Alerta, 409: ErrorDetalle}, summary="Atender un SOS o cerrar uno tomado por mí")
    def post(self, request, pk):
        alertas = AlertaSOS.objects.filter(colonia=self.residencial(request)).select_related("casa", "usuario")
        entrada = Accion(data=request.data)
        entrada.is_valid(raise_exception=True)
        try:
            alerta = cambiar_estado(alertas, pk, request.user, entrada.validated_data["accion"])
        except AlertaSOS.DoesNotExist as exc:
            raise Http404 from exc
        if alerta is None:
            raise Conflicto()
        return Response(Alerta(alerta, context={"usuario": request.user}).data)
