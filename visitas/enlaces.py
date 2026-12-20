import base64
import re
from urllib.parse import unquote, urlsplit
from uuid import UUID

from django.urls import Resolver404, get_script_prefix, resolve, reverse
from django.utils.encoding import iri_to_uri


class TokenVisitaBase32:
    # Los 128 bits del UUID ocupan 26 caracteres. El último tiene dos bits de relleno.
    regex = "[A-Z2-7]{25}[AEIMQUY4]"

    def to_python(self, valor):
        return UUID(bytes=base64.b32decode(valor + "======"))

    def to_url(self, token):
        return base64.b32encode(UUID(str(token)).bytes).decode("ascii").rstrip("=")


def url_qr_visita(request, token):
    return request.build_absolute_uri(reverse("visita_compacta", args=[token]))


def token_desde_url_visita(request, codigo):
    try:
        enlace = urlsplit(codigo)
    except ValueError:
        return None
    if enlace.scheme not in ("http", "https") or enlace.netloc.lower() != request.get_host().lower():
        return None
    prefijo = iri_to_uri(get_script_prefix())
    if not enlace.path.startswith(prefijo):
        return None
    ruta = "/" + unquote(enlace.path[len(prefijo):])
    # Los pases anteriores también admitían el UUID escrito en mayúsculas en el lector.
    ruta = re.sub(r"(?<=/)[0-9A-Fa-f-]{36}(?=/$)", lambda m: m[0].lower(), ruta)
    try:
        destino = resolve(ruta)
    except Resolver404:
        return None
    if destino.url_name in ("visita_publica", "visita_compacta"):
        return destino.kwargs["token"]
    return None
