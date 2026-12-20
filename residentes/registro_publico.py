from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accesos.forms import VehiculoForm
from accesos.models import Vehiculo
from accounts.models import User
from accounts.permissions import ROLES_FINANCIEROS, colonia_actual, roles_requeridos
from colonias.models import Casa, Colonia, TipoVivienda, VILLA_OLIMPICA, importes_vivienda
from core.models import registrar_auditoria
from facturacion.forms import ComprobanteAltaPublicaForm, DatosComprobanteForm
from facturacion.models import ComprobanteCuota, ComprobantePago
from facturacion.services.cuotas import (
    asegurar_cuota, calendario_comprobante, clasificar_vivienda, cuotas_casa_primer_pago, validar_monto_meses, validar_orden_comprobante,
)
from .forms import RegistrarResidenteForm
from .models import ComprobanteInscripcion, RegistroPublico, Responsable
from .services import asignar_responsable, crear_usuario_residente, enviar_credenciales_residente, obtener_vivienda_alta

AVISO_CASA = "El registro está cerrado porque Villa Olímpica aún no tiene una cuota de Casa habilitada. Comunícate con Tesorería."
AVISO_CORREO_REQUERIDO = "Ingresa tu correo electrónico para registrarte."


def _villa_con_registro(*, bloquear=False):
    nombres = Q(nombre__iexact=VILLA_OLIMPICA) | Q(nombre__iexact="Residencial Villa Olimpica")
    colonias = Colonia.objects.filter(nombres, activa=True)
    if bloquear:
        colonias = colonias.select_for_update()
    candidatas = list(colonias.order_by("pk")[:2])
    if len(candidatas) != 1:
        raise Http404("El registro público de Villa Olímpica no está disponible.")
    return candidatas[0]


