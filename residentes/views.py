from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.db.models import Prefetch, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib.auth.decorators import login_required

from accounts.models import User
from accounts.permissions import ROLES_GESTION, colonias_permitidas, roles_requeridos
from colonias.models import Casa, VILLA_OLIMPICA
from facturacion.models import AplicacionPago, CuentaPagoColonia, CuotaMensual
from facturacion.services import obtener_saldo_casa
from django.utils import timezone
from core.pagination import paginar

from .access import casa_del_residente, responsable_del_usuario
from .forms import PerfilResidenteForm, ResponsableForm
from .models import RegistroPublico, Responsable
from .services import registrar_residente, enviar_credenciales_residente


def _responsables_permitidos(user):
    if user.es_superadmin:
        return Responsable.objects.all()
    return Responsable.objects.filter(
        Q(casas_actuales__colonia__in=colonias_permitidas(user)) | Q(creado_por=user, casas_actuales__isnull=True)
    ).distinct()


@roles_requeridos(*ROLES_GESTION)
def responsables_lista(request):
    viviendas = Casa.objects.filter(colonia__in=colonias_permitidas(request.user)).select_related("colonia")
    responsables = _responsables_permitidos(request.user).select_related("usuario").prefetch_related(
        Prefetch("casas_actuales", queryset=viviendas, to_attr="viviendas_visibles"),
    )
    buscar = request.GET.get("q", "").strip()
    if buscar:
        responsables = responsables.filter(
            Q(nombre_completo__icontains=buscar) | Q(identidad__icontains=buscar) | Q(telefono__icontains=buscar)
        )
    page_obj = paginar(request, responsables)
    return render(request, "residentes/responsables_lista.html", {"responsables": page_obj, "page_obj": page_obj, "buscar": buscar})


@roles_requeridos(*ROLES_GESTION)
@never_cache
def responsable_crear(request, colonia_id=None):
    permitidas = colonias_permitidas(request.user).filter(activa=True)
    seleccion = request.GET.get("colonia")
    titulo = "Registrar residente"
    if colonia_id is not None:
        residencial = get_object_or_404(permitidas, pk=colonia_id)
        permitidas = permitidas.filter(pk=residencial.pk)
        seleccion = residencial.pk
        titulo = f"Registrar residente · {residencial.nombre}"
    form = ResponsableForm(request.POST if request.method == "POST" else None, colonias=permitidas,
                           initial={"colonia": seleccion}, colonia_fija=colonia_id is not None)
    if form.is_valid():
        datos = form.cleaned_data
        colonia = datos["colonia"]
        try:
            casa, temporal = registrar_residente(colonia=colonia, usuario=request.user, datos=datos,
                                                 crear_usuario=datos["crear_usuario"], activo=datos["activo"])
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else "La vivienda, la identidad o el usuario ya están registrados.")
        else:
            responsable = casa.responsable_actual
            enviado = bool(temporal and responsable.correo) and enviar_credenciales_residente(
                responsable.usuario, temporal, colonia, request.build_absolute_uri(reverse("login")),
            )
            return render(request, "residentes/responsable_creado.html", {
                "responsable": responsable, "casa": casa, "password_temporal": temporal, "enviado": enviado,
                "colonia_id": colonia_id,
            })
    return render(request, "residentes/responsable_alta.html", {"form": form, "titulo": titulo})


@roles_requeridos(*ROLES_GESTION)
def responsable_detalle(request, pk):
    responsable = get_object_or_404(_responsables_permitidos(request.user).select_related("usuario"), pk=pk)
    casas = responsable.casas_actuales.filter(colonia__in=colonias_permitidas(request.user)).select_related("colonia")
    return render(request, "residentes/responsable_detalle.html", {"responsable": responsable, "casas": casas})


def _responsable_actual(user):
    return responsable_del_usuario(user)


def _casa_residente(user, pk):
    return casa_del_residente(user, pk)


def _cuentas_para_vigilancia(responsable, colonia):
    if not colonia or colonia.nombre != VILLA_OLIMPICA:
        return []
    cuentas = CuentaPagoColonia.objects.filter(colonia=colonia, activa=True).filter(
        Q(banco__iexact="BAC") | Q(banco__iexact="Ficohsa")
    )
    return sorted(cuentas, key=lambda c: (
        c.banco.upper() != responsable.banco, c.numero_cuenta != responsable.numero_cuenta, c.banco, c.pk,
    ))


def mi_cuenta(request):
    if not request.user.is_authenticated:
        return redirect("login")
    if request.user.rol != User.Rol.RESIDENTE and not request.user.es_superadmin:
        raise PermissionDenied
    responsable = _responsable_actual(request.user)
    casas = responsable.casas_actuales.filter(activa=True, colonia__in=colonias_permitidas(request.user)).select_related("colonia")
    resumen = [{"casa": casa, "saldo": obtener_saldo_casa(casa)} for casa in casas]
    if len(resumen) == 1:
        return redirect("portal_residente", casa_id=resumen[0]["casa"].pk)
    registro = getattr(responsable, "registropublico", None)
    if not resumen and registro and not registro.confirmado and registro.colonia.activa:
        return redirect("portal_inscripcion")
    colonia = casas[0].colonia if resumen else (registro.colonia if registro and not registro.confirmado else None)
    return render(request, "residentes/mi_cuenta.html", {
        "responsable": responsable, "propiedades": resumen, "cuentas_vigilancia": _cuentas_para_vigilancia(responsable, colonia),
    })


