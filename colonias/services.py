from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook

from facturacion.models import TarifaEspecialCasa
from facturacion.services.cuotas import clasificar_vivienda
from residentes.models import Responsable
from residentes.services import asignar_responsable, crear_usuario_residente

from .models import Casa, Colonia, importes_vivienda
from .excel_residentes import COLUMNAS_DIRECCION, prefijo_viviendas_importadas


ENCABEZADOS = (
    "colonia", "codigo_casa", "numero", "bloque", "nombre_responsable",
    "identidad", "telefono", "cuota_especial", "correo",
)


def analizar_importacion(archivo, colonias_permitidas):
    prefijo = prefijo_viviendas_importadas(archivo)
    workbook = load_workbook(archivo, read_only=True, data_only=True)
    worksheet = workbook.active
    filas = worksheet.iter_rows(values_only=True)
    encabezados = tuple(str(v or "").strip().lower() for v in next(filas, ()))
    requeridas = set(ENCABEZADOS) - {"codigo_casa", "numero", "bloque"}
    conocidas = set(ENCABEZADOS) | {"calle", "avenida", "tipo_vivienda"}
    if not requeridas.issubset(encabezados) or any(encabezados.count(c) > 1 for c in conocidas):
        workbook.close()
        raise ValidationError("Los encabezados no coinciden con la plantilla esperada.")

    permitidas = {c.nombre.strip().lower(): c for c in colonias_permitidas}
    datos = []
    errores = []
    casas_archivo = set()
    identidades_archivo = {}
    for numero_fila, valores in enumerate(filas, start=2):
        if not any(v not in (None, "") for v in valores):
            continue
        fila = {k: str(v).strip() if v is not None else "" for k, v in zip(encabezados, valores) if k in conocidas}
        for campo in COLUMNAS_DIRECCION:
            fila.setdefault(campo, "")
        if not fila.get("codigo_casa"):
            fila["codigo_casa"] = f"{prefijo}-{numero_fila}"
        fila["fila"] = numero_fila
        colonia = permitidas.get(fila["colonia"].lower())
        errores_fila = []
        if not colonia:
            errores_fila.append("Colonia inexistente o no autorizada.")
        for campo in COLUMNAS_DIRECCION:
            limite = Casa._meta.get_field(campo).max_length
            if len(fila[campo]) > limite:
                errores_fila.append(f"El campo {campo} admite hasta {limite} caracteres.")
        if not fila["nombre_responsable"]:
            errores_fila.append("Falta el nombre del responsable.")
        try:
            if fila["correo"]:
                validate_email(fila["correo"])
        except ValidationError:
            errores_fila.append("Indique un correo electrónico válido para recibir los recibos.")

        clave_casa = (colonia.pk if colonia else None, fila["codigo_casa"].lower())
        if clave_casa in casas_archivo:
            errores_fila.append("Casa repetida dentro del archivo.")
        casas_archivo.add(clave_casa)
        if colonia and Casa.objects.filter(colonia=colonia, codigo__iexact=fila["codigo_casa"]).exists():
            errores_fila.append("La casa ya existe en el sistema.")

        identidad = fila["identidad"]
        nombre_previo = identidades_archivo.get(identidad)
        if identidad and nombre_previo and nombre_previo.lower() != fila["nombre_responsable"].lower():
            errores_fila.append("La identidad aparece con nombres diferentes.")
        identidades_archivo[identidad] = fila["nombre_responsable"]
        existente = Responsable.objects.filter(identidad=identidad).first() if identidad else None
        if existente and existente.nombre_completo.strip().lower() != fila["nombre_responsable"].lower():
            errores_fila.append("La identidad ya existe con otro nombre.")

        tipo = fila.get("tipo_vivienda", "").upper()
        if tipo and colonia and tipo not in importes_vivienda(colonia, timezone.localdate()):
            errores_fila.append("El tipo de vivienda no tiene tarifa habilitada en esta residencial.")
        if tipo and fila["cuota_especial"]:
            errores_fila.append("Para usar la cuota del tipo de vivienda, deje vacía la cuota especial.")
        fila["tipo_vivienda"] = tipo
        if fila["cuota_especial"]:
            try:
                cuota = Decimal(fila["cuota_especial"])
                if cuota <= 0:
                    raise InvalidOperation
                fila["cuota_especial"] = str(cuota.quantize(Decimal("0.01")))
            except (InvalidOperation, ValueError):
                errores_fila.append("La cuota especial debe ser un monto positivo.")

        fila["colonia_id"] = colonia.pk if colonia else None
        fila["errores"] = errores_fila
        datos.append(fila)
        errores.extend([f"Fila {numero_fila}: {error}" for error in errores_fila])
    workbook.close()
    if not datos:
        errores.append("El archivo no contiene filas de datos.")
    return datos, errores


@transaction.atomic
def guardar_importacion(datos, usuario):
    creadas = 0
    passwords = []
    for fila in datos:
        if fila.get("errores"):
            raise ValidationError("No se puede guardar una importacion con errores.")
        colonia = Colonia.objects.get(pk=fila["colonia_id"])
        correo = fila.get("correo", "").strip()
        if correo:
            validate_email(correo)
        identidad = fila.get("identidad") or None
        campos = {"nombre_completo": fila["nombre_responsable"], "telefono": fila["telefono"], "correo": correo}
        if identidad:
            responsable, _ = Responsable.objects.get_or_create(identidad=identidad, defaults=campos)
            if (responsable.nombre_completo.strip().casefold() != campos["nombre_completo"].strip().casefold()
                    or correo and responsable.correo.strip().lower() != correo.lower()):
                raise ValidationError("Los datos de la identidad no coinciden con el residente registrado.")
        else:
            responsable = Responsable.objects.create(**campos)
        cuenta, temporal = crear_usuario_residente(responsable)
        if temporal:
            passwords.append({"usuario": cuenta, "colonia": colonia, "password": temporal})
        casa = Casa.objects.create(
            colonia=colonia,
            codigo=fila["codigo_casa"],
            **{campo: fila.get(campo, "") for campo in COLUMNAS_DIRECCION},
            responsable_actual=None,
        )
        asignar_responsable(casa=casa, responsable=responsable, usuario=usuario, fecha_inicio=date.today())
        if fila.get("tipo_vivienda"):
            clasificar_vivienda(casa, fila["tipo_vivienda"], usuario)
        if fila.get("cuota_especial"):
            TarifaEspecialCasa.objects.create(
                casa=casa,
                tipo=TarifaEspecialCasa.Tipo.MONTO_FIJO,
                monto=Decimal(fila["cuota_especial"]),
                motivo="Importacion inicial",
                fecha_inicio=date.today(),
                usuario_que_autoriza=usuario,
            )
        creadas += 1
    return creadas, passwords
