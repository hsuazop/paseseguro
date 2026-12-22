import calendar
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from colonias.models import Casa, ClasificacionVivienda, Colonia, TarifasVivienda, TipoVivienda, importes_vivienda
from core.models import registrar_auditoria
from facturacion.models import AplicacionPago, ComprobantePago, CuotaMensual, TarifaColonia, TarifaEspecialCasa


CENTAVOS = Decimal("0.01")
INICIO_PAGOS_RETROACTIVOS = 2026 * 12


def cuotas_casa_primer_pago(colonia, primero, ultimo):
    return _cuotas_por_tipo(colonia, TipoVivienda.CASA, primero, ultimo)


def _cuotas_por_tipo(colonia, tipo, primero, ultimo):
    """Antes del primer tarifario, usa la cuota inicial configurada para ese tipo."""
    historial = list(colonia.tarifas_vivienda.order_by("desde").values_list("desde", tipo.lower()))
    if historial:
        importe = next((monto for _, monto in historial if monto is not None), None)
    else:
        importe = importes_vivienda(colonia, timezone.localdate()).get(tipo)
    cambios = {}
    for fecha, monto in historial:
        # Para un mes se toma la cuota vigente el día primero.
        periodo = fecha.year * 12 + fecha.month - 1 + (fecha.day > 1)
        if periodo < primero:
            importe = monto
        else:
            cambios[periodo] = monto
    importes = {}
    for periodo in range(primero, ultimo + 1):
        importe = cambios.get(periodo, importe)
        importes[periodo] = importe
    return importes


def calendario_comprobante(cuotas, *, permitir_atrasos=False):
    hoy = timezone.localdate()
    actual = hoy.year * 12 + hoy.month - 1
    primero = actual
    pagados, anulados = set(), set()
    for anio, mes, estado, saldo in cuotas.values_list("anio", "mes", "estado", "saldo"):
        periodo = anio * 12 + mes - 1
        if estado == CuotaMensual.Estado.ANULADA:
            anulados.add(periodo)
        elif estado == CuotaMensual.Estado.PAGADA or saldo <= 0:
            pagados.add(periodo)
        else:
            primero = min(primero, periodo)
    while primero in pagados or primero in anulados:
        primero += 1
    calendario = {
        "actual": actual,
        "inicio_anio_actual": hoy.year * 12,
        "fin_anio_siguiente": (hoy.year + 1) * 12 + 11,
        "primero": primero,
        "pagados": sorted(pagados),
        "anulados": sorted(anulados),
    }
    if permitir_atrasos:
        calendario["inicio_retroactivo"] = INICIO_PAGOS_RETROACTIVOS
    return calendario


def validar_orden_comprobante(periodos, calendario):
    primero = calendario["primero"]
    if periodos and "inicio_retroactivo" in calendario:
        inicio = periodos[0][0] * 12 + periodos[0][1] - 1
        if calendario["inicio_retroactivo"] <= inicio < primero:
            primero = inicio
    anio, mes = divmod(primero, 12)
    if [a * 12 + m - 1 for a, m in periodos] != list(range(primero, primero + len(periodos))):
        raise ValidationError(f"Selecciona meses consecutivos a partir de {mes + 1:02d}/{anio}, el primer mes pendiente.")
    bloqueados = set(calendario["pagados"]) | set(calendario["anulados"])
    if any(n in bloqueados for n in range(primero, primero + len(periodos))):
        raise ValidationError("La selección incluye un mes ya pagado o anulado.")


