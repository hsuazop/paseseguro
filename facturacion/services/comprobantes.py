from decimal import Decimal
from datetime import timedelta
from email.utils import make_msgid
from functools import cached_property, partial
import logging
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMultiAlternatives, send_mail
from django.template.loader import render_to_string
from facturacion.pdf import generar_recibo_pdf
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from core.models import registrar_auditoria
from comunidad.avisos import Tipo, encolar_aviso
from accounts.permissions import colonias_permitidas
from colonias.models import Casa, Colonia, VILLA_OLIMPICA
from facturacion.models import ComprobantePago, ComprobanteCuota, CuotaMensual, Pago
from residentes.models import ComprobanteInscripcion
from .cuotas import asegurar_cuota, distribuir_pago_tesoreria, validar_monto_meses, validar_orden_comprobante, calendario_comprobante
from .pagos import registrar_pago
from .abonos import aplicaciones_por_mes, validar_seleccion


def registrar_comprobante_residente(*, casa, usuario, form):
    """Registra un envío validado en el portal o en la app. Tesorería aplica el pago al aprobarlo."""
    comprobante = None
    try:
        with transaction.atomic():
            seleccion = form.cleaned_data["periodos"]
            Colonia.objects.select_for_update().get(pk=casa.colonia_id)
            # La asignación pudo cambiar mientras se adjuntaba el archivo.
            vigente = Casa.objects.select_for_update(of=("self",)).filter(
                pk=casa.pk, activa=True, colonia_id=casa.colonia_id, colonia__activa=True,
                responsable_actual_id=casa.responsable_actual_id, responsable_actual__usuario=usuario,
                responsable_actual__activo=True,
            ).exists()
            if not vigente:
                raise PermissionDenied
            distribuido = form.abonos is not None
            validar_seleccion(casa, seleccion, distribuido=distribuido)
            solicitados = [{"anio": a, "mes": m} for a, m in seleccion]
            if distribuido:
                for periodo in solicitados:
                    periodo["monto"] = str(form.abonos[periodo["anio"], periodo["mes"]])
            else:
                form.calendario = calendario_comprobante(form.cuotas_residente.select_for_update())
                validar_orden_comprobante(seleccion, form.calendario)
            ids = [asegurar_cuota(casa=casa, anio=anio, mes=mes, usuario=usuario,
                                  permitir_atrasos=distribuido).pk for anio, mes in seleccion]
            elegidas = list(CuotaMensual.objects.select_for_update().filter(pk__in=ids).order_by("anio", "mes"))
            if any(c.estado in (CuotaMensual.Estado.PAGADA, CuotaMensual.Estado.ANULADA) for c in elegidas):
                raise ValidationError("Una cuota cambió de estado. Revisa los meses seleccionados.")
            if distribuido:
                aplicaciones_por_mes(elegidas, solicitados, form.cleaned_data["monto"])
            else:
                validar_monto_meses(form.cleaned_data["monto"], [c.saldo for c in elegidas])
            periodos = ", ".join(c.periodo for c in elegidas)
            comprobante = form.save(commit=False)
            comprobante.casa = casa
            comprobante.colonia = casa.colonia
            comprobante.responsable = casa.responsable_actual
            comprobante.enviado_por = usuario
            comprobante.fecha_pago = timezone.localdate()
            comprobante.periodos_solicitados = solicitados
            comprobante.full_clean(exclude=("cuotas",))
            comprobante.save()
            ComprobanteCuota.objects.bulk_create([ComprobanteCuota(comprobante=comprobante, cuota=c) for c in elegidas])
            registrar_auditoria(
                usuario=usuario,
                accion="ENVIO_COMPROBANTE",
                objeto=comprobante,
                descripcion=f"Comprobante por L {comprobante.monto:.2f} para {periodos} enviado.",
            )
            return comprobante, periodos
    except Exception:
        # El almacenamiento de archivos no participa en la transacción de la base.
        if comprobante is not None and comprobante.archivo and comprobante.archivo._committed:
            comprobante.archivo.delete(save=False)
        raise


