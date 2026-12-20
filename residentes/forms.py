import re

from django import forms
from django.contrib.auth import update_session_auth_hash
from django.db import IntegrityError, transaction
from django.db.models import Q

from accounts.models import User
from colonias.forms import campo_tipo_vivienda, opciones_con_importes
from colonias.models import Casa, Colonia, importes_vivienda
from django.utils import timezone
from django.contrib.auth import password_validation

from core.forms import aplicar_bootstrap

from .services import correo_de_acceso
from .models import Responsable


ETIQUETAS_CUENTA_PAGO = {
    "banco": "Banco de destino (opcional)",
    "numero_cuenta": "Número de cuenta de destino (opcional)",
}


def campo_etapa_sector():
    return forms.TypedChoiceField(label="Etapa o sector", choices=Responsable.ETAPAS_SECTORES,
                                  coerce=int, required=False, initial=1, empty_value=1)


class ResponsableAdminForm(forms.ModelForm):
    etapa_sector = campo_etapa_sector()

    class Meta:
        model = Responsable
        fields = "__all__"


class CamposDireccionForm(forms.Form):
    calle = Casa._meta.get_field("calle").formfield(label="Calle (opcional)")
    avenida = Casa._meta.get_field("avenida").formfield(label="Avenida (opcional)")
    bloque = Casa._meta.get_field("bloque").formfield(label="Bloque (opcional)")
    numero = Casa._meta.get_field("numero").formfield(label="Número de casa (opcional)")


class ResponsableForm(ResponsableAdminForm, CamposDireccionForm):
    colonia = forms.ModelChoiceField(label="Residencial", queryset=Colonia.objects.none(),
                                    empty_label="Seleccione una residencial")
    codigo_casa = forms.CharField(label="Referencia de la vivienda (opcional)", required=False,
        max_length=Casa._meta.get_field("codigo").max_length,
        widget=forms.TextInput(attrs={"list": "viviendas-disponibles", "autocomplete": "off"}),
        help_text="Para usar una vivienda existente, seleccione su referencia. Para una nueva, puede indicar un punto de referencia.")
    tipo_vivienda = campo_tipo_vivienda()
    field_order = ("colonia", "codigo_casa", "calle", "avenida", "bloque", "numero", "tipo_vivienda", "nombre_completo",
                   "identidad", "correo", "telefono", "etapa_sector", "banco", "numero_cuenta", "activo", "crear_usuario")
    identidad = forms.CharField(label="Identidad (opcional)", max_length=20, required=False)
    correo = forms.EmailField(label="Correo electrónico", max_length=254, required=False, help_text="Con correo, este será el usuario de ingreso.")
    crear_usuario = forms.BooleanField(required=False, initial=True, label="Crear usuario residente")

    class Meta:
        model = Responsable
        fields = ("nombre_completo", "identidad", "correo", "telefono", "etapa_sector", "banco", "numero_cuenta", "activo")
        labels = ETIQUETAS_CUENTA_PAGO

    def __init__(self, *args, colonias=None, colonia_fija=False, **kwargs):
        super().__init__(*args, **kwargs)
        permitidas = colonias if colonias is not None else Colonia.objects.none()
        self.fields["colonia"].queryset = permitidas
        if colonia_fija:
            self.fields["colonia"].disabled = True
            self.fields["crear_usuario"].disabled = True
        hoy = timezone.localdate()
        self.opciones_residencial = {}
        for colonia in permitidas:
            tarifas = importes_vivienda(colonia, hoy)
            self.opciones_residencial[str(colonia.pk)] = {
                "tipos": [(tipo.value, f"{tipo.label} · L {importe:,.2f} al mes") for tipo, importe in tarifas.items()],
                "viviendas": [],
            }
        for pk, codigo in Casa.objects.filter(colonia__in=permitidas, activa=True,
                responsable_actual__isnull=True).order_by("codigo").values_list("colonia_id", "codigo"):
            self.opciones_residencial[str(pk)]["viviendas"].append(codigo)
        if not self.is_bound and not self.initial.get("colonia") and len(self.opciones_residencial) == 1:
            self.initial["colonia"] = next(iter(self.opciones_residencial))
        seleccion = self.data.get("colonia") if self.is_bound and not colonia_fija else self.initial.get("colonia")
        if str(seleccion) in self.opciones_residencial:
            self.fields["tipo_vivienda"].choices = [("", "Seleccione el tipo de vivienda"),
                                                   *self.opciones_residencial[str(seleccion)]["tipos"]]
        aplicar_bootstrap(self)