def importes_selector(casa, cuotas, *, permitir_atrasos=False):
    """Importes en centavos, con las mismas vigencias que la generación de cuotas."""
    base = Casa.objects.filter(colonia=casa.colonia, responsable_actual=casa.responsable_actual,
                               activa=True).select_related("colonia").order_by("pk").first()
    cambios = {2020 * 12}
    if permitir_atrasos:
        cambios.add(INICIO_PAGOS_RETROACTIVOS)
    cambios.update(d.year * 12 + d.month - 1 + (d.day > 1) for d in base.clasificaciones.values_list("desde", flat=True))
    cambios.update(d.year * 12 + d.month - 1 + (d.day > 1) for d in base.colonia.tarifas_vivienda.values_list("desde", flat=True))
    vigencias = (TarifaColonia.objects.filter(colonia=base.colonia, activa=True),
                 TarifaEspecialCasa.objects.filter(casa=base, activa=True))
    for tarifas in vigencias:
        for inicio, fin in tarifas.values_list("fecha_inicio", "fecha_fin"):
            cambios.add(inicio.year * 12 + inicio.month - 1 + (inicio.day > 1))
            if fin:
                cambios.add(fin.year * 12 + fin.month)
    estimados = []
    for periodo in sorted(p for p in cambios if 2020 * 12 <= p < 10000 * 12):
        anio, mes = divmod(periodo, 12)
        monto = obtener_monto_cuota(base, anio, mes + 1, permitir_atrasos=permitir_atrasos)
        estimados.append([periodo, int(monto * 100) if monto is not None else None])
    registrados = {
        anio * 12 + mes - 1: int(100 * (saldo if saldo > 0 else monto))
        for anio, mes, saldo, monto in cuotas.values_list("anio", "mes", "saldo", "monto_original")
    }
    return {"registrados": registrados, "estimados": estimados}


def validar_monto_meses(monto, saldos):
    total = sum(saldos)
    if not saldos or any(saldo <= 0 for saldo in saldos) or monto > total:
        raise ValidationError(f"El monto supera el saldo disponible de los meses seleccionados (L {total:,.2f}) o un mes ya está pagado.")
    if monto <= total - saldos[-1]:
        raise ValidationError("El pago se aplica primero al mes más antiguo. Selecciona solo los meses que alcanza a cubrir el comprobante.")


@transaction.atomic
def asegurar_cuota(*, casa, anio, mes, usuario=None, monto_inicial=None, permitir_atrasos=False):
    """One monthly charge per person; never rewrite an existing charge or payment."""
    fecha = date(anio, mes, 1)
    Colonia.objects.select_for_update().get(pk=casa.colonia_id)
    if not casa.activa or not casa.responsable_actual_id or not casa.responsable_actual.activo:
        raise ValidationError("La casa debe tener un responsable activo para registrar su cuota.")
    cuota = CuotaMensual.objects.filter(
        responsable=casa.responsable_actual, colonia=casa.colonia, anio=anio, mes=mes,
    ).first()
    if cuota:
        return cuota
    # Multiple homes belonging to one person use the same canonical home as batch generation.
    casa = Casa.objects.filter(
        colonia=casa.colonia, responsable_actual=casa.responsable_actual, activa=True,
    ).select_related("colonia", "responsable_actual").order_by("pk").first()
    monto = monto_inicial if monto_inicial is not None else obtener_monto_cuota(casa, anio, mes, permitir_atrasos=permitir_atrasos)
    if monto is None:
        raise ValidationError(f"No hay una cuota de vigilancia configurada para {mes:02d}/{anio}.")
    cuota = CuotaMensual.objects.create(
        casa=casa, responsable=casa.responsable_actual, colonia=casa.colonia,
        anio=anio, mes=mes, monto_original=monto, saldo=monto,
        fecha_vencimiento=fecha.replace(day=calendar.monthrange(anio, mes)[1]),
    )
    registrar_auditoria(usuario=usuario, accion="GENERACION_CUOTAS", objeto=cuota,
                        descripcion=f"Cuota de {cuota.periodo} generada automáticamente con tarifa L {monto:.2f}.")
    return cuota


def primer_comprobante_pendiente(casa):
    return ComprobantePago.objects.filter(
        colonia_id=casa.colonia_id, responsable_id=casa.responsable_actual_id,
        estado=ComprobantePago.Estado.PENDIENTE, pago__isnull=True,
    ).order_by("created_at", "pk").values_list("pk", flat=True).first()