def registrar_comprobante_tesoreria(*, colonia, usuario, datos):
    item = None
    try:
        with transaction.atomic():
            if not colonias_permitidas(usuario).filter(pk=colonia.pk, activa=True).exists():
                raise PermissionDenied
            Colonia.objects.select_for_update().get(pk=colonia.pk)
            anterior = ComprobantePago.objects.filter(registro_tesoreria=datos["operacion"]).first()
            if anterior:
                if anterior.colonia_id != colonia.pk or anterior.enviado_por_id != usuario.pk:
                    raise PermissionDenied
                return anterior.pago
            casa = Casa.objects.select_for_update().filter(pk=datos["casa"].pk, colonia=colonia, activa=True).first()
            if not casa or not casa.responsable_actual or not casa.responsable_actual.activo:
                raise ValidationError("Seleccione una casa con residente activo.")
            aplicaciones = distribuir_pago_tesoreria(casa, datos, usuario)
            pago = registrar_pago(
                casa=casa, responsable=casa.responsable_actual, fecha_pago=datos["fecha_pago"],
                monto_total=datos["monto_total"], metodo_pago=datos["metodo_pago"], usuario=usuario,
                referencia=datos.get("referencia", ""),
                observaciones=datos["observaciones"], aplicaciones=aplicaciones,
            )
            item = ComprobantePago(
                casa=casa, colonia=colonia, responsable=casa.responsable_actual, enviado_por=usuario,
                revisado_por=usuario, revisado_en=timezone.now(), estado=ComprobantePago.Estado.APROBADO,
                pago=pago, registro_tesoreria=datos["operacion"], fecha_pago=pago.fecha_pago, monto=pago.monto_total,
                metodo_pago=pago.metodo_pago, banco=datos["banco"], numero_cuenta=datos["numero_cuenta"],
                archivo=datos["archivo"], referencia=pago.referencia, comentario=datos["observaciones"],
                periodos_solicitados=[{"anio": a, "mes": m} for a, m in (datos.get("periodos") or [(datos["anio"], datos["mes"])])],
            )
            item.full_clean()
            item.save()
            ComprobanteCuota.objects.bulk_create([ComprobanteCuota(comprobante=item, cuota_id=a["cuota_id"]) for a in aplicaciones])
            registrar_auditoria(usuario=usuario, accion="REGISTRO_COMPROBANTE_TESORERIA", objeto=item,
                                descripcion=f"Comprobante registrado por Tesorería. Recibo {pago.numero_recibo}.")
            return pago
    except Exception:
        if item is not None and item.archivo and item.archivo._committed:
            item.archivo.delete(save=False)
        raise


def _es_anticipo_de_inscripcion(item, seleccion, originales, historial):
    if not seleccion or seleccion != originales:
        return False
    anio, mes = seleccion[0]
    if (anio, mes) <= (item.fecha_pago.year, item.fecha_pago.month):
        return False
    if item.periodos_solicitados != [{"anio": a, "mes": m} for a, m in seleccion]:
        return False
    if not ComprobanteInscripcion.objects.filter(
        registro__confirmado=True, registro__colonia_id=item.colonia_id,
        registro__responsable_id=item.responsable_id, archivo=item.archivo.name, anio=anio, mes=mes,
    ).exists():
        return False
    # El alta crea las primeras cuotas en orden bajo el bloqueo de la residencial.
    # Una cuota generada después del alta conserva su saldo sin desplazar este anticipo.
    primera_cuota_alta = item.cuotas.order_by("pk").values_list("pk", flat=True).first()
    return not historial.filter(pk__lt=primera_cuota_alta).exists()


def aviso_cuotas_pagadas(item, cuotas):
    pagadas = sorted(
        (c for c in cuotas if c.colonia_id == item.colonia_id and c.responsable_id == item.responsable_id
         and c.estado != CuotaMensual.Estado.ANULADA and (c.estado == CuotaMensual.Estado.PAGADA or c.saldo <= 0)),
        key=lambda c: (c.anio, c.mes),
    )
    if not pagadas:
        return None
    recibos = list(Pago.objects.filter(
        colonia_id=item.colonia_id, responsable_id=item.responsable_id, anulado=False,
        aplicaciones__cuota_mensual__in=pagadas,
    ).order_by("pk").values("pk", "numero_recibo", comprobante_id=F("comprobante_origen__pk")).distinct())
    meses = ", ".join(c.periodo for c in pagadas)
    mensaje = f"Ya se pagó la cuota de {meses}." if len(pagadas) == 1 else f"Ya se pagaron las cuotas de {meses}."
    for recibo in recibos:
        origen = recibo["comprobante_id"]
        detalle = f" (comprobante #{origen})" if origen else ""
        mensaje += f" Recibo {recibo['numero_recibo']}{detalle}."
    return {"mensaje": mensaje, "recibos": recibos}


