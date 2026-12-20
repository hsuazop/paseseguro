from decimal import Decimal
from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.forms import SetPasswordForm, UsernameField
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from accounts.forms import LoginForm, generar_password_temporal
from accounts.models import User, UsuarioColonia
from core.forms import aplicar_bootstrap
from core.models import registrar_auditoria
from facturacion.services.cuotas import definir_tarifas_vivienda
from residentes.services import enviar_credenciales_residente, registrar_residente
from .excel_residentes import leer_filas, plantilla
from .forms import ColoniaForm, ImportarCasasForm
from .models import Colonia, ImportacionResidentes, importes_vivienda

ROLES = (User.Rol.TESORERO, User.Rol.GUARDIA)


def autorizado(usuario):
    return usuario.is_active and usuario.is_staff and usuario.is_superuser


def exclusivo(vista):
    @never_cache
    @wraps(vista)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("super_login")
        if not autorizado(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return wrapper


class CredencialesForm(LoginForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not autorizado(user):
            raise forms.ValidationError("Se requiere una cuenta de superadministración activa.")


class Acceso(LoginView):
    authentication_form = CredencialesForm
    template_name = "registration/login.html"
    extra_context = {"super_login": True}

    def get_success_url(self):
        return reverse("super_inicio")


class AccesoOperadorForm(forms.ModelForm):
    email = forms.EmailField(label="Correo electrónico", max_length=254)

    class Meta:
        model = User
        fields = ("username", "email")
        field_classes = {"username": UsernameField}
        labels = {"username": "Usuario de ingreso"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)

    def clean(self):
        datos = super().clean()
        if datos.get("email"):
            datos["email"] = datos["email"].lower()
        identificadores = {campo: datos[campo] for campo in ("username", "email") if datos.get(campo)}
        if connection.vendor == "postgresql" and identificadores:
            # Un correo nuevo todavía no tiene fila que bloquear. Ambas vistas guardan
            # dentro de la misma transacción que esta validación.
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT DISTINCT hashtextextended('superadmin.acceso:' || upper(valor), 0) AS llave "
                    "FROM unnest(%s::text[]) AS entrada(valor) ORDER BY llave",
                    [list(identificadores.values())],
                )
                for (llave,) in cursor.fetchall():
                    cursor.execute("SELECT pg_advisory_xact_lock(%s::bigint)", [llave])
        otras = User.objects.exclude(pk=self.instance.pk)
        for campo, valor in identificadores.items():
            if otras.filter(Q(username__iexact=valor) | Q(email__iexact=valor)).exists():
                self.add_error(campo, "Ya está registrado en otra cuenta.")
        return datos


class OperadorForm(AccesoOperadorForm):
    email = forms.EmailField(label="Correo electrónico (obligatorio)", max_length=254, help_text="Enviaremos el usuario y la contraseña temporal a este correo.")
    rol = forms.ChoiceField(label="Función", choices=[(r.value, r.label) for r in ROLES])

    class Meta(AccesoOperadorForm.Meta):
        fields = ("username", "first_name", "last_name", "email", "rol")
        labels = {**AccesoOperadorForm.Meta.labels, "first_name": "Nombre", "last_name": "Apellido"}


class CuotaViviendaForm(forms.Form):
    monto = forms.DecimalField(label="Cuota mensual en lempiras", min_value=Decimal("0.01"), max_digits=12, decimal_places=2)


def asignaciones_gestionables(pk):
    return UsuarioColonia.objects.filter(
        colonia_id=pk, colonia__activa=True, activa=True, usuario__rol__in=ROLES,
        usuario__is_active=True, usuario__is_staff=False, usuario__is_superuser=False,
    )


@exclusivo
def inicio(request):
    residenciales = Colonia.objects.annotate(viviendas=Count("casas", distinct=True)).order_by("nombre")
    return render(request, "superadmin/inicio.html", {"residenciales": residenciales})


@exclusivo
def configurar(request, pk=None):
    colonia = get_object_or_404(Colonia, pk=pk) if pk else Colonia(activa=True)
    form = ColoniaForm(request.POST if request.method == "POST" else None, request.FILES or None, instance=colonia)
    if form.is_valid():
        try:
            with form.guardado_con_imagen():
                colonia = form.save()
                form.guardar_tarifas(request.user)
                registrar_auditoria(usuario=request.user, accion="CONFIGURAR_RESIDENCIAL", objeto=colonia,
                                    descripcion="Superadministración guardó la configuración residencial.")
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else "Otra solicitud modificó esta residencial. Revise el nombre.")
        else:
            messages.success(request, "Configuración guardada.")
            return redirect("super_detalle", pk=colonia.pk)
    return render(request, "superadmin/form.html", {"form": form, "titulo": "Configurar " + colonia.nombre if pk else "Crear residencial"})


