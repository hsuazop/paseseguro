from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from django.core.exceptions import ValidationError
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils.exceptions import InvalidFileException

from colonias.models import importes_vivienda
from residentes.forms import RegistrarResidenteForm

COLUMNAS_ANTERIORES = ("nombre_completo", "codigo_casa", "tipo_vivienda", "correo", "identidad",
                       "telefono", "etapa_sector", "banco", "numero_cuenta")
COLUMNAS_DIRECCION = ("calle", "avenida", "bloque", "numero")
COLUMNAS = COLUMNAS_ANTERIORES + COLUMNAS_DIRECCION
ANCHOS = (34, 32, 22, 37, 24, 22, 19, 18, 27, 26, 26, 16, 20)


def prefijo_viviendas_importadas(archivo):
    """Una fila sin referencia conserva su código si se confirma o se sube el mismo archivo otra vez."""
    archivo.seek(0)
    firma = sha256(archivo.read()).hexdigest()[:24]
    archivo.seek(0)
    return f"IMP-{firma}"


def plantilla(colonia):
    importes = importes_vivienda(colonia, timezone.localdate())
    libro = Workbook()
    datos = libro.active
    datos.title = "Residentes"
    ejemplo = libro.create_sheet("Ejemplo")
    for hoja in (datos, ejemplo):
        hoja.append(COLUMNAS)
        hoja.freeze_panes = "A2"
        hoja.row_dimensions[1].height = 26
        for i, ancho in enumerate(ANCHOS, 1):
            columna = hoja.column_dimensions[get_column_letter(i)]
            columna.width = ancho
            columna.number_format = "@"
            celda = hoja.cell(1, i)
            celda.fill = PatternFill("solid", fgColor="193A57")
            celda.font = Font(color="FFFFFF", bold=True)
            celda.alignment = Alignment(vertical="center")
    for i, tipo in enumerate(importes, 1):
        ejemplo.append([f"Residente de ejemplo {i}", f"Bloque A, unidad {i}", tipo.label,
                        f"ejemplo{i}@example.com", f"080100000000{i}", "99990000", "1", "", "",
                        "Principal", "", "A", str(i)])
    guia = libro.create_sheet("Instrucciones")
    guia.column_dimensions["A"].width = 48
    guia.column_dimensions["B"].width = 80
    for fila in (("Residencial", colonia.nombre), ("Hoja que se importa", "Residentes. Escriba una fila por residente."),
                 ("Obligatorios", "Nombre completo y tipo de vivienda."),
                 ("codigo_casa", "Referencia opcional de la vivienda. Si se omite, se le asigna un código."),
                 ("Dirección (opcional)", "Complete los datos que conozca: calle, avenida, bloque y número de casa."),
                 ("Otros datos opcionales", "Correo, identidad, teléfono, etapa o sector (1 a 5), banco y número de cuenta."),
                 ("Banco", "BAC o FICOHSA. Conserve ceros iniciales en las identidades y cuentas."),
                 ("Usuario de ingreso", "Correo, identidad, teléfono sin separadores o código de residente, en ese orden."),
                 ("Entrega del acceso", "Con correo se envían las credenciales. Sin correo, tesorería las entrega en persona."),
                 ("Tipo habilitado", "Vigilancia mensual (L)")):
        guia.append(fila)
    for tipo, importe in importes.items():
        guia.append((tipo.label, importe))
        guia.cell(guia.max_row, 2).number_format = '"L " #,##0.00'
    for celda in guia["A"]:
        celda.font = Font(bold=True, color="193A57")
    opciones = '"' + ",".join(t.label for t in importes) + '"'
    validacion = DataValidation(type="list", formula1=opciones, allow_blank=False, showErrorMessage=True)
    validacion.error = "Seleccione un tipo habilitado."
    datos.add_data_validation(validacion)
    validacion.add("C2:C1048576")
    archivo = BytesIO()
    libro.save(archivo)
    return archivo.getvalue()


def leer_filas(archivo, colonia):
    prefijo = prefijo_viviendas_importadas(archivo)
    try:
        with ZipFile(archivo) as comprimido:
            if sum(f.file_size for f in comprimido.infolist()) > 50 * 1024 * 1024:
                raise ValidationError("El contenido descomprimido supera los 50 MB.")
        archivo.seek(0)
        libro = load_workbook(archivo, read_only=True, data_only=False)
    except (BadZipFile, InvalidFileException, KeyError, ValueError, ParseError, OSError) as exc:
        raise ValidationError("El archivo no es un libro Excel válido.") from exc
    try:
        if "Residentes" not in libro.sheetnames:
            raise ValidationError("Falta la hoja Residentes. Use la plantilla descargable.")
        hoja = libro["Residentes"]
        filas = hoja.iter_rows()
        encabezados = tuple(c.value for c in next(filas, ()))
        extras = encabezados[len(COLUMNAS_ANTERIORES):]
        if (encabezados[:len(COLUMNAS_ANTERIORES)] != COLUMNAS_ANTERIORES
                or not set(extras).issubset(COLUMNAS_DIRECCION) or len(set(extras)) != len(extras)):
            raise ValidationError("Los encabezados deben coincidir con la plantilla.")
        resultado, errores = [], []
        vistos = {campo: set() for campo in ("identidad", "codigo_casa", "correo")}
        for numero, celdas in enumerate(filas, 2):
            if all(c.value is None for c in celdas):
                continue
            datos = {campo: str(c.value).strip() if c.value is not None else "" for campo, c in zip(encabezados, celdas)}
            if not datos["codigo_casa"]:
                datos["codigo_casa"] = f"{prefijo}-{numero}"
            datos["tipo_vivienda"] = datos["tipo_vivienda"].upper()
            datos["banco"] = datos["banco"].upper()
            form = RegistrarResidenteForm(datos, colonia=colonia)
            form.is_valid()
            for campo, valores in vistos.items():
                valor = datos[campo].casefold()
                if valor and valor in valores:
                    form.add_error(campo, "Valor repetido en este archivo.")
                valores.add(valor)
            if any(c.data_type == "f" for c in celdas):
                form.add_error(None, "Use valores de texto en lugar de fórmulas.")
            if form.errors:
                errores.extend(f"Fila {numero} · {campo}: {mensaje}" for campo, mensajes in form.errors.items() for mensaje in mensajes)
            else:
                resultado.append({"numero": numero, "datos": form.cleaned_data})
        if errores:
            raise ValidationError(errores)
        if not resultado:
            raise ValidationError("La hoja Residentes está vacía. La hoja Ejemplo sirve de guía.")
        return resultado
    finally:
        libro.close()
