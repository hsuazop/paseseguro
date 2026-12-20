import logging
from secrets import token_hex

from django.middleware.csrf import REASON_CSRF_TOKEN_MISSING, REASON_NO_CSRF_COOKIE
from django.shortcuts import render


logger = logging.getLogger(__name__)


def _motivo_csrf(reason):
    if reason == REASON_NO_CSRF_COOKIE:
        return "cookie_ausente"
    if reason == REASON_CSRF_TOKEN_MISSING:
        return "token_ausente"
    if reason.startswith("CSRF cookie "):
        return "cookie_invalida"
    if reason.startswith("CSRF token from "):
        return "token_invalido"
    if reason.startswith("Origin checking failed"):
        return "origen_rechazado"
    if reason.startswith("Referer checking failed"):
        return "referencia_rechazada"
    return "otro"


def csrf_failure(request, reason=""):
    context = {}
    if getattr(request.resolver_match, "url_name", None) == "comprobante_enviar":
        codigo = token_hex(6).upper()
        context["codigo_soporte"] = codigo
        tamano = request.META.get("CONTENT_LENGTH") or ""
        logger.warning(
            "Comprobante rechazado por CSRF codigo=%s motivo=%s bytes_declarados=%s multipart=%s",
            codigo, _motivo_csrf(reason),
            tamano if tamano.isascii() and tamano.isdecimal() and len(tamano) <= 12 else "desconocido",
            request.content_type == "multipart/form-data",
        )
    return render(request, "403_csrf.html", context, status=403)