@exclusivo
def detalle(request, pk):
    colonia = get_object_or_404(Colonia, pk=pk)
    equipo = User.objects.filter(asignaciones_colonia__colonia=colonia, rol__in=ROLES).annotate(
        acceso_gestionable=Exists(asignaciones_gestionables(pk).filter(usuario_id=OuterRef("pk"))),
    ).order_by("rol", "username")
    return render(request, "superadmin/detalle.html", {
        "colonia": colonia, "tarifas": importes_vivienda(colonia, timezone.localdate()),
        "equipo": equipo,
        "cargas": colonia.importaciones.filter(administrador=request.user).order_by("-pk")[:10],
    })


@exclusivo
@require_http_methods(["GET", "POST"])
@transaction.atomic
def editar_cuota_vivienda(request, pk, tipo):
    enviado = request.method == "POST"
    colonias = Colonia.objects.select_for_update() if enviado else Colonia.objects.all()
    colonia = get_object_or_404(colonias, pk=pk)
    tarifas = importes_vivienda(colonia, timezone.localdate())
    tipo_vivienda = next((opcion for opcion in tarifas if opcion.value.lower() == tipo), None)
    if tipo_vivienda is None:
        raise Http404("Tipo de vivienda no habilitado.")

    form = CuotaViviendaForm(request.POST if enviado else None, initial={"monto": tarifas[tipo_vivienda]})
    aplicar_bootstrap(form)
    if form.is_valid():
        tarifas[tipo_vivienda] = form.cleaned_data["monto"]
        try:
            definir_tarifas_vivienda(colonia, tarifas, request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, f"Cuota mensual guardada para {tipo_vivienda.label.lower()}.")
            return redirect("super_detalle", pk=pk)
    return render(request, "superadmin/cuota_vivienda.html", {"colonia": colonia, "tipo": tipo_vivienda, "form": form})


def avisar(request, usuario, clave, colonia, *, restablecida=False):
    return enviar_credenciales_residente(usuario, clave, colonia, request.build_absolute_uri(reverse("login")), restablecida=restablecida)


@exclusivo
def operador(request, pk, rol=None):
    colonia = get_object_or_404(Colonia, pk=pk, activa=True)
    form = OperadorForm(request.POST if request.method == "POST" else None)
    if rol:
        form.initial["rol"] = rol
        form.fields["rol"].disabled = True
    usuario = None
    try:
        with transaction.atomic():
            if form.is_valid():
                usuario = form.save(commit=False)
                clave = generar_password_temporal(18)
                usuario.set_password(clave)
                usuario.debe_cambiar_password = True
                usuario.save()
                UsuarioColonia.objects.create(usuario=usuario, colonia=colonia)
                registrar_auditoria(usuario=request.user, accion="CREACION_USUARIO", objeto=usuario,
                                    descripcion=f"Alta de {usuario.get_rol_display()} para {colonia.nombre}.")
    except IntegrityError:
        form.add_error("username", "El usuario ya está registrado.")
    else:
        if usuario is not None:
            if avisar(request, usuario, clave, colonia):
                messages.success(request, "Usuario creado. Las credenciales se enviaron a su correo.")
            else:
                messages.error(request, "Usuario creado. El correo falló. Puede reintentar el envío desde el equipo de la residencial.")
            return redirect("super_detalle", pk=pk)
    puesto = rol.lower() if rol else "usuario"
    return render(request, "superadmin/form.html", {"form": form, "titulo": f"Crear {puesto} · {colonia.nombre}"})