@login_required
def portal_inscripcion(request, seccion="inicio"):
    if request.user.rol != User.Rol.RESIDENTE:
        raise PermissionDenied
    responsable = _responsable_actual(request.user)
    registro = RegistroPublico.objects.filter(
        responsable=responsable, confirmado=False, colonia__activa=True,
    ).select_related("colonia", "adjunto").first()
    if not registro:
        return redirect("mi_cuenta")
    if seccion == "perfil":
        return _perfil(request, responsable, registro=registro)
    if seccion == "comprobante":
        from .registro_publico import comprobante_pendiente
        return comprobante_pendiente(request, registro)
    contexto = {"registro": registro, "responsable": responsable,
                "cuentas_vigilancia": _cuentas_para_vigilancia(responsable, registro.colonia)}
    plantilla = "portal/inicio.html" if seccion == "inicio" else "portal/estado_inscripcion.html"
    return render(request, plantilla, contexto)


def mi_cuenta_casa(request, casa_id):
    if not request.user.is_authenticated:
        return redirect("login")
    casa = _casa_residente(request.user, casa_id)
    responsable = _responsable_actual(request.user)
    try:
        anio = int(request.GET.get('anio', timezone.localdate().year))
        if not 2020 <= anio <= 9999:
            raise ValueError()
    except (ValueError, TypeError):
        anio = timezone.localdate().year
    cuotas_qs = responsable.cuotas.filter(colonia=casa.colonia, anio=anio).exclude(
        estado=CuotaMensual.Estado.ANULADA
    )
    cuotas_map = {c.mes: c for c in cuotas_qs}
    hoy = timezone.localdate()
    cuotas = [{"numero": numero, "nombre": nombre, "cuota": cuotas_map.get(numero),
               "futura": (anio, numero) > (hoy.year, hoy.month)} for numero, nombre in CuotaMensual.MESES]
    saldo_total = obtener_saldo_casa(casa)
    pagado_anio = AplicacionPago.objects.filter(
        cuota_mensual__responsable=responsable,
        cuota_mensual__colonia=casa.colonia,
        cuota_mensual__anio=anio,
        pago__anulado=False,
    ).aggregate(total=Sum("monto_aplicado"))["total"] or Decimal("0")
    anios = list(
        responsable.cuotas.filter(colonia=casa.colonia).values_list("anio", flat=True).distinct().order_by("-anio")
    )
    if anio not in anios:
        anios.append(anio)
    pagos = responsable.pagos.filter(colonia=casa.colonia, anulado=False).prefetch_related("aplicaciones")[:20]
    return render(request, "residentes/estado_cuenta.html", {
        "casa": casa, "cuotas": cuotas, "anio": anio, "anios": sorted(anios, reverse=True),
        "saldo_total": saldo_total, "pagado_anio": pagado_anio, "pagos": pagos,
    })


@login_required
def portal_residente(request, casa_id):
    if request.user.rol != User.Rol.RESIDENTE and not request.user.es_superadmin:
        raise PermissionDenied
    casa = _casa_residente(request.user, casa_id)
    responsable = _responsable_actual(request.user)
    hoy = date.today()
    cuotas_anio = responsable.cuotas.filter(colonia=casa.colonia, anio=hoy.year).exclude(
        estado=CuotaMensual.Estado.ANULADA
    )
    pagado_anio = AplicacionPago.objects.filter(
        cuota_mensual__in=cuotas_anio,
        pago__anulado=False,
    ).aggregate(total=Sum("monto_aplicado"))["total"] or Decimal("0")

    from comunidad.models import Comunicado, SolicitudMensaje
    from facturacion.models import ComprobantePago
    from reservas.models import Reserva
    from visitas.models import Visita, RegistroAcceso

    ultimo_mes_pagado = responsable.cuotas.filter(
        colonia=casa.colonia, estado=CuotaMensual.Estado.PAGADA,
    ).order_by("-anio", "-mes").first()

    contexto = {
        "casa": casa,
        "responsable": responsable,
        "saldo_total": obtener_saldo_casa(casa),
        "pagado_anio": pagado_anio,
        "ultimo_mes_pagado": ultimo_mes_pagado,
        "cuentas_vigilancia": _cuentas_para_vigilancia(responsable, casa.colonia),
        "visitas_activas": Visita.objects.filter(casa=casa, activa=True, fecha_inicio__date__gte=hoy).count(),
        "ingresos_visitas": RegistroAcceso.objects.filter(
            visita__casa=casa, visita__creado_por=request.user, datos_ingreso__usuario_residente_id=request.user.pk,
        ).order_by("-created_at", "-pk")[:3],
        "solicitudes_pendientes": SolicitudMensaje.objects.filter(casa=casa).exclude(
            estado=SolicitudMensaje.Estado.RESUELTO
        ).count(),
        "comprobantes_pendientes": ComprobantePago.objects.filter(
            casa=casa, estado=ComprobantePago.Estado.PENDIENTE
        ).count(),
        "reservas_pendientes": Reserva.objects.filter(casa=casa, estado=Reserva.Estado.PENDIENTE).count(),
        "comunicados": Comunicado.objects.filter(colonia=casa.colonia, activo=True)[:3],
    }
    return render(request, "portal/inicio.html", contexto)


@login_required
def configurar_perfil(request, casa_id):
    if request.user.rol != User.Rol.RESIDENTE and not request.user.es_superadmin:
        raise PermissionDenied
    casa = _casa_residente(request.user, casa_id)
    return _perfil(request, _responsable_actual(request.user), casa=casa)


def _perfil(request, responsable, *, casa=None, registro=None):
    form = PerfilResidenteForm(
        request.POST or None,
        usuario=request.user,
        responsable=responsable,
    )
    if request.method == "POST" and form.guardar(request):
        messages.success(request, "Tu información fue actualizada.")
        if registro:
            return redirect("perfil_inscripcion")
        return redirect("configurar_perfil", casa_id=casa.pk)
    return render(request, "portal/configuracion.html", {"casa": casa, "registro": registro, "form": form})