def _aplicar_revision(item, datos, usuario):
    if item.pago_id or item.estado == ComprobantePago.Estado.APROBADO:
        raise ValidationError('Este comprobante ya está registrado. No se puede volver a aplicar ni cambiar su período desde esta solicitud.')
    item.referencia = datos.get("referencia", item.referencia).strip()
    anteriores = list(item.cuotas.order_by('anio', 'mes').values('anio', 'mes'))
    if not item.periodos_solicitados:
        item.periodos_solicitados = anteriores
    anio, mes = datos.get('anio'), datos.get('mes')
    if (item.tiene_distribucion or len(item.periodos_solicitados) > 1) and (anio or mes):
        raise ValidationError("Este comprobante se revisa con los meses seleccionados por el residente.")
    if not item.tiene_distribucion and not anio and not mes and not anteriores and len(item.periodos_solicitados) == 1 and datos['estado'] == ComprobantePago.Estado.APROBADO:
        periodo = item.periodos_solicitados[0]
        anio, mes = periodo['anio'], periodo['mes']
    if datos["estado"] == ComprobantePago.Estado.APROBADO:
        Colonia.objects.select_for_update().get(pk=item.colonia_id)
        historial = CuotaMensual.objects.select_for_update().filter(colonia=item.colonia, responsable=item.responsable)
        seleccionadas = historial.filter(anio=anio, mes=mes) if anio and mes else historial.filter(comprobantes=item)
        aviso = aviso_cuotas_pagadas(item, seleccionadas)
        if aviso:
            raise ValidationError("%(mensaje)s", code="cuotas_ya_pagadas", params=aviso)
        if item.tiene_distribucion:
            if not Casa.objects.select_for_update().filter(pk=item.casa_id, activa=True,
                    colonia_id=item.colonia_id, responsable_actual_id=item.responsable_id).exists():
                raise ValidationError("La asignación de la vivienda cambió. Revisá el comprobante.")
        elif usuario.rol == "TESORERO":
            originales = [(p["anio"], p["mes"]) for p in anteriores]
            seleccion = [(anio, mes)] if anio and mes else originales
            calendario = calendario_comprobante(historial)
            if seleccion:
                inicio = seleccion[0][0] * 12 + seleccion[0][1] - 1
                if inicio > calendario["primero"] and _es_anticipo_de_inscripcion(item, seleccion, originales, historial):
                    calendario["primero"] = inicio
            validar_orden_comprobante(seleccion, calendario)
    if anio and mes:
        if item.casa.responsable_actual_id != item.responsable_id:
            raise ValidationError('El responsable de la casa cambió. Revisa la asignación antes de modificar el período.')
        cuota = asegurar_cuota(casa=item.casa, anio=anio, mes=mes, usuario=usuario)
        if cuota.responsable_id != item.responsable_id or cuota.colonia_id != item.colonia_id:
            raise ValidationError('El período no corresponde a este residente.')
        item.conceptos.all().delete()
        ComprobanteCuota.objects.create(comprobante=item, cuota=cuota)
    if datos['estado'] == ComprobantePago.Estado.APROBADO:
        cuotas = list(CuotaMensual.objects.select_for_update().filter(comprobantes=item, saldo__gt=0,
            responsable_id=item.responsable_id, colonia_id=item.colonia_id).exclude(estado=CuotaMensual.Estado.ANULADA).order_by('anio', 'mes', 'pk'))
        if item.tiene_distribucion:
            aplicaciones = aplicaciones_por_mes(cuotas, item.periodos_solicitados, item.monto)
        else:
            restante = item.monto
            if len(item.periodos_solicitados) > 1:
                if [{'anio': c.anio, 'mes': c.mes} for c in cuotas] != sorted(item.periodos_solicitados, key=lambda p: (p['anio'], p['mes'])):
                    raise ValidationError("Una de las cuotas seleccionadas ya no está disponible. Revisa los saldos antes de aprobar.")
                validar_monto_meses(restante, [c.saldo for c in cuotas])
            aplicaciones = []
            for cuota in cuotas:
                monto = min(cuota.saldo, restante)
                if monto > Decimal('0'):
                    aplicaciones.append({'cuota_id': cuota.pk, 'monto': monto})
                    restante -= monto
            if restante > 0:
                raise ValidationError('El monto supera el saldo disponible del período seleccionado. No se registró ningún pago.')
        item.pago = registrar_pago(casa=item.casa, responsable=item.responsable, fecha_pago=item.fecha_pago,
            monto_total=item.monto, metodo_pago=item.metodo_pago, referencia=item.referencia,
            observaciones=f'Generado al aprobar comprobante #{item.pk}.', aplicaciones=aplicaciones, usuario=usuario)
    item.estado = datos['estado']
    item.comentario_revision = datos['comentario_revision']
    item.revisado_por = usuario
    item.revisado_en = timezone.now()
    return anteriores