def distribuir_pago_tesoreria(casa, datos, usuario, *, permitir_atrasos=True):
    """El llamador mantiene el bloqueo de la residencial hasta registrar el recibo."""
    pendiente = primer_comprobante_pendiente(casa)
    if pendiente:
        raise ValidationError(
            "Revise el comprobante pendiente #%(numero)s antes de registrar un pago manual.",
            code="comprobante_pendiente", params={"numero": pendiente},
        )
    periodos = datos.get("periodos") or [(datos["anio"], datos["mes"])]
    historial = CuotaMensual.objects.select_for_update().filter(colonia=casa.colonia, responsable=casa.responsable_actual)
    validar_orden_comprobante(periodos, calendario_comprobante(historial, permitir_atrasos=permitir_atrasos))
    cuotas = [
        asegurar_cuota(casa=casa, anio=anio, mes=mes, usuario=usuario, permitir_atrasos=permitir_atrasos)
        for anio, mes in periodos
    ]
    restante = datos["monto_total"]
    validar_monto_meses(restante, [c.saldo for c in cuotas])
    aplicaciones = []
    for cuota in cuotas:
        monto = min(cuota.saldo, restante)
        aplicaciones.append({"cuota_id": cuota.pk, "monto": monto})
        restante -= monto
    return aplicaciones


@transaction.atomic
def definir_tarifa(*, colonia, monto, anio, mes, usuario):
    inicio = date(anio, mes, 1)
    if inicio < timezone.localdate().replace(day=1):
        raise ValidationError("El cambio de tarifa debe iniciar este mes o en un mes futuro para conservar el historial.")
    Colonia.objects.select_for_update().get(pk=colonia.pk)
    if TarifaColonia.objects.filter(colonia=colonia, activa=True, fecha_inicio__gt=inicio).exists():
        raise ValidationError("Ya hay una tarifa programada después de este mes. Revise su vigencia antes de cambiarla.")
    anteriores = TarifaColonia.objects.filter(colonia=colonia, activa=True).filter(
        Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=inicio),
    )
    for anterior in anteriores:
        if anterior.fecha_inicio >= inicio:
            anterior.activa = False
        else:
            anterior.fecha_fin = inicio - timedelta(days=1)
        anterior.save()
    tarifa = TarifaColonia(colonia=colonia, monto=monto, fecha_inicio=inicio)
    tarifa.full_clean()
    tarifa.save()
    registrar_auditoria(usuario=usuario, accion="CREACION_TARIFA", objeto=tarifa,
                        descripcion=f"Cuota mensual automática de L {monto:.2f} desde {mes:02d}/{anio}.")
    hoy = timezone.localdate()
    generar_cuotas_mes(colonia=colonia, anio=hoy.year, mes=hoy.month, usuario=usuario)
    return tarifa


def _vigente(queryset, fecha):
    return queryset.filter(activa=True, fecha_inicio__lte=fecha).filter(
        Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=fecha)
    )


def obtener_monto_cuota(casa, anio, mes, *, permitir_atrasos=False):
    fecha = date(anio, mes, 1)
    tipo = casa.clasificaciones.filter(desde__lte=fecha).values_list("tipo", flat=True).first()
    if tipo:
        tarifas = importes_vivienda(casa.colonia, fecha)
        return tarifas.get(tipo) if permitir_atrasos else tarifas[tipo]
    tarifa_base = _vigente(TarifaColonia.objects.filter(colonia=casa.colonia), fecha).order_by("-fecha_inicio").first()
    monto_base = tarifa_base.monto if tarifa_base else casa.colonia.cuota_predeterminada

    especial = _vigente(TarifaEspecialCasa.objects.filter(casa=casa), fecha).order_by("-fecha_inicio").first()
    if permitir_atrasos and not (especial or tarifa_base) and anio * 12 + mes - 1 >= INICIO_PAGOS_RETROACTIVOS:
        # Un alta reciente puede cobrar meses anteriores a su primera clasificación.
        tipo_inicial = casa.clasificaciones.order_by("desde").values_list("tipo", flat=True).first()
        if tipo_inicial:
            periodo = anio * 12 + mes - 1
            return _cuotas_por_tipo(casa.colonia, tipo_inicial, periodo, periodo)[periodo]
    if not especial:
        return monto_base.quantize(CENTAVOS)
    if especial.tipo == TarifaEspecialCasa.Tipo.MONTO_FIJO:
        return especial.monto.quantize(CENTAVOS)
    return (monto_base * especial.porcentaje / Decimal("100")).quantize(CENTAVOS, rounding=ROUND_HALF_UP)


