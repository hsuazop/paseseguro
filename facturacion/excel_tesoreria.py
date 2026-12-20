from decimal import Decimal

from django.http import HttpResponse
from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .excel_pagos import FECHA, FONDO_ENCABEZADO, FONDO_TOTAL, MONEDA, TEXTO_NO_XML
from .models import CuotaMensual


def _texto(celda, valor):
    celda.value = TEXTO_NO_XML.sub("", valor)
    celda.data_type = "s"


def respuesta_excel_mes(*, colonia, anio, mes, aplicaciones):
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Pagos del mes"
    hoja.sheet_view.showGridLines = False
    hoja.freeze_panes = "A7"
    columnas = (
        ("Nombre completo", 46), ("Fecha de pago", 18), ("Recibo", 28),
        ("Método de pago", 21), ("Monto aplicado al mes", 26),
    )
    for indice, (titulo, ancho) in enumerate(columnas, 1):
        hoja.column_dimensions[get_column_letter(indice)].width = ancho
        celda = hoja.cell(6, indice, titulo)
        celda.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        celda.fill = FONDO_ENCABEZADO
        celda.alignment = Alignment(vertical="center", indent=1)

    periodo = f"{dict(CuotaMensual.MESES)[mes].lower()} de {anio}"
    for fila, texto, tamano, alto in (
        (1, "Tesorería de Residencial Segura", 10, 20),
        (2, f"Pagos aplicados a {periodo}", 16, 31),
        (3, colonia.nombre, 11, 23),
    ):
        hoja.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=5)
        celda = hoja.cell(fila, 1)
        _texto(celda, texto)
        celda.fill = FONDO_ENCABEZADO
        celda.font = Font(name="Calibri", size=tamano, bold=fila == 2, color="FFFFFF")
        celda.alignment = Alignment(vertical="center", indent=1, wrap_text=True)
        hoja.row_dimensions[fila].height = alto

    hoja.merge_cells("A4:D4")
    hoja["A4"] = "Total aplicado al mes"
    for celda in (hoja["A4"], hoja["E4"]):
        celda.fill = FONDO_TOTAL
        celda.font = Font(name="Calibri", size=12, bold=True, color="12443B")
        celda.alignment = Alignment(horizontal="right", vertical="center", indent=1)
    hoja.row_dimensions[4].height = 29
    hoja.row_dimensions[5].height = 8
    hoja.row_dimensions[6].height = 26

    banda = PatternFill("solid", fgColor="EFF5F9")
    fuente_datos = Font(name="Calibri", size=11, color="22364D")
    fuente_importe = Font(name="Calibri", size=11, bold=True, color="12443B")
    ultimo = 6
    total = Decimal("0.00")
    for ultimo, aplicacion in enumerate(aplicaciones, 7):
        pago = aplicacion.pago
        valores = (pago.responsable.nombre_completo, pago.fecha_pago, pago.numero_recibo,
                   pago.get_metodo_pago_display(), aplicacion.monto_aplicado)
        for indice, valor in enumerate(valores, 1):
            celda = hoja.cell(ultimo, indice)
            if isinstance(valor, str):
                _texto(celda, valor)
            else:
                celda.value = valor
            celda.font = fuente_importe if indice == 5 else fuente_datos
            celda.alignment = Alignment(horizontal="right" if indice == 5 else "left",
                                        vertical="center", indent=1, wrap_text=indice == 1)
            if ultimo % 2 == 0:
                celda.fill = banda
        hoja.cell(ultimo, 2).number_format = FECHA
        hoja.cell(ultimo, 5).number_format = MONEDA
        total += aplicacion.monto_aplicado

    hoja["E4"] = total
    hoja["E4"].number_format = MONEDA
    hoja.auto_filter.ref = f"A6:E{ultimo}"
    hoja.print_title_rows = "1:6"
    hoja.print_area = f"A1:E{ultimo}"
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    hoja.page_setup.orientation = hoja.ORIENTATION_LANDSCAPE
    hoja.page_setup.paperSize = hoja.PAPERSIZE_LETTER
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.oddFooter.right.text = "Página &P de &N"

    respuesta = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    residencial = slugify(colonia.nombre) or str(colonia.pk)
    respuesta["Content-Disposition"] = f'attachment; filename="pagos-{residencial}-{anio}-{mes:02d}.xlsx"'
    libro.save(respuesta)
    return respuesta