def _retirar_archivo_sin_uso(storage, nombre):
    if not (ComprobantePago.objects.filter(archivo=nombre).exists()
            or ComprobanteInscripcion.objects.filter(archivo=nombre).exists()):
        storage.delete(nombre)


def revisar_comprobante(pk, datos, usuario):
    reemplazo = datos.get("archivo_reemplazo")
    archivo_nuevo = None
    try:
        # La escritura física y la confirmación del pago deben resolverse en esta operación.
        with transaction.atomic(durable=bool(reemplazo)):
            item = ComprobantePago.objects.select_for_update().get(pk=pk)
            anterior = item.estado
            periodos_anteriores = _aplicar_revision(item, datos, usuario)
            original = item.archivo.name
            if reemplazo:
                item.archivo = reemplazo
                archivo_nuevo = item.archivo
            item.save()
            if item.estado == ComprobantePago.Estado.RECHAZADO and item.estado != anterior:
                encolar_aviso(item, Tipo.RECHAZO)
            if archivo_nuevo and original and archivo_nuevo.name != original:
                ComprobanteInscripcion.objects.filter(
                    registro__confirmado=True, registro__colonia_id=item.colonia_id,
                    registro__responsable_id=item.responsable_id, archivo=original,
                ).update(archivo=archivo_nuevo.name)
                transaction.on_commit(partial(_retirar_archivo_sin_uso, archivo_nuevo.storage, original), robust=True)
            registrar_auditoria(
                usuario=usuario, accion='REVISION_COMPROBANTE', objeto=item,
                descripcion=f'Comprobante cambiado de {anterior} a {item.estado}.',
                anteriores={'estado': anterior, 'periodos': periodos_anteriores},
                nuevos={'estado': item.estado, 'periodos': list(item.cuotas.values('anio', 'mes')),
                        'archivo_reemplazado': bool(reemplazo)},
            )
    except Exception:
        if archivo_nuevo is not None and archivo_nuevo._committed:
            _retirar_archivo_sin_uso(archivo_nuevo.storage, archivo_nuevo.name)
        raise
    return item


class CorreoReciboConSello(EmailMultiAlternatives):
    @cached_property
    def cid_sello(self):
        return make_msgid(domain="residencialsegura.com")[1:-1]

    def message(self, **kwargs):
        mensaje = super().message(**kwargs)
        html = mensaje.get_body(preferencelist=("html",))
        sello = settings.BASE_DIR / "facturacion" / "assets" / "sello-comite-seguridad.png"
        html.add_related(sello.read_bytes(), maintype="image", subtype="png",
                         cid=f"<{self.cid_sello}>", disposition="inline")
        return mensaje