@transaction.atomic
def clasificar_vivienda(casa, tipo, usuario):
    tipo = TipoVivienda(tipo)
    desde = timezone.localdate().replace(day=1)
    Colonia.objects.select_for_update().get(pk=casa.colonia_id)
    casa = Casa.objects.select_for_update().get(pk=casa.pk, colonia_id=casa.colonia_id)
    if tipo not in importes_vivienda(casa.colonia, desde):
        raise ValidationError("El tipo de vivienda no tiene tarifa habilitada en esta residencial.")
    anterior = casa.clasificaciones.filter(desde__lte=desde).first()
    if anterior and anterior.tipo == tipo:
        return
    conservar_meses_solicitados(casa, desde, usuario)
    ClasificacionVivienda.objects.update_or_create(casa=casa, desde=desde, defaults={"tipo": tipo})
    actualizadas = actualizar_cuotas_vivienda(casa, desde, importes_vivienda(casa.colonia, desde)[tipo])
    registrar_auditoria(usuario=usuario, accion="TIPO_VIVIENDA", objeto=casa,
                        descripcion=f"{tipo.label} desde {desde:%m/%Y}. Cuotas actualizadas: {actualizadas}.",
                        anteriores={"tipo": anterior.tipo if anterior else None}, nuevos={"tipo": tipo})


def conservar_meses_solicitados(casa, desde, usuario):
    if not casa.activa or not casa.responsable_actual_id or not casa.responsable_actual.activo:
        return
    # Las inscripciones antiguas solo guardaban el período solicitado, sin vincular una cuota.
    solicitudes = ComprobantePago.objects.filter(
        responsable_id=casa.responsable_actual_id, colonia_id=casa.colonia_id,
        cuotas__isnull=True, estado=ComprobantePago.Estado.PENDIENTE,
    )
    for solicitud in solicitudes:
        for periodo in solicitud.periodos_solicitados:
            if (periodo["anio"], periodo["mes"]) >= (desde.year, desde.month):
                asegurar_cuota(casa=casa, usuario=usuario, anio=periodo["anio"], mes=periodo["mes"])


def actualizar_cuotas_vivienda(casa, desde, importe):
    if not casa.activa or not casa.responsable_actual_id:
        return 0
    casas = Casa.objects.filter(colonia_id=casa.colonia_id, activa=True, responsable_actual_id=casa.responsable_actual_id)
    if casas.order_by("pk").values_list("pk", flat=True).first() != casa.pk:
        return 0
    cuotas = CuotaMensual.objects.filter(
        responsable_id=casa.responsable_actual_id, colonia_id=casa.colonia_id,
        estado=CuotaMensual.Estado.PENDIENTE, monto_pagado=0,
    ).filter(Q(anio__gt=desde.year) | Q(anio=desde.year, mes__gte=desde.month))
    cuotas = cuotas.exclude(aplicaciones__isnull=False).exclude(comprobantes__isnull=False)
    solicitudes = ComprobantePago.objects.filter(
        responsable_id=casa.responsable_actual_id, colonia_id=casa.colonia_id,
        cuotas__isnull=True, estado=ComprobantePago.Estado.PENDIENTE,
    ).values_list("periodos_solicitados", flat=True)
    for periodos in solicitudes:
        for periodo in periodos:
            cuotas = cuotas.exclude(anio=periodo["anio"], mes=periodo["mes"])
    return cuotas.exclude(monto_original=importe).update(monto_original=importe, saldo=importe, updated_at=timezone.now())


def validar_tipos_habilitados(colonia, importes):
    if not importes:
        raise ValidationError("Configure al menos un tipo de vivienda con su cuota mensual.")
    if colonia.pk:
        from django.db.models import OuterRef, Subquery
        ultima = ClasificacionVivienda.objects.filter(casa_id=OuterRef("pk"), desde__lte=timezone.localdate()).values("tipo")[:1]
        usados = colonia.casas.annotate(tipo_actual=Subquery(ultima)).exclude(tipo_actual__isnull=True).values_list("tipo_actual", flat=True)
        faltan = set(usados) - set(importes)
        if faltan:
            raise ValidationError("Hay viviendas registradas de estos tipos: " + ", ".join(TipoVivienda(t).label for t in sorted(faltan)) + ". Conserve su tarifa o reclasifique las viviendas.")


