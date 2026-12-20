from contextlib import contextmanager
from decimal import Decimal
from functools import partial

from django import forms
from django.db import transaction
from django.utils import timezone

from core.forms import aplicar_bootstrap

from .imagenes import CampoImagenColonia
from .models import Casa, Colonia, TipoVivienda, importes_vivienda


def campo_tipo_vivienda():
    return forms.ChoiceField(
        label="Tipo de vivienda",
        choices=[("", "Seleccione el tipo de vivienda"), *TipoVivienda.choices],
        help_text="La cuota se aplica desde el mes actual. Los meses anteriores y las cuotas con pagos o comprobantes conservan su importe.",
    )


def opciones_con_importes(campo, colonia):
    importes = importes_vivienda(colonia, timezone.localdate())
    campo.choices = [("", "Seleccione el tipo de vivienda")] + [
        (tipo.value, f"{tipo.label} · L {importes[tipo]:,.2f} al mes") for tipo in importes
    ]


class TipoViviendaForm(forms.Form):
    tipo_vivienda = campo_tipo_vivienda()

    def __init__(self, *args, colonia, **kwargs):
        super().__init__(*args, **kwargs)
        opciones_con_importes(self.fields["tipo_vivienda"], colonia)
        aplicar_bootstrap(self)


class ColoniaForm(forms.ModelForm):
    cuota_casa = forms.DecimalField(label="Cuota mensual · Casa (L)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2, required=False)
    cuota_apartamento = forms.DecimalField(label="Cuota mensual · Apartamento (L)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2, required=False)
    cuota_cuarto = forms.DecimalField(label="Cuota mensual · Cuarto (L)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2, required=False)
    cuota_negocio = forms.DecimalField(label="Cuota mensual · Negocio (L)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2, required=False)
    cuota_otros = forms.DecimalField(label="Cuota mensual · Otros (L)", min_value=Decimal("0.01"), max_digits=12, decimal_places=2, required=False)

    class Meta:
        model = Colonia
        fields = ("nombre", "imagen", "descripcion", "direccion", "google_maps_url", "telefono", "activa")
        field_classes = {"imagen": CampoImagenColonia}
        labels = {"google_maps_url": "Referencia de Google Maps (opcional)", "imagen": "Imagen de la colonia (opcional)"}
        help_texts = {"google_maps_url": "Podés pegar el enlace que obtenés al compartir la ubicación en Google Maps."}
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3}), "imagen": CampoImagenColonia.widget}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        importes = importes_vivienda(self.instance, timezone.localdate())
        self.initial.update({f"cuota_{tipo.value.lower()}": importes.get(tipo) for tipo in TipoVivienda})
        self.fields["cuota_otros"].help_text = "Indique el importe de cada tipo habilitado. Deje vacío el que no se utilice."
        aplicar_bootstrap(self)

    def importes(self):
        return {tipo: monto for tipo in TipoVivienda if (monto := self.cleaned_data.get("cuota_" + tipo.value.lower())) is not None}

    def clean(self):
        datos = super().clean()
        from facturacion.services.cuotas import validar_tipos_habilitados
        validar_tipos_habilitados(self.instance, self.importes())
        return datos

    def guardar_tarifas(self, usuario):
        from facturacion.services.cuotas import definir_tarifas_vivienda
        definir_tarifas_vivienda(self.instance, self.importes(), usuario)

    @contextmanager
    def guardado_con_imagen(self):
        imagen = self.instance.imagen
        reemplazo = bool(imagen and not imagen._committed)
        try:
            with transaction.atomic():
                anterior = ""
                if self.instance.pk:
                    anterior = Colonia.objects.select_for_update().values_list("imagen", flat=True).get(pk=self.instance.pk)
                    if "imagen" not in self.changed_data:
                        self.instance.imagen = anterior
                yield
                if anterior and anterior != self.instance.imagen.name:
                    transaction.on_commit(partial(_retirar_imagen, imagen.storage, anterior), robust=True)
        except Exception:
            if reemplazo and imagen._committed:
                _retirar_imagen(imagen.storage, imagen.name)
            raise


def _retirar_imagen(storage, nombre):
    if not Colonia.objects.filter(imagen=nombre).exists():
        storage.delete(nombre)


class CasaForm(forms.ModelForm):
    tipo_vivienda = campo_tipo_vivienda()

    class Meta:
        model = Casa
        fields = ("colonia", "codigo", "calle", "avenida", "bloque", "numero", "referencia", "activa")
        labels = {"numero": "Número de casa"}

    def __init__(self, *args, colonias_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["tipo_vivienda"] = self.instance.clasificaciones.values_list("tipo", flat=True).first()
            self.fields["tipo_vivienda"].required = bool(self.initial["tipo_vivienda"])
        if colonias_queryset is not None:
            self.fields["colonia"].queryset = colonias_queryset
        seleccion = self.data.get(self.add_prefix("colonia")) if self.is_bound else self.instance.colonia_id
        if str(seleccion or "").isdecimal():
            colonia = self.fields["colonia"].queryset.filter(pk=seleccion).first()
            if colonia:
                opciones_con_importes(self.fields["tipo_vivienda"], colonia)
        aplicar_bootstrap(self)



class ImportarCasasForm(forms.Form):
    archivo = forms.FileField(label="Archivo Excel (.xlsx)", help_text="Use la plantilla con los encabezados indicados.")
    confirmar = forms.BooleanField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if not archivo.name.lower().endswith(".xlsx"):
            raise forms.ValidationError("El archivo debe tener formato .xlsx.")
        if archivo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("El archivo no puede superar 5 MB.")
        return archivo
