from pathlib import Path

from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from accesos.forms import FotoIngresoField
from comunidad.models import Clasificado, Comunicado

from .base import CSRF, VistaCasa


PAGINA = OpenApiParameter("pagina", int, description="Desde 1. Hasta 30 publicaciones por página.")
ARCHIVO = {(200, "application/octet-stream"): OpenApiTypes.BINARY}


def pagina(request, items):
    numero = serializers.IntegerField(min_value=1, max_value=100000).run_validation(
        request.query_params.get("pagina", 1)
    )
    inicio = (numero - 1) * 30
    return items[inicio:inicio + 30]


def extension_segura(archivo):
    extension = Path(archivo.name).suffix.lower()
    return extension if extension in {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".txt",
                                      ".jpg", ".jpeg", ".png", ".webp"} else ".bin"


def archivo_privado(archivo, nombre):
    if not archivo:
        raise Http404
    try:
        origen = archivo.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    respuesta = FileResponse(origen, as_attachment=True, filename=nombre + extension_segura(archivo),
                             content_type="application/octet-stream")
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta


class ComunicadoPublico(serializers.ModelSerializer):
    tiene_imagen = serializers.SerializerMethodField()
    adjunto = serializers.SerializerMethodField()

    class Meta:
        model = Comunicado
        fields = ("id", "titulo", "contenido", "publicado_en", "tiene_imagen", "adjunto")

    def get_tiene_imagen(self, obj) -> bool:
        return bool(obj.imagen)

    def get_adjunto(self, obj) -> str:
        return f"comunicado-{obj.pk}{extension_segura(obj.adjunto)}" if obj.adjunto else ""


class Comunicados(VistaCasa):
    @extend_schema(tags=["Residencia"], parameters=[PAGINA], responses=ComunicadoPublico(many=True),
                   summary="Consultar los comunicados activos por fecha descendente")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        items = Comunicado.objects.filter(colonia=casa.colonia, activo=True).order_by("-publicado_en", "-pk")
        return Response(ComunicadoPublico(pagina(request, items), many=True).data)


class ArchivoComunicado(VistaCasa):
    @extend_schema(tags=["Residencia"], responses=ARCHIVO,
                   parameters=[OpenApiParameter("tipo", str, OpenApiParameter.PATH, enum=["imagen", "adjunto"])],
                   summary="Descargar una imagen o adjunto de un comunicado activo")
    def get(self, request, casa_id, pk, tipo):
        casa = self.casa(request, casa_id)
        aviso = get_object_or_404(Comunicado, pk=pk, colonia=casa.colonia, activo=True)
        if tipo not in ("imagen", "adjunto"):
            raise Http404
        return archivo_privado(aviso.imagen if tipo == "imagen" else aviso.adjunto, f"comunicado-{pk}")


class Anuncio(serializers.ModelSerializer):
    tiene_imagen = serializers.SerializerMethodField()
    imagen = serializers.FileField(write_only=True, required=False, max_length=255)

    class Meta:
        model = Clasificado
        fields = ("id", "titulo", "descripcion", "precio", "telefono", "created_at", "imagen", "tiene_imagen")
        read_only_fields = ("created_at",)

    def get_tiene_imagen(self, obj) -> bool:
        return bool(obj.imagen)

    def validate_imagen(self, value):
        return FotoIngresoField().clean(value)


class Clasificados(VistaCasa):
    parser_classes = [JSONParser, MultiPartParser]

    @extend_schema(tags=["Residencia"], parameters=[PAGINA], responses=Anuncio(many=True),
                   summary="Consultar clasificados activos de mi residencial")
    def get(self, request, casa_id):
        casa = self.casa(request, casa_id)
        items = Clasificado.objects.filter(colonia=casa.colonia, activo=True).order_by("-created_at", "-pk")
        return Response(Anuncio(pagina(request, items), many=True).data)

    @extend_schema(tags=["Residencia"], parameters=[CSRF], request=Anuncio,
                   responses={201: Anuncio}, summary="Publicar un clasificado con foto opcional")
    def post(self, request, casa_id):
        casa = self.casa(request, casa_id)
        entrada = Anuncio(data=request.data)
        entrada.is_valid(raise_exception=True)
        entrada.save(usuario=request.user, colonia=casa.colonia)
        return Response(entrada.data, status=201)


class ImagenClasificado(VistaCasa):
    @extend_schema(tags=["Residencia"], responses=ARCHIVO, summary="Consultar la foto de un clasificado activo")
    def get(self, request, casa_id, pk):
        casa = self.casa(request, casa_id)
        item = get_object_or_404(Clasificado, pk=pk, colonia=casa.colonia, activo=True)
        return archivo_privado(item.imagen, f"clasificado-{pk}")
