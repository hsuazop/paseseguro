import re
import secrets
from datetime import timedelta
from smtplib import SMTPException
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.core.validators import validate_email
from django.template.loader import render_to_string
from django.utils import timezone

from core.models import registrar_auditoria
from accounts.models import User

from accounts.permissions import colonias_permitidas
from colonias.models import Casa, Colonia

from .models import CasaResponsable, Responsable


def generar_clave_residente():
    # Se omiten i, l, o, 0 y 1 para facilitar su lectura y transcripción.
    alfabeto = "abcdefghjkmnpqrstuvwxyz23456789"
    while True:
        clave = "".join(secrets.choice(alfabeto) for _ in range(8))
        if not clave.isalpha() and not clave.isdigit():
            return clave


def correo_de_acceso(correo, *, excluir=None):
    correo = (correo or "").strip().lower()
    if correo:
        validate_email(correo)
        if len(correo) > User._meta.get_field("username").max_length:
            raise ValidationError("El correo de ingreso debe tener como máximo 150 caracteres.")
        if User.objects.exclude(pk=excluir).filter(Q(username__iexact=correo) | Q(email__iexact=correo)).exists():
            raise ValidationError("Este correo ya está registrado. Verifique el acceso existente.")
    return correo


@transaction.atomic
def crear_usuario_residente(responsable, password=None):
    actual = Responsable.objects.select_for_update().get(pk=responsable.pk)
    if actual.usuario_id:
        responsable.usuario = actual.usuario
        return actual.usuario, None
    correo = correo_de_acceso(actual.correo)
    telefono = (actual.telefono or "").strip()
    numero = re.sub(r"[^0-9]", "", telefono) if re.fullmatch(r"[+0-9() .-]+", telefono) else ""
    fijo = correo or actual.identidad
    codigo = f"residente-{actual.pk}"
    candidato = fijo or numero or codigo
    partes = actual.nombre_completo.strip().split(maxsplit=1)
    password = password or generar_clave_residente()
    while True:
        try:
            with transaction.atomic():
                usuario = User.objects.create_user(
                    username=candidato, identidad=actual.identidad, email=correo,
                    first_name=partes[0][:150] if partes else "",
                    last_name=partes[1][:150] if len(partes) > 1 else "",
                    rol=User.Rol.RESIDENTE, password=password,
                )
            break
        except IntegrityError:
            if not User.objects.filter(username=candidato).exists():
                raise
            if fijo:
                raise ValidationError("El usuario de ingreso ya está registrado.")
            candidato = codigo if candidato == numero else f"{codigo}-{uuid4().hex[:8]}"
    responsable.usuario = usuario
    responsable.save(update_fields=("usuario", "updated_at"))
    return usuario, password


def enviar_credenciales_residente(usuario, clave, colonia, enlace, *, restablecida=False):
    nombre_sitio = colonia.nombre if colonia else "Residencial Segura"
    html = None
    if restablecida:
        emisor = "Superadministración" if usuario.rol in (User.Rol.TESORERO, User.Rol.GUARDIA) else "Tesorería"
        aviso = f"{emisor} generó una nueva contraseña para tu acceso a {nombre_sitio}."
    else:
        aviso = f"Te has registrado exitosamente en {nombre_sitio}."
    if usuario.es_residente_portal:
        etiqueta = "Contraseña"
        indicacion = "Puedes cambiarla cuando quieras desde tu perfil."
        if not restablecida:
            try:
                validate_email(usuario.username)
            except ValidationError:
                aviso_correo = ""
            else:
                if usuario.username.casefold() == usuario.email.strip().casefold():
                    aviso_correo = "Tu correo electrónico es tu usuario"
                else:
                    aviso_correo = "Usa este correo electrónico como usuario"
            html = render_to_string("residentes/correo_alta.html", {
                "nombre": usuario.nombre_completo, "aviso": aviso, "titulo_usuario": aviso_correo or "Tu usuario de ingreso",
                "usuario": usuario.username, "clave": clave, "enlace": enlace, "indicacion": indicacion,
            })
            if aviso_correo:
                aviso += f"\n\n{aviso_correo}."
    else:
        etiqueta = "Contraseña temporal"
        indicacion = "Cambia tu contraseña al primer ingreso."
    cuerpo = (
        f"Hola, {usuario.nombre_completo}.\n\n{aviso}\n"
        f"Usuario: {usuario.username}\n{etiqueta}: {clave}\nIngreso: {enlace}\n\n{indicacion}"
    )
    asunto = f"Tu acceso a {colonia.nombre.removeprefix('Residencial ')}" if colonia else "Tu acceso a Residencial Segura"
    try:
        return send_mail(asunto, cuerpo + "\n\nResidencial Segura", settings.DEFAULT_FROM_EMAIL,
                         [usuario.email], html_message=html) == 1
    except (OSError, SMTPException):
        return False


