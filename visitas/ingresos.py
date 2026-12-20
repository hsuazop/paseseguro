import logging
import mimetypes

from django.contrib import messages
from django.db import DatabaseError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe, require_http_methods

from accounts.models import User
from accounts.permissions import ROLES_ACCESO, colonias_permitidas, roles_requeridos
from .servicios import buscar_pase, datos_de_visita, registrar_ingreso, visitas_permitidas
from .forms import IngresoVisitaForm
from .models import RegistroAcceso


@roles_requeridos(*ROLES_ACCESO)
@never_cache
@require_http_methods(["GET", "POST"])
def escanear(request):
    error = ""
    if request.method == "POST":
        codigo = request.POST.get("codigo", "").strip()
        visita = buscar_pase(request, codigo, visitas_permitidas(request.user))
        if visita:
            return redirect("visita_registrar_acceso", pk=visita.pk)
        error = "No se encontró una invitación de visita con ese código en tu residencial."
    return render(request, "visitas/escanear.html", {"error": error})


@roles_requeridos(*ROLES_ACCESO)
@never_cache
@require_http_methods(["GET", "POST"])
def registrar(request, pk):
    visitas = visitas_permitidas(request.user)
    visita = get_object_or_404(visitas, pk=pk)
    form = IngresoVisitaForm(request.POST if request.method == "POST" else None, request.FILES or None)
    if form.is_valid():
        try:
            ingreso = registrar_ingreso(visitas, pk, request.user, **form.cleaned_data)
        except (DatabaseError, OSError):
            logging.getLogger(__name__).exception("Error guardando el ingreso de visita %s", pk)
            form.add_error(None, "No se pudo guardar el ingreso. Vuelve a adjuntar la foto e inténtalo de nuevo.")
        else:
            if ingreso:
                messages.success(request, "Ingreso de la visita registrado con su foto.")
                return redirect("detalle_ingreso_visita", pk=ingreso.pk)
    return render(request, "visitas/ingreso.html", {
        "visita": visita, "datos": datos_de_visita(visita), "form": form,
    })


def ingreso_permitido(usuario, pk):
    registros = RegistroAcceso.objects.filter(visita__casa__colonia__in=colonias_permitidas(usuario))
    return get_object_or_404(registros.select_related("visita__casa__colonia", "visita__creado_por__responsable",
                                                       "registrado_por"), pk=pk)


@roles_requeridos(*ROLES_ACCESO, User.Rol.TESORERO)
@never_cache
@require_safe
def detalle(request, pk):
    ingreso = ingreso_permitido(request.user, pk)
    return render(request, "visitas/ingreso_detalle.html", {
        "ingreso": ingreso, "datos": ingreso.datos_ingreso or datos_de_visita(ingreso.visita),
    })


@roles_requeridos(*ROLES_ACCESO, User.Rol.TESORERO)
@never_cache
@require_safe
def foto(request, pk):
    ingreso = ingreso_permitido(request.user, pk)
    if not ingreso.foto:
        raise Http404
    try:
        archivo = ingreso.foto.open("rb")
    except FileNotFoundError:
        raise Http404
    return FileResponse(archivo, content_type=mimetypes.guess_type(ingreso.foto.name)[0] or "application/octet-stream")