def asignacion_operador(pk, usuario_id, *, bloquear, solo_pendiente=False):
    asignaciones = asignaciones_gestionables(pk).select_related("usuario", "colonia")
    if bloquear:
        asignaciones = asignaciones.select_for_update(no_key=True)
    if solo_pendiente:
        asignaciones = asignaciones.filter(usuario__debe_cambiar_password=True)
    return get_object_or_404(asignaciones, usuario_id=usuario_id)


@exclusivo
@require_http_methods(["GET", "POST"])
@transaction.atomic
def editar_acceso(request, pk, usuario_id):
    enviado = request.method == "POST"
    asignacion = asignacion_operador(pk, usuario_id, bloquear=enviado)
    usuario = asignacion.usuario
    form = AccesoOperadorForm(request.POST if enviado else None, instance=usuario)
    if form.is_valid():
        try:
            with transaction.atomic():
                usuario.save(update_fields=["username", "email"])
                registrar_auditoria(usuario=request.user, accion="EDITAR_ACCESO", objeto=usuario,
                                    descripcion=f"Superadministración editó el acceso en {asignacion.colonia.nombre}.")
        except IntegrityError:
            form.add_error(None, "Los datos de acceso entran en conflicto con otra cuenta.")
        else:
            messages.success(request, "Los datos de acceso se guardaron.")
            return redirect("super_detalle", pk=pk)
    return render(request, "superadmin/acceso_form.html", {
        "titulo": "Editar acceso", "form": form, "colonia": asignacion.colonia,
        "operador": usuario, "modo": "editar",
    })


def guardar_clave_temporal(request, asignacion, clave, descripcion):
    usuario = asignacion.usuario
    usuario.set_password(clave)
    usuario.debe_cambiar_password = True
    usuario.save(update_fields=["password", "debe_cambiar_password"])
    registrar_auditoria(usuario=request.user, accion="RESET_PASSWORD", objeto=usuario,
                        descripcion=f"{descripcion} · {asignacion.colonia.nombre}")


@exclusivo
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters("new_password1", "new_password2")
@transaction.atomic
def clave_manual(request, pk, usuario_id):
    enviado = request.method == "POST"
    asignacion = asignacion_operador(pk, usuario_id, bloquear=enviado)
    form = SetPasswordForm(asignacion.usuario, request.POST if enviado else None)
    form.fields["new_password1"].label = "Nueva contraseña temporal"
    form.fields["new_password2"].label = "Confirmar contraseña temporal"
    aplicar_bootstrap(form)
    if form.is_valid():
        guardar_clave_temporal(request, asignacion, form.cleaned_data["new_password1"], "Restablecimiento manual")
        messages.success(request, "Contraseña temporal guardada. El usuario deberá cambiarla al ingresar.")
        return redirect("super_detalle", pk=pk)
    return render(request, "superadmin/acceso_form.html", {
        "titulo": "Restablecer contraseña manualmente", "form": form, "colonia": asignacion.colonia,
        "operador": asignacion.usuario, "modo": "manual",
    })