@transaction.atomic
def definir_tarifas_vivienda(colonia, nuevos, usuario):
    desde = timezone.localdate().replace(day=1)
    Colonia.objects.select_for_update().get(pk=colonia.pk)
    anteriores = importes_vivienda(colonia, desde)
    validar_tipos_habilitados(colonia, nuevos)
    if anteriores == nuevos:
        return
    total = 0
    for vivienda in colonia.casas.filter(activa=True, responsable_actual__isnull=False, clasificaciones__isnull=False).distinct():
        tipo = vivienda.clasificaciones.filter(desde__lte=desde).values_list("tipo", flat=True).first()
        if tipo in nuevos and anteriores.get(tipo) != nuevos[tipo]:
            if tipo in anteriores:
                conservar_meses_solicitados(vivienda, desde, usuario)
            total += actualizar_cuotas_vivienda(vivienda, desde, nuevos[tipo])
    TarifasVivienda.objects.update_or_create(colonia=colonia, desde=desde, defaults={t.value.lower(): nuevos.get(t) for t in TipoVivienda})
    registrar_auditoria(usuario=usuario, accion="TARIFAS_VIVIENDA", objeto=colonia,
                        descripcion=f"Cuotas por tipo desde {desde:%m/%Y}. Cuotas actualizadas: {total}.",
                        anteriores={k: str(v) for k, v in anteriores.items()}, nuevos={k: str(v) for k, v in nuevos.items()})


@transaction.atomic
def generar_cuotas_mes(*, colonia, anio, mes, usuario=None):
    if mes not in range(1, 13):
        raise ValidationError("El mes debe estar entre 1 y 12.")
    creadas = 0
    existentes = 0
    errores = []
    Colonia.objects.select_for_update().get(pk=colonia.pk)
    existentes_ids = set(CuotaMensual.objects.filter(colonia=colonia, anio=anio, mes=mes).values_list("responsable_id", flat=True))

    vistos = set()
    casas = Casa.objects.select_related("colonia", "responsable_actual").filter(
        colonia=colonia,
        activa=True,
        responsable_actual__isnull=False,
        responsable_actual__activo=True,
    ).order_by("pk")
    for casa in casas:
        responsable = casa.responsable_actual
        if responsable.pk in vistos:
            continue
        vistos.add(responsable.pk)
        if responsable.pk in existentes_ids:
            existentes += 1
            continue
        try:
            asegurar_cuota(casa=casa, anio=anio, mes=mes, usuario=usuario)
        except ValidationError as exc:
            errores.extend(exc.messages)
            continue
        creadas += 1

    if creadas:
        registrar_auditoria(
            usuario=usuario,
            accion="GENERACION_CUOTAS",
            objeto=colonia,
            descripcion=f"Se generaron {creadas} cuotas para {mes:02d}/{anio}.",
            nuevos={"anio": anio, "mes": mes, "creadas": creadas, "existentes": existentes},
        )
    return {"creadas": creadas, "existentes": existentes, "errores": errores}


def recalcular_cuota(cuota):
    if cuota.estado == CuotaMensual.Estado.ANULADA:
        return cuota
    pagado = cuota.aplicaciones.filter(pago__anulado=False).aggregate(total=Sum("monto_aplicado"))["total"] or Decimal("0.00")
    pagado = pagado.quantize(CENTAVOS)
    saldo = max(cuota.monto_original - pagado, Decimal("0.00")).quantize(CENTAVOS)
    if pagado <= 0:
        estado = CuotaMensual.Estado.PENDIENTE
    elif pagado < cuota.monto_original:
        estado = CuotaMensual.Estado.PARCIAL
    else:
        estado = CuotaMensual.Estado.PAGADA
    CuotaMensual.objects.filter(pk=cuota.pk).update(monto_pagado=pagado, saldo=saldo, estado=estado)
    cuota.monto_pagado = pagado
    cuota.saldo = saldo
    cuota.estado = estado
    return cuota


def obtener_saldo_responsable(responsable, colonia=None):
    cuotas = responsable.cuotas.exclude(estado=CuotaMensual.Estado.ANULADA)
    if colonia is not None:
        cuotas = cuotas.filter(colonia=colonia)
    return cuotas.aggregate(total=Sum("saldo"))["total"] or Decimal("0.00")


def obtener_saldo_casa(casa):
    """Compatibilidad de interfaz: el saldo pertenece a la persona, la casa solo da el contexto."""
    if not casa.responsable_actual_id:
        return Decimal("0.00")
    return obtener_saldo_responsable(casa.responsable_actual, casa.colonia)
