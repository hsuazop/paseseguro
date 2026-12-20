from datetime import timedelta
import json
import logging
from smtplib import SMTPException

from django import forms
from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from core.models import registrar_auditoria
from residentes.services import generar_clave_residente
from .models import RecuperacionClave, User


VIGENCIA = timedelta(minutes=30)
ESPERA_REENVIO = timedelta(minutes=5)


class FormularioCorreo(forms.Form):
    correo = forms.EmailField(label="Correo electrónico", widget=forms.EmailInput(attrs={
        "class": "form-control", "autocomplete": "email", "autocapitalize": "none", "spellcheck": "false",
    }))


def _correo_registrado(usuario):
    if usuario.email:
        return usuario.email.strip()
    if usuario.es_residente_portal:
        ficha = getattr(usuario, "responsable", None)
        if ficha and ficha.activo:
            return ficha.correo.strip()
    return ""


def _firma_cuenta(usuario, correo):
    estado = json.dumps([usuario.pk, usuario.password, usuario.username, correo.casefold(),
                         usuario.rol, usuario.is_staff, usuario.is_superuser])
    return salted_hmac("accounts.restablecer_password", estado, algorithm="sha256").hexdigest()


@transaction.atomic
def _enviar_clave(usuario_id, correo_solicitado, enlace):
    usuario = User.objects.select_for_update().filter(pk=usuario_id, is_active=True).first()
    if not usuario or not usuario.has_usable_password():
        return
    correo = _correo_registrado(usuario)
    if not correo or correo.casefold() != correo_solicitado.casefold():
        return
    ahora = timezone.now()
    firma = _firma_cuenta(usuario, correo)
    if RecuperacionClave.objects.filter(usuario=usuario, firma_cuenta=firma, creada_en__gt=ahora - ESPERA_REENVIO).exists():
        return
    clave = generar_clave_residente()
    RecuperacionClave.objects.update_or_create(usuario=usuario, defaults={
        "clave_hash": make_password(clave), "firma_cuenta": firma,
        "creada_en": ahora, "expira_en": ahora + VIGENCIA,
    })
    mensaje = (
        f"Hola, {usuario.nombre_completo}.\n\n"
        f"Para ingresar a Residencial Segura, usá estos datos:\n"
        f"Usuario: {usuario.username}\nContraseña: {clave}\n\n"
        f"Iniciar sesión: {enlace}\n\n"
        "Tenés 30 minutos para usar esta contraseña por primera vez. Al ingresar, quedará como tu contraseña. "
        "Si no pediste el cambio, podés ignorar este correo y seguir usando tu contraseña actual.\n\nResidencial Segura"
    )
    if send_mail("Tu nueva contraseña de Residencial Segura", mensaje, settings.DEFAULT_FROM_EMAIL, [correo]) != 1:
        raise SMTPException("El servidor no aceptó el correo de recuperación.")


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def restablecer_password(request):
    form = FormularioCorreo(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        correo = form.cleaned_data["correo"]
        cuentas = User.objects.filter(is_active=True).filter(
            Q(email__iexact=correo) |
            Q(email="", rol=User.Rol.RESIDENTE, is_staff=False, is_superuser=False,
              responsable__activo=True, responsable__correo__iexact=correo)
        ).values_list("pk", flat=True)
        enlace = request.build_absolute_uri(reverse("login"))
        for usuario_id in cuentas:
            try:
                _enviar_clave(usuario_id, correo, enlace)
            except (SMTPException, OSError):
                logging.getLogger(__name__).warning("El servicio de correo no pudo entregar una clave de recuperación.")
        return redirect(reverse("restablecer_password", query={"enviado": "1"}))
    return render(request, "accounts/restablecer_password.html", {
        "form": form, "enviado": request.method != "POST" and request.GET.get("enviado") == "1",
    })


class ClaveRecibidaBackend(ModelBackend):
    """Canjea la clave enviada una sola vez, conservando la anterior hasta el primer ingreso."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username or not password or len(password) != 8:
            return None
        pendiente = RecuperacionClave.objects.filter(
            usuario__username=username, usuario__is_active=True, expira_en__gt=timezone.now(),
        ).first()
        if not pendiente or not check_password(password, pendiente.clave_hash):
            return None
        with transaction.atomic():
            usuario = User.objects.select_for_update().filter(pk=pendiente.usuario_id, is_active=True).first()
            if not usuario or not usuario.has_usable_password():
                return None
            correo = _correo_registrado(usuario)
            if not correo or not constant_time_compare(pendiente.firma_cuenta, _firma_cuenta(usuario, correo)):
                return None
            canjeadas, _ = RecuperacionClave.objects.filter(
                usuario=usuario, clave_hash=pendiente.clave_hash, expira_en__gt=timezone.now(),
            ).delete()
            if not canjeadas:
                return None
            usuario.set_password(password)
            usuario.save(update_fields=["password"])
            registrar_auditoria(usuario=usuario, accion="RESET_PASSWORD_CORREO", objeto=usuario,
                                descripcion="El usuario ingresó con la contraseña enviada a su correo.")
        return usuario
