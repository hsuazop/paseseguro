from django.contrib import admin
from core.admin_utils import BaseAdmin, ReadOnlyAdmin

from .forms import CasaForm, ColoniaForm
from facturacion.services.cuotas import clasificar_vivienda
from .models import ImportacionResidentes, Casa, ClasificacionVivienda, Colonia, TarifasVivienda


@admin.register(Colonia)
class ColoniaAdmin(BaseAdmin):
    form = ColoniaForm

    def has_change_permission(self, request, obj=None):
        return (request.user.es_superadmin or request.user.rol == "ADMINISTRADOR") and super().has_change_permission(request, obj)

    def has_add_permission(self, request):
        return (request.user.es_superadmin or request.user.rol == "ADMINISTRADOR") and super().has_add_permission(request)

    def save_model(self, request, obj, form, change):
        with form.guardado_con_imagen():
            super().save_model(request, obj, form, change)
            form.guardar_tarifas(request.user)

    list_display = ("nombre", "telefono", "activa", "created_at")
    list_filter = ("activa",)
    search_fields = ("nombre", "direccion", "telefono")
    date_hierarchy = "created_at"
    fieldsets = (("Residencial", {"fields": ("nombre", "imagen", "descripcion", "cuota_predeterminada", "cuota_casa", "cuota_apartamento", "cuota_cuarto", "cuota_negocio", "cuota_otros", "activa")}),
                 ("Contacto y ubicación", {"fields": ("direccion", "google_maps_url", "telefono")}),
                 ("Registro", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}))


@admin.register(Casa)
class CasaAdmin(BaseAdmin):
    form = CasaForm

    def has_add_permission(self, request):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.cleaned_data.get("tipo_vivienda"):
            clasificar_vivienda(obj, form.cleaned_data["tipo_vivienda"], request.user)

    list_display = ("codigo", "numero", "colonia", "responsable_actual", "activa")
    list_filter = ("colonia", "activa")
    search_fields = ("codigo", "numero", "bloque", "calle", "avenida", "colonia__nombre", "responsable_actual__nombre_completo", "responsable_actual__identidad")
    autocomplete_fields = ("colonia", "responsable_actual")
    list_select_related = ("colonia", "responsable_actual")
    fieldsets = (("Identificación", {"fields": ("colonia", "codigo", "numero", "tipo_vivienda", "activa")}),
                 ("Ubicación", {"fields": ("calle", "avenida", "bloque", "referencia")}),
                 ("Responsable", {"fields": ("responsable_actual",)}),
                 ("Registro", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}))


@admin.register(ClasificacionVivienda)
class ClasificacionViviendaAdmin(ReadOnlyAdmin):
    list_display = ("casa", "tipo", "desde")
    search_fields = ("casa__codigo", "casa__colonia__nombre")
    list_filter = ("tipo", "casa__colonia")


@admin.register(TarifasVivienda)
class TarifasViviendaAdmin(ReadOnlyAdmin):
    list_display = ("colonia", "desde", "casa", "apartamento", "cuarto", "negocio", "otros")
    search_fields = ("colonia__nombre",)

@admin.register(ImportacionResidentes)
class ImportacionResidentesAdmin(ReadOnlyAdmin):
    list_display = ("colonia", "total", "procesadas", "creada")
    search_fields = ("colonia__nombre", "administrador__username")
