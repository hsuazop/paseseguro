"""El servidor usa OAuth de corta duración. Nunca enviar claves ni datos personales en FCM."""
from functools import lru_cache

from django.conf import settings

from .models import EntregaAviso, EntregaIngreso, EntregaSOS


class ErrorFCM(Exception):
    def __init__(self, response):
        self.response = response
        self.codigo = f"FCM_{response.status_code}"
        try:
            for detalle in response.json()["error"].get("details", []):
                if detalle.get("errorCode") in ("UNREGISTERED", "SENDER_ID_MISMATCH", "QUOTA_EXCEEDED",
                                                "UNAVAILABLE", "INTERNAL", "INVALID_ARGUMENT"):
                    self.codigo = detalle["errorCode"]
                    break
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        super().__init__(self.codigo)


@lru_cache(maxsize=1)
def cliente(ruta):
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.service_account import Credentials

    credencial = Credentials.from_service_account_file(
        ruta, scopes=["https://www.googleapis.com/auth/firebase.messaging"],
    )
    return AuthorizedSession(credencial, refresh_timeout=10), credencial.project_id


TIPOS = {"sos": EntregaSOS, "ingreso": EntregaIngreso, "aviso": EntregaAviso}


def enviar_android(item, *, ttl, urgencia):
    if settings.SETTINGS_MODULE == "myproject.settings_movil_local" and hasattr(settings, "FCM_ENVIO_DEMO"):
        return settings.FCM_ENVIO_DEMO(item, ttl=ttl, urgencia=urgencia)
    sesion, proyecto = cliente(settings.FCM_CREDENTIALS)
    tipo = next(clave for clave, modelo in TIPOS.items() if isinstance(item, modelo))
    mensaje = {
        "token": item.suscripcion.datos["token"],
        "data": {"tipo": tipo, "entrega": str(item.pk)},
        "android": {"ttl": f"{ttl}s", "priority": urgencia.upper()},
    }
    respuesta = sesion.post(f"https://fcm.googleapis.com/v1/projects/{proyecto}/messages:send",
                            json={"message": mensaje}, timeout=10)
    if not respuesta.ok:
        raise ErrorFCM(respuesta)
