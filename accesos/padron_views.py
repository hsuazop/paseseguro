from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Replace
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from accounts.permissions import ROLES_FINANCIEROS, roles_requeridos, colonias_permitidas, fijar_colonia_formulario, puede_elegir_colonia
from core.models import registrar_auditoria
from core.pagination import paginar
from .models import VehiculoColonia
from .forms import VehiculoColoniaForm


def _colonia_del_padron(request, permitidas):
    valor = request.GET.get('colonia')
    if not valor or not puede_elegir_colonia(request.user):
        return None
    try:
        colonia_id = int(valor)
    except ValueError:
        raise Http404 from None
    return get_object_or_404(permitidas, pk=colonia_id)


@roles_requeridos(*ROLES_FINANCIEROS)
@never_cache
def lista(request):
    colonias = colonias_permitidas(request.user)
    seleccion = _colonia_del_padron(request, colonias)
    registros = VehiculoColonia.objects.filter(colonia__in=colonias).select_related('colonia')
    if seleccion:
        registros = registros.filter(colonia=seleccion)
    sectores = list(registros.filter(sector__isnull=False).order_by('sector').values_list('sector', flat=True).distinct())
    sector = request.GET.get('sector', '')
    if sector == 'sin':
        registros = registros.filter(sector__isnull=True)
    elif sector:
        registros = registros.filter(sector=int(sector)) if sector in {str(s) for s in sectores} else registros.none()
    q = request.GET.get('q', '').strip()
    if q:
        coincidencias = Q(propietario__icontains=q) | Q(telefono__icontains=q) | Q(marca_modelo__icontains=q) | Q(direccion__icontains=q)
        placa = ''.join(q.split()).replace('-', '')
        if placa:
            registros = registros.alias(placa_busqueda=Replace(Replace('placa', Value('-'), Value('')), Value(' '), Value('')))
            coincidencias |= Q(placa_busqueda__icontains=placa)
        registros = registros.filter(coincidencias)
    estado = request.GET.get('estado', '')
    if estado == 'revisar': registros = registros.filter(revisar=True)
    elif estado == 'activos': registros = registros.filter(activo=True)
    elif estado == 'inactivos': registros = registros.filter(activo=False)
    return render(request, 'accesos/padron_lista.html', {
        'pagina': paginar(request, registros), 'q': q, 'estado': estado, 'sector': sector,
        'sectores': sectores, 'colonias': colonias, 'colonia': seleccion,
    })


@roles_requeridos(*ROLES_FINANCIEROS)
@never_cache
def formulario(request, pk=None):
    colonias = colonias_permitidas(request.user)
    seleccion = _colonia_del_padron(request, colonias)
    permitidos = VehiculoColonia.objects.filter(colonia=seleccion) if seleccion else VehiculoColonia.objects.filter(colonia__in=colonias)
    registro = get_object_or_404(permitidos, pk=pk) if pk else VehiculoColonia()
    form = VehiculoColoniaForm(request.POST if request.method == 'POST' else None, instance=registro)
    form.fields['colonia'].queryset = colonias
    fijar_colonia_formulario(form, request.user)
    if seleccion:
        form.instance.colonia = seleccion
    if pk or seleccion:
        form.fields.pop('colonia', None)
    volver = reverse('padron_vehicular', query={'colonia': seleccion.pk} if seleccion else None)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            registro = form.save()
            registrar_auditoria(usuario=request.user, accion='EDITAR' if pk else 'CREAR', objeto=registro, descripcion='Registro del padrón vehicular de la residencial')
        messages.success(request, 'Registro vehicular guardado.')
        return redirect(volver)
    return render(request, 'accesos/padron_form.html', {'form': form, 'registro': registro, 'volver': volver, 'colonia': seleccion})
