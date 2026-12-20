from decimal import Decimal
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from core.models import TimeStampedModel


VILLA_OLIMPICA = "Residencial Villa Olímpica"


def validar_google_maps_url(valor):
    error = ValidationError("Pegá un enlace de Google Maps o elegí la ubicación en el mapa.")
    try:
        url = urlsplit(valor)
    except ValueError:
        raise error from None
    if url.scheme != "https" or "\\" in valor:
        raise error
    dominio = url.netloc.lower().removesuffix(":443")
    if dominio == "maps.app.goo.gl" and url.path.strip("/"):
        return
    if dominio == "goo.gl" and url.path.startswith("/maps/") and url.path[6:].strip("/"):
        return
    dominios_google = {
        "google.com", "google.hn", "google.com.hn", "google.com.sv", "google.com.gt",
        "google.com.ni", "google.co.cr", "google.com.pa", "google.com.mx", "google.es",
        "google.com.ar", "google.com.bo", "google.cl", "google.com.co", "google.com.do",
        "google.com.ec", "google.com.pe", "google.com.py", "google.com.uy", "google.co.ve",
        "google.ca", "google.co.uk", "google.de", "google.fr", "google.com.br",
    }
    if dominio.removeprefix("www.").removeprefix("maps.") in dominios_google:
        if url.path == "/maps" or url.path.startswith("/maps/"):
            return
        if dominio.startswith("maps.") and url.path in ("", "/"):
            return
    raise error


class Colonia(TimeStampedModel):
    cuota_predeterminada = models.DecimalField(
        "Cuota mensual predeterminada (L)", max_digits=12, decimal_places=2,
        default=Decimal("700.00"), db_default=Decimal("700.00"),
        validators=[MinValueValidator(Decimal("0.01"))],
        help_text="Se usa al generar cuotas para meses sin una tarifa específica vigente.",
    )
    nombre = models.CharField(max_length=160, unique=True)
    imagen = models.ImageField(
        "Imagen de la colonia", upload_to="colonias/imagenes/%Y/%m/", max_length=255, blank=True, default="", db_default="",
    )
    descripcion = models.TextField(blank=True)
    direccion = models.CharField(max_length=255, blank=True)
    google_maps_url = models.URLField(
        "Referencia de Google Maps", max_length=2048, blank=True, default="", db_default="",
        validators=[validar_google_maps_url],
    )
    telefono = models.CharField(max_length=30, blank=True)
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ("nombre",)

    def __str__(self):
        return self.nombre


class Casa(TimeStampedModel):
    colonia = models.ForeignKey(Colonia, on_delete=models.PROTECT, related_name="casas")
    codigo = models.CharField(max_length=255)
    numero = models.CharField(max_length=255, blank=True)
    bloque = models.CharField(max_length=40, blank=True)
    calle = models.CharField(max_length=100, blank=True)
    avenida = models.CharField(max_length=100, blank=True, default="", db_default="")
    referencia = models.CharField(max_length=255, blank=True)
    responsable_actual = models.ForeignKey(
        "residentes.Responsable",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="casas_actuales",
    )
    activa = models.BooleanField(default=True)

    class Meta:
        ordering = ("colonia__nombre", "codigo")
        constraints = [
            models.UniqueConstraint(fields=("colonia", "codigo"), name="casa_codigo_unico_colonia"),
        ]

    def clean(self):
        if self.responsable_actual_id and not self.activa:
            raise ValidationError("Una casa inactiva no debe tener un responsable actual activo.")

    def __str__(self):
        return f"{self.colonia} - Casa {self.codigo}"


class TipoVivienda(models.TextChoices):
    CASA = "CASA", "Casa"
    APARTAMENTO = "APARTAMENTO", "Apartamento"

    CUARTO = "CUARTO", "Cuarto"
    NEGOCIO = "NEGOCIO", "Negocio"
    OTROS = "OTROS", "Otros"


class ClasificacionVivienda(models.Model):
    casa = models.ForeignKey(Casa, on_delete=models.CASCADE, related_name="clasificaciones")
    desde = models.DateField()
    tipo = models.CharField("Tipo de vivienda", max_length=12, choices=TipoVivienda.choices)

    class Meta:
        ordering = ("-desde",)
        constraints = [
            models.UniqueConstraint(fields=("casa", "desde"), name="clasificacion_unica_casa_mes"),
        ]


class TarifasVivienda(models.Model):
    colonia = models.ForeignKey(Colonia, on_delete=models.CASCADE, related_name="tarifas_vivienda")
    desde = models.DateField()
    casa = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    apartamento = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    cuarto = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    negocio = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])
    otros = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))])

    class Meta:
        ordering = ("-desde",)
        constraints = [
            models.UniqueConstraint(fields=("colonia", "desde"), name="tarifas_vivienda_unicas_mes"),
            models.CheckConstraint(condition=models.Q(casa__gt=0, apartamento__gt=0, cuarto__gt=0, negocio__gt=0, otros__gt=0), name="tarifas_vivienda_positivas"),
        ]


def importes_vivienda(colonia, fecha):
    tarifas = colonia.tarifas_vivienda.filter(desde__lte=fecha).first() if colonia and colonia.pk else None
    if tarifas:
        return {tipo: monto for tipo in TipoVivienda if (monto := getattr(tarifas, tipo.value.lower())) is not None}
    return {TipoVivienda.CASA: Decimal("700.00"), TipoVivienda.APARTAMENTO: Decimal("400.00")}

class ImportacionResidentes(models.Model):
    colonia = models.ForeignKey("colonias.Colonia", on_delete=models.CASCADE, related_name="importaciones")
    administrador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    filas = models.JSONField(default=list)
    total = models.PositiveIntegerField()
    procesadas = models.PositiveIntegerField(default=0)
    sin_aviso = models.JSONField(default=list)
    iniciada = models.BooleanField(default=False)
    creada = models.DateTimeField(auto_now_add=True)

