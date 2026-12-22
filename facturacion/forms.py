from django import forms
import re
from decimal import Decimal
from datetime import date
from uuid import uuid4
from django.db.models import Q
from django.utils import timezone

from colonias.models import Casa, Colonia
from core.forms import aplicar_bootstrap
from residentes.forms import ETIQUETAS_CUENTA_PAGO
from .adjuntos import EXTENSIONES_CON_PREVIA, EXTENSIONES_DIRECTAS, validar_adjunto

from .models import ComprobantePago, CuentaPagoColonia, CuotaMensual, Pago, TarifaColonia, TarifaEspecialCasa


FORMATOS_COMPROBANTE = ",".join((
    "image/*", "image/jpeg", "image/heic", "image/heif", "application/pdf", ".pdf",
    *EXTENSIONES_DIRECTAS, *EXTENSIONES_CON_PREVIA,
    ".jpe", ".jfif", ".tif", ".j2k", ".j2c", ".jpc", ".jpf", ".jpx",
))
AYUDA_COMPROBANTE = "Adjunta una foto o captura de pantalla de iPhone o Android de hasta 128 MB, o un PDF de hasta 8 MB."


class CasaPagoChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, casa):
        residente = casa.responsable_actual
        etiqueta = f"{residente.nombre_completo} — Vivienda {casa.codigo}"
        return f"{etiqueta} — {residente.identidad}" if residente.identidad else etiqueta


