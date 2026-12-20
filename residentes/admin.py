from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from accounts.permissions import colonias_permitidas
from colonias.models import Casa, Colonia
from .services import asignar_responsable, crear_usuario_residente, enviar_credenciales_residente, obtener_vivienda_alta
from core.admin_utils import BaseAdmin, ReadOnlyAdmin
from .forms import CamposDireccionForm, ResponsableAdminForm

from .models import CasaResponsable, ComprobanteInscripcion, RegistroPublico, Responsable


@admin.register(RegistroPublico)
class RegistroPublicoAdmin(ReadOnlyAdmin):
    list_display = ("responsable", "colonia", "descripcion_casa", "confirmado")
    search_fields = ("responsable__nombre_completo", "descripcion_casa")
    list_filter = ("confirmado", "colonia")


@admin.register(ComprobanteInscripcion)
class ComprobanteInscripcionAdmin(ReadOnlyAdmin):
    list_display = ("archivo", "anio", "mes", "monto")
    search_fields = ("registro__responsable__nombre_completo", "registro__descripcion_casa")


class AltaResponsableAdminForm(CamposDireccionForm, ResponsableAdminForm):
    colonia = forms.ModelChoiceField(label="Residencial", queryset=Colonia.objects.none(), required=False)
    codigo_casa = forms.CharField(label="Referencia de la vivienda (opcional)", required=False,
                                  max_length=Casa._meta.get_field("codigo").max_length)

    def clean(self):
        datos = super().clean()
        if not datos.get("colonia") and any(datos.get(c) for c in ("codigo_casa", "calle", "avenida", "bloque", "numero")):
            self.add_error("colonia", "Seleccione la residencial donde se encuentra la vivienda.")
        return datos


@admin.register(Responsable)
class ResponsableAdmin(BaseAdmin):
    form = ResponsableAdminForm

    def get_fieldsets(self, request, obj=None):
        grupos = super().get_fieldsets(request, obj)
        if obj is None and request.user.has_perms(("colonias.add_casa", "residentes.add_casaresponsable")):
            return (*grupos, ("Vivienda (opcional)", {
                "fields": ("colonia", "codigo_casa", "calle", "avenida", "bloque", "numero"),
                "description": "Seleccione la residencial para asignarle una vivienda al residente.",
            }))
        return grupos

    def get_form(self, request, obj=None, **kwargs):
        if obj is None and request.user.has_perms(("colonias.add_casa", "residentes.add_casaresponsable")):
            kwargs["form"] = AltaResponsableAdminForm
        form = super().get_form(request, obj, **kwargs)
        if "colonia" in form.base_fields:
            form.base_fields["colonia"] = forms.ModelChoiceField(
                label="Residencial", queryset=colonias_permitidas(request.user).filter(activa=True), required=False,
            )
        return form

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change and (elegida := form.cleaned_data.get("colonia")):
            colonia = Colonia.objects.select_for_update().filter(pk=elegida.pk, activa=True).first()
            if not colonia:
                raise ValidationError("La residencial ya no está activa.")
            casa = obtener_vivienda_alta(colonia, form.cleaned_data,
                                         permitir_existente=request.user.has_perm("colonias.change_casa"))
            asignar_responsable(casa=casa, responsable=obj, usuario=request.user)

    def add_view(self, request, form_url="", extra_context=None):
        try:
            return super().add_view(request, form_url, extra_context)
        except (ValidationError, IntegrityError) as exc:
            messages.error(request, " ".join(exc.messages) if isinstance(exc, ValidationError) else "La identidad o el usuario ya están registrados.")
            return redirect(request.path)

    def response_add(self, request, obj, post_url_continue=None):
        if obj.usuario_id or not obj.activo or not request.user.has_perm("accounts.add_user"):
            return super().response_add(request, obj, post_url_continue)
        usuario, temporal = crear_usuario_residente(obj)
        datos = {"responsable": obj, "password_temporal": temporal, "enviado": False}
        if usuario.email:
            enlace = request.build_absolute_uri(reverse("login"))
            def notificar():
                datos["enviado"] = enviar_credenciales_residente(usuario, temporal, None, enlace)
            transaction.on_commit(notificar)
        return TemplateResponse(request, "residentes/responsable_creado.html", datos)

    list_display = ("nombre_completo", "etapa_sector", "identidad", "telefono", "correo", "usuario", "activo")
    search_fields = ("nombre_completo", "identidad", "telefono", "correo", "usuario__username")
    list_filter = ("activo",)
    autocomplete_fields = ("usuario", "creado_por")
    list_select_related = ("usuario",)
    fieldsets = (("Datos personales", {"fields": ("nombre_completo", "identidad", "etapa_sector", "activo")}),
                 ("Contacto", {"fields": ("telefono", "correo")}),
                 ("Datos del pago", {"fields": ("banco", "numero_cuenta")}),
                 ("Cuenta y registro", {"fields": ("usuario", "creado_por", "created_at", "updated_at")}))


@admin.register(CasaResponsable)
class CasaResponsableAdmin(BaseAdmin):
    list_display = ("casa", "responsable", "fecha_inicio", "fecha_fin", "activo")
    list_filter = ("activo", "casa__colonia")
    search_fields = ("casa__codigo", "casa__colonia__nombre", "responsable__nombre_completo", "responsable__identidad")
    autocomplete_fields = ("casa", "responsable")
    list_select_related = ("casa__colonia", "responsable")
    date_hierarchy = "fecha_inicio"