@transaction.atomic
def asignar_responsable(*, casa, responsable, usuario, fecha_inicio=None):
    fecha_inicio = fecha_inicio or timezone.localdate()
    anterior = casa.responsable_actual
    activo = CasaResponsable.objects.select_for_update().filter(casa=casa, activo=True).first()
    if anterior == responsable and activo:
        return casa
    if anterior == responsable and not activo:
        CasaResponsable.objects.create(
            casa=casa, responsable=responsable, fecha_inicio=fecha_inicio, activo=True,
        )
        return casa
    if activo:
        if fecha_inicio < activo.fecha_inicio:
            raise ValidationError("La nueva fecha de inicio no puede ser anterior al historial vigente.")
        activo.activo = False
        activo.fecha_fin = fecha_inicio - timedelta(days=1)
        activo.save(update_fields=("activo", "fecha_fin", "updated_at"))

    CasaResponsable.objects.create(
        casa=casa,
        responsable=responsable,
        fecha_inicio=fecha_inicio,
        activo=True,
    )
    casa.responsable_actual = responsable
    casa.save(update_fields=("responsable_actual", "updated_at"))
    registrar_auditoria(
        usuario=usuario,
        accion="CAMBIO_RESPONSABLE",
        objeto=casa,
        descripcion=f"Responsable actual cambiado a {responsable.nombre_completo}.",
        anteriores={"responsable_id": anterior.pk if anterior else None},
        nuevos={"responsable_id": responsable.pk},
    )
    return casa


def obtener_vivienda_alta(colonia, datos, *, permitir_existente=True):
    """Obtiene la vivienda dentro de la transacción que bloquea la colonia del alta."""
    ubicacion = {campo: datos[campo] for campo in ("calle", "avenida", "bloque", "numero") if datos.get(campo)}
    viviendas = Casa.objects.select_for_update()
    codigo = (datos.get("codigo_casa") or "").strip()
    if not codigo:
        while True:
            codigo = f"Vivienda {uuid4().hex[:12].upper()}"
            casa, creada = viviendas.get_or_create(colonia=colonia, codigo=codigo, defaults=ubicacion)
            if creada:
                return casa
    if not permitir_existente:
        if viviendas.filter(colonia=colonia, codigo__iexact=codigo).exists():
            raise ValidationError("Esta casa ya está registrada.")
        return Casa.objects.create(colonia=colonia, codigo=codigo, **ubicacion)
    casa, creada = viviendas.get_or_create(colonia=colonia, codigo=codigo, defaults=ubicacion)
    if not casa.activa or casa.responsable_actual_id:
        raise ValidationError("La casa ya tiene responsable o está inactiva.")
    if not creada and ubicacion:
        for campo, valor in ubicacion.items():
            setattr(casa, campo, valor)
        casa.save(update_fields=[*ubicacion, "updated_at"])
    return casa


@transaction.atomic
def registrar_residente(*, colonia, usuario, datos, vehiculo=None, crear_usuario=True, activo=True):
    if not colonias_permitidas(usuario).filter(pk=colonia.pk, activa=True).exists():
        raise PermissionDenied
    if not Colonia.objects.select_for_update().filter(pk=colonia.pk, activa=True).exists():
        raise ValidationError("La residencial ya no está activa.")
    correo = (datos.get("correo") or "").strip()
    casa = obtener_vivienda_alta(colonia, datos)
    responsable = Responsable(
        nombre_completo=datos["nombre_completo"], identidad=datos.get("identidad") or None,
        telefono=datos.get("telefono", ""), correo=correo, creado_por=usuario, activo=activo,
        etapa_sector=datos.get("etapa_sector", 1),
        banco=datos.get("banco", ""), numero_cuenta=datos.get("numero_cuenta", ""),
    )
    responsable.full_clean()
    responsable.save()
    temporal = None
    if crear_usuario:
        _, temporal = crear_usuario_residente(responsable)
    asignar_responsable(casa=casa, responsable=responsable, usuario=usuario)
    from facturacion.services.cuotas import clasificar_vivienda
    clasificar_vivienda(casa, datos["tipo_vivienda"], usuario)
    if vehiculo is not None:
        vehiculo.casa = casa
        vehiculo.colonia = colonia
        vehiculo.responsable = responsable
        vehiculo.full_clean()
        vehiculo.save()
        registrar_auditoria(usuario=usuario, accion="CREAR", objeto=vehiculo,
                            descripcion="Vehículo registrado junto con el residente desde tesorería.")
    registrar_auditoria(usuario=usuario, accion="CREACION_RESPONSABLE", objeto=responsable,
                        descripcion="Residente registrado y asignado a su vivienda.")
    return casa, temporal
