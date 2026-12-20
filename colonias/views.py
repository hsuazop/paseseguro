from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.db.models import Count, F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render

from accounts.models import User, UsuarioColonia
from accounts.permissions import ROLES_GESTION, ROLES_FINANCIEROS, filtro_colonia, colonias_permitidas, roles_requeridos
from core.models import registrar_auditoria
from core.pagination import paginar
from facturacion.services.cuotas import clasificar_vivienda
from facturacion.models import CuotaMensual
from residentes.forms import AsignarResponsableForm
from residentes.services import asignar_responsable, enviar_credenciales_residente

from .forms import CasaForm, ColoniaForm, ImportarCasasForm
from .models import Casa, Colonia
from .superadmin import autorizado
from .services import analizar_importacion, guardar_importacion


@roles_requeridos(*ROLES_GESTION)
def colonias_lista(request):
    colonias = colonias_permitidas(request.user).annotate(total_casas=Count("casas")).order_by("nombre")
    return render(request, "colonias/colonias_lista.html", {"colonias": colonias})


@roles_requeridos(User.Rol.ADMINISTRADOR)
def colonia_crear(request):
    form = ColoniaForm(request.POST if request.method == "POST" else None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        with form.guardado_con_imagen():
            colonia = form.save()
            form.guardar_tarifas(request.user)
            UsuarioColonia.objects.get_or_create(usuario=request.user, colonia=colonia, defaults={"activa": True})
            registrar_auditoria(usuario=request.user, accion="CREACION_COLONIA", objeto=colonia, descripcion="Colonia creada.")
        messages.success(request, "Colonia creada correctamente.")
        return redirect("colonia_detalle", pk=colonia.pk)
    return render(request, "core/formulario.html", {"form": form, "titulo": "Nueva colonia", "volver": "colonias_lista"})


@roles_requeridos(*ROLES_GESTION)
def colonia_detalle(request, pk):
    if autorizado(request.user):
        return redirect("super_detalle", pk=pk)
    colonia = get_object_or_404(colonias_permitidas(request.user), pk=pk)
    return render(request, "colonias/colonia_detalle.html", {"colonia": colonia})


@roles_requeridos(*ROLES_GESTION)
def colonia_editar(request, pk):
    colonia = get_object_or_404(colonias_permitidas(request.user), pk=pk)
    form = ColoniaForm(request.POST if request.method == "POST" else None, request.FILES or None, instance=colonia)
    if request.method == "POST" and form.is_valid():
        with form.guardado_con_imagen():
            form.save()
            form.guardar_tarifas(request.user)
            registrar_auditoria(usuario=request.user, accion="EDICION_COLONIA", objeto=colonia, descripcion="Colonia actualizada.")
        messages.success(request, "Colonia actualizada.")
        return redirect("colonia_detalle", pk=colonia.pk)
    return render(request, "core/formulario.html", {"form": form, "titulo": "Editar colonia", "volver": "colonia_detalle", "volver_kwargs": {"pk": pk}})


def _colonia_del_filtro(permitidas, colonia_id):
    if colonia_id:
        return next((c for c in permitidas if str(c.pk) == colonia_id), None)
    return None


def _enlaces_alta_residentes(usuario, colonia):
    if colonia and colonia.activa:
        if autorizado(usuario):
            return reverse("super_residente", args=[colonia.pk]), reverse("super_importar", args=[colonia.pk])
        return reverse("responsable_crear", query={"colonia": colonia.pk}), reverse("importar_casas")
    return reverse("responsable_crear"), reverse("importar_casas")


@roles_requeridos(*ROLES_FINANCIEROS)
def casas_lista(request):
    colonias = colonias_permitidas(request.user)
    casas = Casa.objects.filter(colonia__in=colonias).select_related("colonia", "responsable_actual")
    buscar = request.GET.get("q", "").strip()
    colonia_id = filtro_colonia(request)
    seleccion = _colonia_del_filtro(colonias, colonia_id)
    if buscar:
        casas = casas.filter(
            Q(codigo__icontains=buscar) | Q(numero__icontains=buscar)
            | Q(responsable_actual__nombre_completo__icontains=buscar)
            | Q(responsable_actual__identidad__icontains=buscar)
            | Q(responsable_actual__telefono__icontains=buscar)
        )
    if colonia_id:
        casas = casas.filter(colonia=seleccion) if seleccion else casas.none()
    casas = casas.annotate(
        deuda=Sum(
            "responsable_actual__cuotas__saldo",
            filter=Q(responsable_actual__cuotas__colonia_id=F("colonia_id"))
            & ~Q(responsable_actual__cuotas__estado=CuotaMensual.Estado.ANULADA),
        )
    )
    page_obj = paginar(request, casas)
    alta, importar = _enlaces_alta_residentes(request.user, seleccion)
    return render(request, "colonias/casas_lista.html", {
        "casas": page_obj, "page_obj": page_obj, "buscar": buscar, "colonia_id": colonia_id,
        "colonias": colonias, "url_alta_residente": alta, "url_importar_residentes": importar,
    })


@roles_requeridos(*ROLES_FINANCIEROS)
def casa_detalle(request, pk):
    casa = get_object_or_404(
        Casa.objects.select_related("colonia", "responsable_actual").filter(colonia__in=colonias_permitidas(request.user)),
        pk=pk,
    )
    cuotas = (
        CuotaMensual.objects.filter(responsable=casa.responsable_actual, colonia=casa.colonia)
        .exclude(estado=CuotaMensual.Estado.ANULADA)
        .order_by("-anio", "-mes")
        if casa.responsable_actual_id
        else CuotaMensual.objects.none()
    )
    return render(request, "colonias/casa_detalle.html", {"casa": casa, "cuotas": cuotas})


@roles_requeridos(*ROLES_GESTION)
def casa_crear(request):
    colonia_id = request.GET.get("colonia") or request.POST.get("colonia")
    seleccion = _colonia_del_filtro(colonias_permitidas(request.user), colonia_id)
    alta, _ = _enlaces_alta_residentes(request.user, seleccion)
    return redirect(alta)


@roles_requeridos(*ROLES_GESTION)
def casa_editar(request, pk):
    casa = get_object_or_404(Casa.objects.filter(colonia__in=colonias_permitidas(request.user)), pk=pk)
    form = CasaForm(request.POST or None, instance=casa, colonias_queryset=colonias_permitidas(request.user))
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            casa = form.save()
            if form.cleaned_data["tipo_vivienda"]:
                clasificar_vivienda(casa, form.cleaned_data["tipo_vivienda"], request.user)
        messages.success(request, "Casa actualizada.")
        return redirect("casa_detalle", pk=casa.pk)
    return render(request, "core/formulario.html", {"form": form, "titulo": "Editar casa", "volver": "casa_detalle", "volver_kwargs": {"pk": pk}})


@roles_requeridos(*ROLES_GESTION)
def casa_asignar_responsable(request, pk):
    casa = get_object_or_404(Casa.objects.filter(colonia__in=colonias_permitidas(request.user)), pk=pk)
    form = AsignarResponsableForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        asignar_responsable(casa=casa, usuario=request.user, **form.cleaned_data)
        messages.success(request, "Responsable asignado correctamente.")
        return redirect("casa_detalle", pk=casa.pk)
    return render(request, "core/formulario.html", {"form": form, "titulo": f"Asignar responsable a Casa {casa.codigo}", "volver": "casa_detalle", "volver_kwargs": {"pk": pk}})


@roles_requeridos(*ROLES_GESTION)
@never_cache
def importar_casas(request):
    datos = request.session.get("importacion_casas_datos")
    errores = []
    passwords = None
    if request.method == "POST" and request.POST.get("confirmar") == "1":
        if not datos:
            messages.error(request, "La vista previa expiro. Cargue el archivo nuevamente.")
            return redirect("importar_casas")
        try:
            creadas, passwords = guardar_importacion(datos, request.user)
            enlace = request.build_absolute_uri(reverse("login"))
            for item in passwords:
                cuenta = item["usuario"]
                item["enviado"] = bool(cuenta.email) and enviar_credenciales_residente(cuenta, item["password"], item["colonia"], enlace)
            del request.session["importacion_casas_datos"]
            messages.success(request, f"Se importaron {creadas} residentes correctamente.")
        except (ValidationError, IntegrityError) as exc:
            errores = exc.messages if isinstance(exc, ValidationError) else ["La identidad, el usuario o la vivienda ya están registrados."]
        return render(request, "colonias/importar_casas.html", {"form": ImportarCasasForm(), "passwords": passwords, "errores": errores})

    form = ImportarCasasForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            datos, errores = analizar_importacion(form.cleaned_data["archivo"], colonias_permitidas(request.user))
            request.session["importacion_casas_datos"] = datos
        except (ValidationError, ValueError) as exc:
            errores = getattr(exc, "messages", [str(exc)])
            datos = []
    return render(request, "colonias/importar_casas.html", {"form": form, "datos": datos, "errores": errores})