class AsignarResponsableForm(forms.Form):
    responsable = forms.ModelChoiceField(queryset=Responsable.objects.filter(activo=True), label="Responsable")
    fecha_inicio = forms.DateField(label="Fecha de inicio", widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        aplicar_bootstrap(self)


class CamposBancariosForm(forms.Form):
    banco = Responsable._meta.get_field("banco").formfield(label=ETIQUETAS_CUENTA_PAGO["banco"])
    numero_cuenta = Responsable._meta.get_field("numero_cuenta").formfield(label=ETIQUETAS_CUENTA_PAGO["numero_cuenta"])


class PerfilResidenteForm(CamposBancariosForm):
    field_order = ("nombre", "apellido", "correo", "telefono", "banco", "numero_cuenta")
    nombre = forms.CharField(max_length=150)
    apellido = forms.CharField(max_length=150, required=False)
    correo = forms.EmailField(label="Correo electrónico", max_length=254, help_text="Dirección donde se enviarán los recibos.")
    telefono = forms.CharField(max_length=30, required=False)
    password_actual = forms.CharField(
        label="Contraseña actual",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    password_nueva = forms.CharField(
        label="Nueva contraseña",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    confirmar_password = forms.CharField(
        label="Confirmar nueva contraseña",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def __init__(self, *args, usuario=None, responsable=None, **kwargs):
        self.usuario = usuario
        self.responsable = responsable
        super().__init__(*args, **kwargs)
        if usuario and "@" not in usuario.username and not (usuario.email or getattr(responsable, "correo", "")):
            self.fields["correo"].required = False
        if not self.is_bound and usuario:
            self.initial.update(
                nombre=usuario.first_name,
                apellido=usuario.last_name,
                correo=getattr(responsable, "correo", "") or usuario.email,
                telefono=getattr(responsable, "telefono", ""),
                banco=getattr(responsable, "banco", ""),
                numero_cuenta=getattr(responsable, "numero_cuenta", ""),
            )
        aplicar_bootstrap(self)

    def clean_correo(self):
        correo = self.cleaned_data["correo"]
        if self.usuario and "@" in self.usuario.username:
            return correo_de_acceso(correo, excluir=self.usuario.pk)
        return correo

    def clean(self):
        cleaned = super().clean()
        nombre = f"{cleaned.get('nombre', '')} {cleaned.get('apellido', '')}".strip()
        if len(nombre) > Responsable._meta.get_field("nombre_completo").max_length:
            self.add_error("nombre", "El nombre y el apellido juntos deben tener como máximo 180 caracteres.")
        actual = cleaned.get("password_actual")
        nueva = cleaned.get("password_nueva")
        confirmar = cleaned.get("confirmar_password")
        if any((actual, nueva, confirmar)):
            if not all((actual, nueva, confirmar)):
                raise forms.ValidationError("Complete los tres campos de contraseña.")
            if not self.usuario.check_password(actual):
                self.add_error("password_actual", "La contraseña actual no es correcta.")
            if nueva != confirmar:
                self.add_error("confirmar_password", "Las contraseñas no coinciden.")
            password_validation.validate_password(nueva, self.usuario)
        return cleaned

    def guardar(self, request):
        """Actualiza la cuenta y al responsable juntos, tanto en el portal como en la app."""
        if not self.is_valid():
            return False
        usuario, responsable, datos = self.usuario, self.responsable, self.cleaned_data
        usuario.first_name = datos["nombre"]
        usuario.last_name = datos["apellido"]
        usuario.email = datos["correo"]
        if "@" in usuario.username:
            usuario.username = usuario.email
        responsable.telefono = datos["telefono"]
        responsable.correo = usuario.email
        responsable.nombre_completo = usuario.get_full_name() or responsable.nombre_completo
        campos = ["telefono", "correo", "nombre_completo", "updated_at"]
        for campo in ("banco", "numero_cuenta"):
            if campo in self.data:
                setattr(responsable, campo, datos[campo])
                campos.append(campo)
        nueva = datos.get("password_nueva")
        if nueva:
            usuario.set_password(nueva)
        try:
            with transaction.atomic():
                usuario.save(update_fields=["first_name", "last_name", "email", "username"] + (["password"] if nueva else []))
                responsable.save(update_fields=campos)
        except IntegrityError:
            usuario.refresh_from_db()
            responsable.refresh_from_db()
            self.add_error("correo", "Este correo ya está registrado.")
            return False
        if nueva:
            update_session_auth_hash(request, usuario)
        return True


def identidad_disponible(identidad, *otras_formas):
    if not identidad:
        return None
    valores = (identidad, *otras_formas)
    if (Responsable.objects.filter(identidad__in=valores).exists() or
            User.objects.filter(Q(identidad__in=valores) | Q(username__in=valores)).exists()):
        raise forms.ValidationError("Esta identidad ya está registrada.")
    return identidad


class RegistrarResidenteForm(CamposBancariosForm, CamposDireccionForm):
    tipo_vivienda = campo_tipo_vivienda()
    field_order = ("nombre_completo", "identidad", "telefono", "correo", "codigo_casa", "calle", "avenida",
                   "bloque", "numero", "tipo_vivienda", "etapa_sector", "banco", "numero_cuenta")
    etapa_sector = campo_etapa_sector()
    nombre_completo = forms.CharField(label="Nombre completo", max_length=180)
    identidad = forms.CharField(label="Identidad (opcional)", max_length=20, required=False)
    telefono = forms.CharField(label="Teléfono (opcional)", max_length=30, required=False)
    correo = forms.EmailField(
        label="Correo electrónico (opcional)", max_length=254, required=False,
        help_text="El correo será el usuario de ingreso y recibirá las credenciales y los recibos. "
                  "Sin correo se usará la identidad, el teléfono o un código de residente, en ese orden.",
    )
    codigo_casa = forms.CharField(
        label="Referencia de la vivienda (opcional)", required=False,
        max_length=Casa._meta.get_field("codigo").max_length,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Frente a la cancha"}),
    )

    def __init__(self, *args, colonia, **kwargs):
        super().__init__(*args, **kwargs)
        self.colonia = colonia
        opciones_con_importes(self.fields["tipo_vivienda"], colonia)
        aplicar_bootstrap(self)

    def clean_correo(self):
        return correo_de_acceso(self.cleaned_data["correo"])

    def clean_identidad(self):
        return identidad_disponible(self.cleaned_data["identidad"])

    def clean_codigo_casa(self):
        codigo = " ".join(self.cleaned_data["codigo_casa"].splitlines())
        if codigo and Casa.objects.filter(colonia=self.colonia, codigo=codigo).filter(
            Q(activa=False) | Q(responsable_actual__isnull=False)
        ).exists():
            raise forms.ValidationError("Esta casa ya tiene responsable o está inactiva.")
        return codigo


PATRON_IDENTIDAD_HN = r"[0-9]{13}|[0-9]{4}-[0-9]{4}-[0-9]{5}"


class AltaResidenteTesoreriaForm(RegistrarResidenteForm):
    identidad = forms.CharField(
        label="Identidad (opcional)", max_length=15, required=False,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "0000-0000-00000",
                                      "pattern": PATRON_IDENTIDAD_HN}),
        help_text="Ingrese los 13 dígitos de la identidad hondureña.",
    )
    telefono = forms.CharField(
        label="Celular (opcional)", max_length=30, required=False,
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "tel-national",
                                      "placeholder": "9999-9999"}),
        help_text="Ingrese los 8 dígitos del celular. El código de Honduras (+504) ya está incluido.",
    )

    def clean_identidad(self):
        valor = self.cleaned_data["identidad"]
        if not valor:
            return None
        if not re.fullmatch(PATRON_IDENTIDAD_HN, valor):
            raise forms.ValidationError("Ingrese los 13 dígitos de la identidad en el formato 0000-0000-00000.")
        digitos = valor.replace("-", "")
        con_guiones = f"{digitos[:4]}-{digitos[4:8]}-{digitos[8:]}"
        return identidad_disponible(digitos, con_guiones)

    def clean_telefono(self):
        valor = self.cleaned_data["telefono"]
        if not valor:
            return ""
        numero = re.fullmatch(r"(?:(?:\+|00)?504[ -]?)?([0-9]{4})[ -]?([0-9]{4})", valor)
        if not numero:
            raise forms.ValidationError("Ingrese un celular de Honduras de 8 dígitos, por ejemplo 9999-9999.")
        return f"+504{numero[1]}{numero[2]}"