@transaction.atomic
def restablecer_por_correo(request, pk, usuario_id, *, solo_pendiente=False):
    asignacion = asignacion_operador(pk, usuario_id, bloquear=True, solo_pendiente=solo_pendiente)
    usuario = asignacion.usuario
    if not solo_pendiente and request.POST.get("correo_confirmado") != usuario.email:
        messages.error(request, "El correo de la cuenta cambió. Confirme de nuevo el destinatario.")
        return redirect("super_detalle", pk=pk)
    try:
        validate_email(usuario.email)
    except ValidationError:
        messages.error(request, "Ingresá un correo válido en Editar acceso antes de enviar la contraseña.")
        return redirect("super_detalle", pk=pk)
    clave = generar_password_temporal(18)
    guardar_clave_temporal(request, asignacion, clave, "Restablecimiento por correo")
    if avisar(request, usuario, clave, asignacion.colonia, restablecida=True):
        messages.success(request, "Se envió una nueva contraseña temporal al correo de la cuenta.")
    else:
        transaction.set_rollback(True)
        messages.error(request, "El correo falló. La contraseña anterior sigue vigente.")
    return redirect("super_detalle", pk=pk)


@exclusivo
@require_POST
def clave_correo(request, pk, usuario_id):
    return restablecer_por_correo(request, pk, usuario_id)


@exclusivo
@require_POST
def reenviar(request, pk, usuario_id):
    return restablecer_por_correo(request, pk, usuario_id, solo_pendiente=True)


@exclusivo
def descargar(request, pk):
    colonia = get_object_or_404(Colonia, pk=pk)
    respuesta = HttpResponse(plantilla(colonia), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    respuesta["Content-Disposition"] = f'attachment; filename="residentes-{colonia.pk}.xlsx"'
    return respuesta


@exclusivo
def importar(request, pk):
    colonia = get_object_or_404(Colonia, pk=pk, activa=True)
    form = ImportarCasasForm(request.POST if request.method == "POST" else None, request.FILES or None)
    if form.is_valid():
        try:
            filas = leer_filas(form.cleaned_data["archivo"], colonia)
        except ValidationError as exc:
            form.add_error("archivo", exc)
        else:
            carga = ImportacionResidentes.objects.create(colonia=colonia, administrador=request.user, filas=filas, total=len(filas))
            return redirect("super_carga", pk=pk, carga_id=carga.pk)
    return render(request, "superadmin/importar.html", {"form": form, "colonia": colonia})


@exclusivo
def carga(request, pk, carga_id):
    registro = get_object_or_404(ImportacionResidentes, pk=carga_id, colonia_id=pk, administrador=request.user)
    return render(request, "superadmin/carga.html", {"carga": registro, "sin_aviso": User.objects.filter(pk__in=registro.sin_aviso, responsable__casas_actuales__colonia_id=pk).select_related("responsable").distinct(), "continuar": request.GET.get("continuar") == "1"})


@exclusivo
@require_POST
def procesar(request, pk, carga_id):
    bloqueada = ImportacionResidentes.objects.select_for_update()
    destino = reverse("super_carga", args=[pk, carga_id])
    try:
        with transaction.atomic():
            registro = get_object_or_404(bloqueada, pk=carga_id, colonia_id=pk, colonia__activa=True, administrador=request.user)
            if registro.procesadas == registro.total:
                return redirect(destino)
            fila = registro.filas[registro.procesadas]
            casa, clave = registrar_residente(colonia=registro.colonia, usuario=request.user, datos=fila["datos"])
            usuario = casa.responsable_actual.usuario
            registro.procesadas += 1
            registro.iniciada = True
            registro.sin_aviso.append(usuario.pk)
            if registro.procesadas == registro.total:
                registro.filas = []
            registro.save()
    except (ValidationError, IntegrityError) as exc:
        detalle_error = " ".join(exc.messages) if isinstance(exc, ValidationError) else "La identidad, el usuario o la vivienda ya están registrados."
        messages.error(request, f"Fila {fila['numero']}. {detalle_error} Se conservaron las filas anteriores.")
        return redirect(destino)
    if usuario.email and avisar(request, usuario, clave, registro.colonia):
        with transaction.atomic():
            registro = bloqueada.get(pk=carga_id)
            registro.sin_aviso = [uid for uid in registro.sin_aviso if uid != usuario.pk]
            registro.save(update_fields=["sin_aviso"])
    return redirect(destino + "?continuar=1")
