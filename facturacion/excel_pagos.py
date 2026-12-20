import re
from datetime import date

from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from .models import CuotaMensual


MONEDA = '"L" #,##0.00;[Red]("L" #,##0.00);"L" 0.00'
PERIODO = "mm/yyyy"
FECHA = "dd/mm/yyyy"
TEXTO_NO_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
FONDO_ENCABEZADO = PatternFill("solid", fgColor="163B65")
FUENTE_ENCABEZADO = Font(bold=True, color="FFFFFF")
FONDO_TOTAL = PatternFill("solid", fgColor="DCECE8")
FUENTE_TOTAL = Font(bold=True, color="12443B")


def _fila(hoja, valores, formatos=None, *, encabezado=False, total=False):
    formatos = formatos or {}
    celdas = []
    for columna, valor in enumerate(valores, 1):
        if isinstance(valor, str):
            # Un nombre, una referencia o una descripción siempre son texto, incluso si empiezan con "=".
            celda = WriteOnlyCell(hoja, value=TEXTO_NO_XML.sub("", valor))
            celda.data_type = "s"
        else:
            celda = WriteOnlyCell(hoja, value=valor)
        if columna in formatos:
            celda.number_format = formatos[columna]
        if encabezado:
            celda.fill = FONDO_ENCABEZADO
            celda.font = FUENTE_ENCABEZADO
        elif total:
            celda.fill = FONDO_TOTAL
            celda.font = FUENTE_TOTAL
        celdas.append(celda)
    hoja.append(celdas)


def _hoja(libro, titulo, columnas):
    hoja = libro.create_sheet(titulo)
    hoja.freeze_panes = "A2"
    hoja.sheet_view.showGridLines = False
    hoja.row_dimensions[1].height = 22
    for indice, (_, ancho) in enumerate(columnas, 1):
        hoja.column_dimensions[get_column_letter(indice)].width = ancho
    _fila(hoja, [nombre for nombre, _ in columnas], encabezado=True)
    return hoja


def respuesta_excel_pagos(*, pagos, gastos, meses, totales):
    libro = Workbook(write_only=True)
    resumen = _hoja(libro, "Resumen mensual", [
        ("Residencial", 33), ("Mes", 17), ("Recaudado", 20), ("Gastos", 20), ("Saldo neto", 20),
    ])
    recibos = _hoja(libro, "Pagos", [
        ("Recibo", 22), ("Fecha de pago", 18), ("Residencial", 33), ("Vivienda", 24),
        ("Residente", 32), ("Monto del recibo", 21), ("Método de pago", 21), ("Estado", 16),
        ("Referencia", 26), ("Registrado por", 31), ("Observaciones", 45), ("Motivo de anulación", 40),
    ])
    aplicaciones = _hoja(libro, "Aplicaciones", [
        ("Recibo", 22), ("Residencial", 33), ("Mes de la cuota", 20), ("Monto aplicado", 20),
        ("Estado de la aplicación", 28), ("Ingreso en el balance", 25),
    ])
    egresos = _hoja(libro, "Gastos", [
        ("N.º de gasto", 16), ("Residencial", 33), ("Mes del gasto", 19), ("Tipo de gasto", 27),
        ("Descripción", 55), ("Monto del gasto", 21), ("Registrado por", 31),
    ])

    fila_resumen = 1
    formatos_resumen = {2: PERIODO, 3: MONEDA, 4: MONEDA, 5: MONEDA}
    for fila_resumen, mes in enumerate(meses, 2):
        _fila(resumen, [
            mes["colonia"], date(mes["anio"], mes["mes"], 1),
            mes["recaudado"], mes["gastos"], mes["saldo"],
        ], formatos_resumen)
    resumen.auto_filter.ref = f"A1:E{fila_resumen}"
    _fila(resumen, [
        "Total general", None, totales["recaudado"], totales["gastos"], totales["saldo"],
    ], formatos_resumen, total=True)

    fila_pago = fila_aplicacion = 1
    for fila_pago, pago in enumerate(pagos, 2):
        _fila(recibos, [
            pago.numero_recibo, pago.fecha_pago, pago.colonia.nombre, pago.casa.codigo,
            pago.responsable.nombre_completo, pago.monto_total, pago.get_metodo_pago_display(),
            "Anulado" if pago.anulado else "Activo", pago.referencia,
            pago.usuario_que_registra.nombre_completo, pago.observaciones, pago.motivo_anulacion,
        ], {2: FECHA, 6: MONEDA})
        for aplicacion in pago.aplicaciones_reporte:
            cuota = aplicacion.cuota_mensual
            estado = "Vigente"
            if pago.anulado:
                estado = "Pago anulado"
            elif cuota.estado == CuotaMensual.Estado.ANULADA:
                estado = "Cuota anulada"
            _fila(aplicaciones, [
                pago.numero_recibo, pago.colonia.nombre, date(cuota.anio, cuota.mes, 1),
                aplicacion.monto_aplicado, estado, aplicacion.monto_aplicado if estado == "Vigente" else 0,
            ], {3: PERIODO, 4: MONEDA, 6: MONEDA})
            fila_aplicacion += 1
    recibos.auto_filter.ref = f"A1:L{fila_pago}"
    aplicaciones.auto_filter.ref = f"A1:F{fila_aplicacion}"

    fila_gasto = 1
    for fila_gasto, gasto in enumerate(gastos, 2):
        _fila(egresos, [
            gasto.pk, gasto.colonia.nombre, date(gasto.anio, gasto.mes, 1), gasto.get_tipo_display(),
            gasto.descripcion, gasto.monto, gasto.registrado_por.nombre_completo,
        ], {3: PERIODO, 6: MONEDA})
    egresos.auto_filter.ref = f"A1:G{fila_gasto}"

    respuesta = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    respuesta["Content-Disposition"] = 'attachment; filename="pagos-y-gastos.xlsx"'
    libro.save(respuesta)
    return respuesta
