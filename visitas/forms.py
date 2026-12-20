from datetime import datetime, time
from uuid import uuid4

from django import forms
from django.utils import timezone

from core.forms import aplicar_bootstrap
from accesos.forms import FotoIngresoField

from .models import Visita


class IngresoVisitaForm(forms.Form):
    operacion = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    foto = FotoIngresoField(
        label="Foto del ingreso", help_text="Toma una foto del ingreso. JPG, PNG o WEBP de hasta 8 MB.",
        widget=forms.FileInput(attrs={"accept": "image/jpeg,image/png,image/webp", "capture": "environment"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)


class VisitaForm(forms.ModelForm):
    fecha_inicio = forms.DateField(
        label="Fecha",
        initial=timezone.localdate,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )

    class Meta:
        model = Visita
        fields = ("tipo", "temporalidad", "nombre_visitante", "fecha_inicio", "max_usos")
        labels = {
            "nombre_visitante": "Nombre del visitante",
            "max_usos": "Máximo de veces que se podrá usar el código",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["temporalidad"].choices = [
            (Visita.Temporalidad.UNICA, "Fecha única"),
            (Visita.Temporalidad.MULTIPLE, Visita.Temporalidad.MULTIPLE.label),
        ]
        aplicar_bootstrap(self)

    def clean_fecha_inicio(self):
        dia = self.cleaned_data["fecha_inicio"]
        self.instance.fecha_fin = timezone.make_aware(datetime.combine(dia, time.max))
        return timezone.make_aware(datetime.combine(dia, time.min))