class FormularioPublico(RegistrarResidenteForm):
    correo = forms.EmailField(
        label="Correo electrónico (obligatorio)", max_length=150,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
        error_messages={"required": AVISO_CORREO_REQUERIDO},
        help_text="Este correo será tu usuario para ingresar al portal. Aquí recibirás tu contraseña.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tipos = self.fields.pop("tipo_vivienda")
        self.aviso_casa = "" if tipos.valid_value(TipoVivienda.CASA) else AVISO_CASA

    def clean(self):
        datos = super().clean()
        if self.aviso_casa:
            raise forms.ValidationError(self.aviso_casa)
        return datos

    def clean_correo(self):
        return self.cleaned_data["correo"].lower()

    def clean_codigo_casa(self):
        codigo = " ".join(self.cleaned_data["codigo_casa"].splitlines())
        if codigo and Casa.objects.filter(colonia=self.colonia, codigo__iexact=codigo).exists():
            raise forms.ValidationError("Esta casa ya está registrada. Verifica su descripción o contacta a Tesorería.")
        return codigo

    def clean_identidad(self):
        return self.cleaned_data["identidad"] or None


class ComprobantePublicoForm(DatosComprobanteForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        anio = self.initial["anio"]
        self.anios_sugeridos = (anio, anio + 1)
        self.anios_calendario = range(self.fields["anio"].min_value, anio + 2)
        self.fields["anio"].widget.attrs["list"] = "anios-comprobante"


def comprobante_pendiente(request, registro):
    form = ComprobantePublicoForm(request.POST if request.method == "POST" else None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                actual = RegistroPublico.objects.select_for_update().get(pk=registro.pk, responsable__usuario=request.user)
                if actual.confirmado:
                    messages.info(request, "Tu casa ya fue confirmada. Envía el comprobante desde tu portal.")
                    return redirect("mi_cuenta")
                if not ComprobanteInscripcion.objects.filter(registro=actual).exists():
                    responsable = actual.responsable
                    ComprobanteInscripcion.objects.create(registro=actual, banco=responsable.banco,
                                                         numero_cuenta=responsable.numero_cuenta, **form.cleaned_data)
        except OSError:
            form.add_error("archivo", "No se pudo guardar el archivo. Vuelve a adjuntarlo.")
        else:
            messages.success(request, "Tu comprobante quedó pendiente de revisión.")
            return redirect("estado_inscripcion")
    return render(request, "portal/comprobante_inscripcion.html", {"registro": registro, "form": form})


@transaction.atomic
def inscribir(colonia, datos, vehiculo, comprobante=None):
    if _villa_con_registro(bloquear=True).pk != colonia.pk:
        raise ValidationError("La residencial no tiene registro público habilitado.")
    if TipoVivienda.CASA not in importes_vivienda(colonia, timezone.localdate()):
        raise ValidationError(AVISO_CASA, code="casa_deshabilitada")
    correo = (datos.get("correo") or "").strip().lower()
    if not correo:
        raise ValidationError(AVISO_CORREO_REQUERIDO, code="correo_requerido")
    if User.objects.filter(Q(username__iexact=correo) | Q(email__iexact=correo)).exists():
        raise ValidationError("Ya existe una cuenta con estos datos. Si necesitas ayuda para ingresar, contacta a Tesorería.")
    responsable = Responsable(
        nombre_completo=datos["nombre_completo"], identidad=datos["identidad"],
        telefono=datos["telefono"], correo=correo,
        etapa_sector=datos.get("etapa_sector", 1),
        banco=datos["banco"], numero_cuenta=datos["numero_cuenta"],
    )
    responsable.full_clean()
    responsable.save()
    usuario, clave = crear_usuario_residente(responsable)
    casa = obtener_vivienda_alta(colonia, datos, permitir_existente=False)
    registro = RegistroPublico.objects.create(colonia=colonia, responsable=responsable,
                                             descripcion_casa=casa.codigo, vehiculo=vehiculo)
    _confirmar_casa(registro, casa, comprobante=comprobante, tipo_vivienda=TipoVivienda.CASA)
    return usuario, clave


@never_cache
@require_http_methods(["GET", "POST"])
def registro_residencial(request, con_comprobante=False):
    colonia = _villa_con_registro()
    datos = request.POST if request.method == "POST" else None
    form = FormularioPublico(datos, colonia=colonia)
    agregar = bool(datos and datos.get("agregar_vehiculo") == "1")
    vehiculo = VehiculoForm(datos if agregar else None, prefix="vehiculo")
    comprobante = ComprobanteAltaPublicaForm(
        datos, request.FILES or None, prefix="pago", colonia=colonia,
        mes_sugerido=date(2026, 11, 1),
    ) if con_comprobante else None
    pagina = request.resolver_match.url_name
    clave_resultado = f"resultado_{pagina}"
    if form.is_valid() and (not agregar or vehiculo.is_valid()) and (comprobante is None or comprobante.is_valid()):
        try:
            usuario, clave = inscribir(colonia, form.cleaned_data, vehiculo.cleaned_data if agregar else {},
                                       comprobante.cleaned_data if con_comprobante else None)
        except (ValidationError, IntegrityError) as exc:
            if getattr(exc, "code", None) == "casa_deshabilitada":
                form.aviso_casa = AVISO_CASA
            else:
                form.add_error(None, "No se pudo completar el registro con estos datos. Si ya tienes una cuenta, contacta a Tesorería.")
        except OSError:
            form.add_error(None, "No se pudo guardar el archivo. Vuelve a adjuntarlo y envía el formulario de nuevo.")
        else:
            enviado = enviar_credenciales_residente(
                usuario, clave, colonia, request.build_absolute_uri(reverse("login")),
            )
            request.session[clave_resultado] = {"enviado": enviado, "fallo_correo": not enviado}
            return redirect(pagina)
    return render(request, "residentes/registro_publico.html", {
        "form": form, "colonia": colonia, "agregar_vehiculo": agregar, "form_vehiculo": vehiculo,
        "comprobante": comprobante,
        "resultado": request.session.pop(clave_resultado, None) if request.method == "GET" else None,
    })


@roles_requeridos(*ROLES_FINANCIEROS)
def inscripciones(request):
    _, colonia = colonia_actual(request)
    pendientes = RegistroPublico.objects.filter(colonia=colonia, confirmado=False).select_related("responsable", "adjunto").order_by("pk")
    return render(request, "residentes/inscripciones.html", {"pendientes": pendientes, "colonia": colonia})


def cuotas_primer_comprobante(casa, periodos, usuario):
    historial = casa.cuotas.all()
    calendario = calendario_comprobante(historial)
    if historial.exists():
        validar_orden_comprobante(periodos, calendario)
        return [asegurar_cuota(casa=casa, anio=a, mes=m, usuario=usuario) for a, m in periodos]

    primero = periodos[0][0] * 12 + periodos[0][1] - 1
    actual = calendario["actual"]
    ComprobanteAltaPublicaForm.validar_primer_mes(primero, calendario)
    validar_orden_comprobante(periodos, {**calendario, "primero": primero})
    ultimo = periodos[-1][0] * 12 + periodos[-1][1] - 1
    tarifas = cuotas_casa_primer_pago(casa.colonia, primero, max(ultimo, actual))
    seleccionadas = []
    for periodo, tarifa in tarifas.items():
        if tarifa is None:
            if periodo <= ultimo:
                raise ValidationError("Uno de los meses seleccionados no tiene cuota de Casa habilitada.")
            continue
        anio, indice_mes = divmod(periodo, 12)
        cuota = asegurar_cuota(casa=casa, anio=anio, mes=indice_mes + 1, usuario=usuario, monto_inicial=tarifa)
        if periodo <= ultimo:
            seleccionadas.append(cuota)
    return seleccionadas


@transaction.atomic
def activar_inscripcion(pk, *, comprobante=None, tipo_vivienda=None, usuario_gestor=None, codigo_verificado=None):
    item = RegistroPublico.objects.select_for_update().get(pk=pk)
    if item.confirmado:
        return
    colonia = Colonia.objects.select_for_update().get(pk=item.colonia_id, activa=True)
    codigo = item.descripcion_casa if codigo_verificado is None else codigo_verificado.strip()
    if not codigo or len(codigo) > 255:
        raise ValidationError("Indica una descripción de casa de hasta 255 caracteres.")
    if usuario_gestor is None:
        if colonia.pk != _villa_con_registro().pk or Casa.objects.filter(colonia=colonia, codigo__iexact=codigo).exists():
            raise ValidationError("No se puede dar de alta esta casa automáticamente.")
        casa = Casa.objects.create(colonia=colonia, codigo=codigo, numero=codigo)
    else:
        casa, _ = Casa.objects.select_for_update().get_or_create(colonia=colonia, codigo=codigo, defaults={"numero": codigo})
        if not casa.activa or casa.responsable_actual_id:
            raise ValidationError("Esta casa ya tiene responsable o está inactiva.")
    _confirmar_casa(item, casa, comprobante=comprobante, tipo_vivienda=tipo_vivienda, usuario_gestor=usuario_gestor)


def _confirmar_casa(item, casa, *, comprobante=None, tipo_vivienda=None, usuario_gestor=None):
    colonia = casa.colonia
    responsable = item.responsable
    actor = usuario_gestor or responsable.usuario
    asignar_responsable(casa=casa, responsable=responsable, usuario=actor)
    if tipo_vivienda:
        clasificar_vivienda(casa, tipo_vivienda, actor)
    if item.vehiculo:
        auto = Vehiculo(casa=casa, colonia=colonia, responsable=responsable, **item.vehiculo)
        auto.full_clean()
        auto.save()
    cuotas = []
    if comprobante:
        comprobante = comprobante.copy()
        periodos = comprobante.pop("periodos", [])
        if periodos:
            cuotas = cuotas_primer_comprobante(casa, periodos, actor)
            validar_monto_meses(comprobante["monto"], [cuota.saldo for cuota in cuotas])
        adjunto = ComprobanteInscripcion.objects.create(registro=item, banco=responsable.banco,
                                                        numero_cuenta=responsable.numero_cuenta, **comprobante)
    else:
        adjunto = getattr(item, "adjunto", None)
    if adjunto:
        recibo = ComprobantePago.objects.create(
            casa=casa, colonia=colonia, responsable=responsable, enviado_por=responsable.usuario,
            archivo=adjunto.archivo.name, monto=adjunto.monto, metodo_pago=adjunto.metodo_pago,
            banco=adjunto.banco, numero_cuenta=adjunto.numero_cuenta,
            fecha_pago=timezone.localdate(adjunto.created_at), comentario=adjunto.comentario,
            periodos_solicitados=[{"anio": c.anio, "mes": c.mes} for c in cuotas] or [{"anio": adjunto.anio, "mes": adjunto.mes}],
        )
        ComprobanteCuota.objects.bulk_create([ComprobanteCuota(comprobante=recibo, cuota=c) for c in cuotas])
        registrar_auditoria(usuario=actor, accion="ENVIO_COMPROBANTE", objeto=recibo,
                            descripcion="Comprobante recibido durante el registro público del residente.")
    item.confirmado = True
    item.save(update_fields=["confirmado", "updated_at"])
    registrar_auditoria(usuario=actor, accion="CONFIRMAR_REGISTRO", objeto=item,
                        descripcion="Activación de la casa desde el registro público." if usuario_gestor is None
                                    else "Tesorería confirmó la casa del residente.")


@roles_requeridos(*ROLES_FINANCIEROS)
@require_POST
def confirmar_inscripcion(request, pk):
    _, colonia = colonia_actual(request)
    item = get_object_or_404(RegistroPublico, pk=pk, colonia=colonia, confirmado=False)
    try:
        activar_inscripcion(item.pk, usuario_gestor=request.user, codigo_verificado=request.POST.get("codigo_casa", ""))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    except IntegrityError:
        messages.error(request, "La casa o la placa ya está registrada. Revisa la asignación.")
    else:
        messages.success(request, "Casa confirmada.")
    return redirect("inscripciones_publicas")
