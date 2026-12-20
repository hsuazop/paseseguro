from decimal import Decimal

from django.db.models import Q, Sum

from facturacion.models import CuotaMensual


def balance_mensual(aplicaciones, gastos):
    """Agrupa la recaudación por período de cuota y el gasto por su período contable."""
    ingresos = aplicaciones.order_by().values_list(
        "pago__colonia__nombre", "cuota_mensual__anio", "cuota_mensual__mes",
    ).annotate(total=Sum(
        "monto_aplicado",
        filter=Q(pago__anulado=False) & ~Q(cuota_mensual__estado=CuotaMensual.Estado.ANULADA),
        default=Decimal("0.00"),
    ))
    egresos = gastos.order_by().values_list("colonia__nombre", "anio", "mes").annotate(total=Sum("monto"))
    filas = {}
    nombres_meses = dict(CuotaMensual.MESES)
    cero = Decimal("0.00")
    totales = {"recaudado": cero, "gastos": cero, "saldo": cero}
    for campo, movimientos in (("recaudado", ingresos), ("gastos", egresos)):
        for colonia, anio, mes, monto in movimientos:
            fila = filas.setdefault((colonia, anio, mes), {
                "colonia": colonia, "anio": anio, "mes": mes, "nombre": nombres_meses[mes],
                "recaudado": cero, "gastos": cero, "saldo": cero,
            })
            fila[campo] = monto
            fila["saldo"] = fila["recaudado"] - fila["gastos"]
            totales[campo] += monto
    totales["saldo"] = totales["recaudado"] - totales["gastos"]
    return sorted(filas.values(), key=lambda f: (-f["anio"], -f["mes"], f["colonia"])), totales