def enviar_recibo(pago, destinatario):
    if not destinatario:
        return "sin_correo", "Pago registrado. El residente no tiene correo para recibir el PDF."
    try:
        validate_email(destinatario)
        aplicaciones = list(pago.aplicaciones.select_related("cuota_mensual").order_by("cuota_mensual__anio", "cuota_mensual__mes"))
        detalle = "\n".join(f"{a.cuota_mensual.periodo}: L {a.monto_aplicado:,.2f}" for a in aplicaciones)
        texto = (f"Recibo {pago.numero_recibo} · Pagado\n{pago.colonia.nombre} · Vivienda {pago.casa.codigo}\n"
                 f"{pago.responsable.nombre_completo}\nFecha: {pago.fecha_pago:%d/%m/%Y}\n{detalle}\n"
                 f"Total recibido: L {pago.monto_total:,.2f}\nAdjuntamos su recibo en PDF.")
        con_sello = pago.colonia.nombre.strip().casefold() in (VILLA_OLIMPICA.casefold(), "residencial villa olimpica")
        tipo_correo = EmailMultiAlternatives
        if con_sello:
            tipo_correo = CorreoReciboConSello
            texto += f"\n\nTesorería · {pago.colonia.nombre}\nComité de Seguridad"
        correo = tipo_correo(f"Recibo {pago.numero_recibo} · {pago.colonia.nombre}", texto,
                             settings.DEFAULT_FROM_EMAIL, [destinatario])
        contexto = {"pago": pago, "aplicaciones": aplicaciones, "sello_cid": correo.cid_sello if con_sello else None}
        correo.attach_alternative(render_to_string("facturacion/correo_recibo.html", contexto), "text/html")
        correo.attach(f"{pago.numero_recibo}.pdf", generar_recibo_pdf(pago), "application/pdf")
        if correo.send(fail_silently=False) != 1:
            raise OSError("Correo no aceptado")
    except ValidationError:
        return "error", "El correo del residente no es válido. Revise su dirección."
    except Exception:
        import logging
        logging.getLogger(__name__).exception("Fallo preparando o enviando recibo %s", pago.pk)
        return "error", "El pago está registrado, pero no se pudo enviar el recibo PDF. Revise el servicio de correo."
    return "enviado", "El servidor de correo aceptó el recibo con el PDF adjunto."


@transaction.atomic
def enviar_estado_comprobante(pk, usuario, *, solo_primera_vez=False):
    """Only notify: never modifies approval, period, payment or balances."""
    item = ComprobantePago.objects.select_for_update().get(pk=pk)
    destinatario = item.correo_residente
    if not destinatario:
        return 'sin_correo', 'El residente no tiene correo registrado; no se envió correo.'
    try:
        validate_email(destinatario)
    except ValidationError:
        return 'error', 'El correo del residente no es válido. Corrígelo antes de enviar.'
    if item.correo_enviado_en and item.correo_estado == item.estado_notificacion and (solo_primera_vez or item.correo_enviado_en > timezone.now()-timedelta(seconds=30)):
        return 'reciente', 'El correo de este estado ya se envió hace unos segundos.'
    smtp = settings.EMAIL_BACKEND == 'django.core.mail.backends.smtp.EmailBackend'
    if smtp and (not settings.EMAIL_HOST or not settings.DEFAULT_FROM_EMAIL):
        item.correo_error = 'Falta configurar el servidor de correo y su remitente.'
        item.save(update_fields=['correo_error'])
        return 'error', item.correo_error
    periodos = ', '.join(c.periodo for c in item.cuotas.order_by('anio','mes')) or 'Sin período asignado'
    estado = item.estado_visible
    body = (f'Hola, {item.responsable.nombre_completo}.\n\n'
        f'Estado de tu comprobante #{item.pk}: {estado}.\n'
        f'Residencial: {item.colonia.nombre}\nCasa: {item.casa.codigo}\n'
        f'Monto: L {item.monto:.2f}\nPeríodo: {periodos}\n'
        f'Comentario de tesorería: {item.comentario_revision or "Sin comentario"}\n\nResidencial Segura')
    if item.estado_notificacion == ComprobantePago.Estado.APROBADO and item.pago_id:
        resultado, mensaje = enviar_recibo(item.pago, destinatario)
        if resultado != "enviado":
            item.correo_error = mensaje
            item.save(update_fields=["correo_error"])
            return resultado, mensaje
    else:
        try:
            sent = send_mail(f'Residencial Segura · Comprobante #{item.pk}: {estado}', body,
                             settings.DEFAULT_FROM_EMAIL, [destinatario], fail_silently=False)
            if sent != 1: raise RuntimeError('Mail not accepted')
        except Exception:
            item.correo_error = 'No se pudo enviar el correo. Puedes reintentar con Enviar correo.'
            item.save(update_fields=['correo_error'])
            return 'error', item.correo_error
    item.correo_enviado_en = timezone.now()
    item.correo_estado = item.estado_notificacion
    item.correo_error = ''
    item.save(update_fields=['correo_enviado_en','correo_estado','correo_error'])
    registrar_auditoria(usuario=usuario, accion='CORREO_COMPROBANTE', objeto=item,
                       descripcion=f'Correo de estado {item.estado_notificacion} aceptado por el servidor de correo.')
    return 'enviado', 'Correo enviado al residente.'