class PeriodosPagoForm(forms.Form):
    periodos = forms.CharField(label="Seleccionar meses", required=False, max_length=2048, widget=forms.HiddenInput(attrs={"disabled": True}))

    @property
    def primer_mes_de_pago(self):
        anio, indice_mes = divmod(self.calendario["primero"], 12)
        mes = CuotaMensual.MESES[indice_mes][1].lower()
        return f"{mes} de {anio}"

    def clean_periodos(self):
        if self.add_prefix("periodos") not in self.data:
            return []
        seleccion = self.cleaned_data["periodos"].split(",")
        if not all(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", p) and int(p[:4]) >= 2020 for p in seleccion):
            raise forms.ValidationError("Selecciona al menos un mes válido.")
        if len(set(seleccion)) != len(seleccion):
            raise forms.ValidationError("Hay meses repetidos en la selección.")
        return [(int(p[:4]), int(p[5:])) for p in sorted(seleccion)]


class PagoEfectivoForm(PeriodosPagoForm):
    casa = CasaPagoChoiceField(label="Residente", queryset=Casa.objects.none())
    mes = forms.TypedChoiceField(choices=CuotaMensual.MESES, coerce=int)
    anio = forms.IntegerField(label="Año", min_value=2020, max_value=2100)
    fecha_pago = forms.DateField(label="Fecha de pago", widget=forms.DateInput(attrs={"type": "date"}))
    monto_total = forms.DecimalField(label="Efectivo recibido", min_value=0.01, max_digits=12, decimal_places=2,
                                    help_text="Puede registrar el pago completo o un abono al período indicado.")
    observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, colonia, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["casa"].queryset = Casa.objects.filter(
            colonia=colonia, activa=True, responsable_actual__activo=True,
        ).select_related("responsable_actual", "responsable_actual__usuario").order_by("responsable_actual__nombre_completo", "codigo")
        if "periodos" in self.data:
            self.fields["mes"].required = self.fields["anio"].required = False
        aplicar_bootstrap(self)


class PagoManualTesoreriaForm(PagoEfectivoForm):
    monto_total = forms.DecimalField(label="Monto recibido", min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    metodo_pago = forms.ChoiceField(label="Forma de pago", choices=Pago.Metodo.choices)
    referencia = forms.CharField(label="Referencia bancaria", required=False, max_length=120)


class ComprobanteTesoreriaForm(PagoEfectivoForm):
    referencia = forms.CharField(label="Referencia bancaria (opcional)", required=False, max_length=120)
    operacion = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    metodo_pago = forms.ChoiceField(label="Método de pago", choices=[
        (Pago.Metodo.DEPOSITO, "Depósito"), (Pago.Metodo.TRANSFERENCIA, "Transferencia"),
    ])
    banco = ComprobantePago._meta.get_field("banco").formfield(label=ETIQUETAS_CUENTA_PAGO["banco"])
    numero_cuenta = ComprobantePago._meta.get_field("numero_cuenta").formfield(label=ETIQUETAS_CUENTA_PAGO["numero_cuenta"])
    archivo = forms.FileField(label="Comprobante recibido", help_text=AYUDA_COMPROBANTE,
                              widget=forms.FileInput(attrs={"accept": FORMATOS_COMPROBANTE}))
    field_order = ("casa", "mes", "anio", "fecha_pago", "monto_total", "metodo_pago", "banco",
                   "numero_cuenta", "referencia", "archivo", "observaciones", "operacion")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["monto_total"].label = "Monto del comprobante"

    def clean_archivo(self):
        return validar_adjunto(self.cleaned_data["archivo"])


class TarifaColoniaForm(forms.ModelForm):
    class Meta:
        model = TarifaColonia
        fields = ("colonia", "monto", "fecha_inicio", "fecha_fin", "activa")
        widgets = {
            "fecha_inicio": forms.DateInput(attrs={"type": "date"}),
            "fecha_fin": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, colonias_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if colonias_queryset is not None:
            self.fields["colonia"].queryset = colonias_queryset
        aplicar_bootstrap(self)


class CuotaPredeterminadaForm(forms.ModelForm):
    class Meta:
        model = Colonia
        fields = ("cuota_predeterminada",)
        help_texts = {"cuota_predeterminada": "Aplica a viviendas pendientes de clasificar que carecen de tarifa específica."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)


class CuotaReferenciaForm(forms.Form):
    colonia = forms.ModelChoiceField(label="Residencial", queryset=Colonia.objects.none())
    monto = forms.DecimalField(label="Cuota mensual de referencia", min_value=Decimal("0.01"), max_digits=12, decimal_places=2)
    anio = forms.IntegerField(label="Año de inicio", min_value=2020, max_value=9999)
    mes = forms.TypedChoiceField(label="Mes de inicio", choices=CuotaMensual.MESES, coerce=int)

    def __init__(self, *args, colonias_queryset, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["colonia"].queryset = colonias_queryset
        self.fields["monto"].help_text = "Se cobra automáticamente cada mes. Los vecinos pueden abonar una parte y completar el saldo después."
        self.fields["mes"].help_text = "Se repite sin fecha final. Las cuotas ya registradas conservan su monto y sus pagos."
        aplicar_bootstrap(self)


class TarifaEspecialForm(forms.ModelForm):
    class Meta:
        model = TarifaEspecialCasa
        fields = ("casa", "tipo", "monto", "porcentaje", "motivo", "fecha_inicio", "fecha_fin", "activa")
        widgets = {
            "fecha_inicio": forms.DateInput(attrs={"type": "date"}),
            "fecha_fin": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, casas_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if casas_queryset is not None:
            self.fields["casa"].queryset = casas_queryset
        aplicar_bootstrap(self)


class GenerarCuotasForm(forms.Form):
    colonia = forms.ModelChoiceField(queryset=Colonia.objects.none())
    mes = forms.TypedChoiceField(choices=(), coerce=int)
    anio = forms.IntegerField(label="Año", min_value=2020, max_value=2100)

    def __init__(self, *args, colonias_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["colonia"].queryset = colonias_queryset or Colonia.objects.none()
        from .models import CuotaMensual
        self.fields["mes"].choices = CuotaMensual.MESES
        aplicar_bootstrap(self)


class PagoForm(forms.Form):
    fecha_pago = forms.DateField(label="Fecha de pago", widget=forms.DateInput(attrs={"type": "date"}))
    monto_total = forms.DecimalField(label="Monto recibido", min_value=0.01, max_digits=12, decimal_places=2)
    metodo_pago = forms.ChoiceField(label="Forma de pago", choices=Pago.Metodo.choices)
    referencia = forms.CharField(required=False, max_length=120)
    observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)


class AnularPagoForm(forms.Form):
    motivo = forms.CharField(label="Motivo de anulacion", min_length=5, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)


class DatosComprobanteForm(forms.ModelForm):
    anonimizar_archivo = True
    anio = forms.IntegerField(label="Año que pagas", min_value=2020, max_value=9999)
    mes = forms.TypedChoiceField(label="Mes que pagas", coerce=int, choices=CuotaMensual.MESES)

    class Meta:
        model = ComprobantePago
        fields = ("monto", "metodo_pago", "archivo", "comentario")
        widgets = {
            "archivo": forms.ClearableFileInput(attrs={"accept": FORMATOS_COMPROBANTE}),
            "comentario": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, cuotas_queryset=None, casa=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.casa = casa
        hoy = timezone.localdate()
        self.cuotas_queryset = cuotas_queryset if cuotas_queryset is not None else CuotaMensual.objects.none()
        self.initial.setdefault("anio", hoy.year)
        self.initial.setdefault("mes", hoy.month)
        self.initial.setdefault("metodo_pago", Pago.Metodo.TRANSFERENCIA)
        self.fields["metodo_pago"].label = "Método de pago"
        self.fields["comentario"].label = "Comentario (opcional)"
        self.fields["archivo"].help_text = AYUDA_COMPROBANTE
        self.order_fields(("anio", "mes", "monto", "metodo_pago", "archivo", "comentario"))
        aplicar_bootstrap(self)

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if self.add_prefix("archivo") not in self.files:
            return archivo
        return validar_adjunto(archivo, anonimizar=self.anonimizar_archivo)


class ComprobanteAltaPublicaForm(DatosComprobanteForm, PeriodosPagoForm):
    desde = forms.ChoiceField(label="Primer mes que pagas", required=False)
    hasta = forms.ChoiceField(label="Último mes que pagas", required=False)
    minimo = 2020 * 12

    def __init__(self, *args, colonia, mes_sugerido=None, **kwargs):
        from .services.cuotas import calendario_comprobante, cuotas_casa_primer_pago
        super().__init__(*args, **kwargs)
        self.calendario = calendario_comprobante(self.cuotas_queryset)
        actual = self.calendario["actual"]
        ultimo_inicio = self.calendario["fin_anio_siguiente"]
        sugerido = max(self.minimo, actual - 1)
        self.max_meses = (self.fields["periodos"].max_length + 1) // 8
        self.tarifas = cuotas_casa_primer_pago(colonia, self.minimo, ultimo_inicio + self.max_meses - 1)
        if mes_sugerido is not None:
            periodo = mes_sugerido.year * 12 + mes_sugerido.month - 1
            if self.minimo <= periodo <= actual and self.tarifas[periodo] is not None:
                sugerido = periodo
        opciones_inicio, opciones_fin = {}, {}
        for periodo, monto in self.tarifas.items():
            if monto is None:
                continue
            anio, indice_mes = divmod(periodo, 12)
            mes, nombre = CuotaMensual.MESES[indice_mes]
            valor = f"{anio:04d}-{mes:02d}"
            opcion = (valor, f"{nombre} {anio} · L {monto:,.2f}")
            if periodo <= ultimo_inicio:
                opciones_inicio.setdefault(str(anio), []).append(opcion)
            opciones_fin.setdefault(str(anio), []).append(opcion)
        self.fields["desde"].choices = opciones_inicio.items()
        self.fields["hasta"].choices = opciones_fin.items()
        # Si ese mes todavía no tenía cuota habilitada, se sugiere el actual.
        if self.tarifas[sugerido] is None:
            sugerido = actual
        self.calendario.update(primero=sugerido, minimo=self.minimo)
        anio, mes = divmod(sugerido, 12)
        self.inicio = date(anio, mes + 1, 1)
        self.initial["desde"] = self.initial["hasta"] = self.inicio.strftime("%Y-%m")
        self.con_periodos = self.add_prefix("periodos") in self.data
        if self.con_periodos or self.add_prefix("desde") in self.data or self.add_prefix("hasta") in self.data:
            self.fields["anio"].required = self.fields["mes"].required = False

    @property
    def importes(self):
        estimados = []
        for periodo, monto in self.tarifas.items():
            centavos = int(monto * 100) if monto is not None else None
            if not estimados or estimados[-1][1] != centavos:
                estimados.append([periodo, centavos])
        return {"registrados": {}, "estimados": estimados}

    @classmethod
    def validar_primer_mes(cls, primero, calendario):
        ultimo = calendario["fin_anio_siguiente"]
        if not cls.minimo <= primero <= ultimo:
            raise forms.ValidationError(f"El primer mes debe estar entre enero de 2020 y diciembre de {ultimo // 12}.")

    def clean(self):
        from .services.cuotas import validar_monto_meses, validar_orden_comprobante
        data = super().clean()
        desde = data.pop("desde", "")
        hasta = data.pop("hasta", "")
        campo = "periodos" if self.con_periodos else "hasta"
        if self.con_periodos:
            periodos = data.get("periodos", [])
        elif hasta:
            # Los formularios publicados antes de incorporar «desde» partían del mes en curso.
            inicio = self.calendario["actual"]
            if desde:
                anio, mes = map(int, desde.split("-"))
                inicio = anio * 12 + mes - 1
            elif self.add_prefix("desde") in self.data:
                if "desde" not in self.errors:
                    self.add_error("desde", "Selecciona el primer mes que pagas.")
                return data
            anio, mes = map(int, hasta.split("-"))
            ultimo = anio * 12 + mes - 1
            if not 1 <= ultimo - inicio + 1 <= self.max_meses:
                self.add_error(campo, "Elige un mes final igual o posterior al primero, dentro del rango permitido.")
                return data
            periodos = [(p // 12, p % 12 + 1) for p in range(inicio, ultimo + 1)]
        elif data.get("anio") and data.get("mes"):
            periodos = [(data["anio"], data["mes"])]
        else:
            if "hasta" not in self.errors:
                self.add_error("hasta", "Selecciona el último mes que pagas.")
            return data
        if not periodos:
            return data
        primero = periodos[0][0] * 12 + periodos[0][1] - 1
        try:
            self.validar_primer_mes(primero, self.calendario)
            validar_orden_comprobante(periodos, {**self.calendario, "primero": primero})
            montos = [self.tarifas.get(a * 12 + m - 1) for a, m in periodos]
            if None in montos:
                raise forms.ValidationError("Uno de los meses seleccionados no tiene cuota de Casa habilitada.")
        except forms.ValidationError as exc:
            self.add_error(campo, exc)
            return data
        data["periodos"] = periodos
        data["anio"], data["mes"] = periodos[0]
        if data.get("monto"):
            try:
                validar_monto_meses(data["monto"], montos)
            except forms.ValidationError as exc:
                self.add_error("monto", exc)
        return data


class ComprobantePagoForm(DatosComprobanteForm, PeriodosPagoForm):
    anonimizar_archivo = False

    @property
    def importes(self):
        from .services.cuotas import importes_selector
        return importes_selector(self.casa, self.cuotas_residente, permitir_atrasos=self.permitir_atrasos)

    class Meta(DatosComprobanteForm.Meta):
        fields = ("monto", "metodo_pago", "banco", "numero_cuenta", "archivo", "comentario")
        labels = ETIQUETAS_CUENTA_PAGO

    def __init__(self, *args, permitir_atrasos=False, abonos=None, **kwargs):
        from .services.cuotas import calendario_comprobante
        super().__init__(*args, **kwargs)
        self.permitir_atrasos = permitir_atrasos
        self.abonos = abonos
        self.cuotas_residente = self.cuotas_queryset
        if self.casa:
            self.cuotas_residente = CuotaMensual.objects.filter(
                colonia_id=self.casa.colonia_id, responsable_id=self.casa.responsable_actual_id,
            )
        self.calendario = calendario_comprobante(self.cuotas_residente, permitir_atrasos=permitir_atrasos)
        if "periodos" in self.data:
            self.fields["anio"].required = self.fields["mes"].required = False
        if self.casa and self.casa.responsable_actual:
            responsable = self.casa.responsable_actual
            self.initial.setdefault("banco", responsable.banco)
            self.initial.setdefault("numero_cuenta", responsable.numero_cuenta)
        self.order_fields(("anio", "mes", "monto", "metodo_pago", "banco", "numero_cuenta", "archivo", "comentario"))

    def clean(self):
        from .services.cuotas import obtener_monto_cuota, validar_monto_meses, validar_orden_comprobante
        data = super().clean()
        if "periodos" not in self.data and data.get("anio") and data.get("mes"):
            data["periodos"] = [(data["anio"], data["mes"])]
        if not data.get("periodos"):
            return data
        if self.abonos is not None:
            # El calendario valida cada importe bajo bloqueo al registrar el envío.
            if sorted(self.abonos) != data["periodos"] or sum(self.abonos.values()) != data.get("monto"):
                self.add_error("periodos", "La distribución por mes debe coincidir con el comprobante.")
            return data
        campo = "periodos" if "periodos" in self.data else "mes"
        try:
            validar_orden_comprobante(data["periodos"], self.calendario)
        except forms.ValidationError as exc:
            self.add_error(campo, exc)
            return data
        cuotas = self.cuotas_residente
        casa_base = None
        if self.casa:
            casa_base = Casa.objects.filter(colonia=self.casa.colonia, responsable_actual=self.casa.responsable_actual,
                                            activa=True).select_related("colonia").order_by("pk").first()
        existentes = {(c.anio, c.mes): c for c in cuotas.filter(anio__in={a for a, m in data["periodos"]})}
        saldos = []
        for anio, mes in data["periodos"]:
            cuota = existentes.get((anio, mes))
            if cuota and cuota.saldo > 0 and cuota.estado not in (CuotaMensual.Estado.PAGADA, CuotaMensual.Estado.ANULADA):
                saldos.append(cuota.saldo)
            elif cuota or not casa_base:
                self.add_error(campo, f"El período {mes:02d}/{anio} no tiene una cuota pendiente disponible.")
                return data
            else:
                monto = obtener_monto_cuota(casa_base, anio, mes, permitir_atrasos=self.permitir_atrasos)
                if monto is None:
                    self.add_error(campo, f"No hay una cuota de vigilancia configurada para {mes:02d}/{anio}.")
                    return data
                saldos.append(monto)
        if data.get("monto"):
            try:
                validar_monto_meses(data["monto"], saldos)
            except forms.ValidationError as exc:
                self.add_error("monto", exc)
        return data

class RevisarComprobanteForm(forms.Form):
    archivo_reemplazo = forms.FileField(
        label="Cambiar foto", required=False, help_text=AYUDA_COMPROBANTE,
        widget=forms.FileInput(attrs={"accept": FORMATOS_COMPROBANTE}),
    )
    referencia = forms.CharField(label="Referencia bancaria (opcional)", required=False, max_length=120)
    anio = forms.IntegerField(label='Año a registrar', min_value=2020, max_value=9999, required=False)
    mes = forms.TypedChoiceField(label='Mes a registrar', coerce=int, required=False, choices=[('', 'Conservar períodos')] + list(CuotaMensual.MESES))
    estado = forms.ChoiceField(
        choices=((ComprobantePago.Estado.APROBADO, "Aprobar"), (ComprobantePago.Estado.RECHAZADO, "Rechazar"))
    )
    comentario_revision = forms.CharField(
        label="Comentario de revisión",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)

    def clean_archivo_reemplazo(self):
        archivo = self.cleaned_data["archivo_reemplazo"]
        return validar_adjunto(archivo) if archivo else None

    def clean(self):
        data = super().clean()
        if bool(data.get('anio')) != bool(data.get('mes')):
            raise forms.ValidationError('Indica tanto el año como el mes, o deja ambos vacíos para conservar los períodos.')
        return data


class CuentaPagoColoniaForm(forms.ModelForm):
    class Meta:
        model = CuentaPagoColonia
        fields = (
            "colonia",
            "banco",
            "tipo_cuenta",
            "numero_cuenta",
            "titular",
            "identidad_titular",
            "instrucciones",
            "activa",
        )
        widgets = {"instrucciones": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, colonias_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if colonias_queryset is not None:
            self.fields["colonia"].queryset = colonias_queryset
        aplicar_bootstrap(self)
