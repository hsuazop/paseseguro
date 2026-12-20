"""Emisor de la demo por SSH. No copia la clave ni accede a las tablas del servidor."""
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time

import django
from django.conf import settings
from django.db import close_old_connections, connection, OperationalError

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
os.environ["DJANGO_SETTINGS_MODULE"] = "myproject.settings_movil_local"
django.setup()

from comunidad.models import EntregaSOS, EntregaAviso
from comunidad.push import procesar_lote
from tmp.rs_opal_connection import APP, connect  # Configuración privada de este equipo.

# La orden remota solo usa el cliente FCM existente. Los datos viajan por la entrada
# estándar del canal SSH, nunca en argumentos ni en registros de consola.
REMOTO = """
import sys, json, django
django.setup()
from comunidad.models import EntregaSOS, EntregaAviso, SuscripcionPush
from comunidad.fcm import enviar_android
d = json.load(sys.stdin)
obj = {"sos": EntregaSOS, "aviso": EntregaAviso}[d["tipo"]](
    pk=d["entrega"], suscripcion=SuscripcionPush(datos={"canal": "android", "token": d["token"]})
)
enviar_android(obj, ttl=d["ttl"], urgencia="high")
print("ACEPTADA-DEMO")
"""
COMANDO = (f"set -e; set -a; . {APP}/production.env; set +a; cd {APP}/myproject; "
           "export DJANGO_SETTINGS_MODULE=myproject.settings PYTHONDONTWRITEBYTECODE=1; "
           f"exec {APP}/env/bin/python -c " + shlex.quote(REMOTO))


def enviar(item, *, ttl, urgencia):
    sub = item.suscripcion
    nuevo = isinstance(item, EntregaSOS)
    confirmacion = isinstance(item, EntregaAviso) and item.tipo == EntregaAviso.Tipo.SOS_ATENDIDO
    token = sub.datos.get("token", "")
    if (not sub.android or not sub.datos.get("solo_sos") or not (nuevo or confirmacion)
            or sub.usuario.username != ("guardia.demo" if nuevo else "residente.demo")
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{32,4096}", token)):
        raise ValueError("Destino fuera de la demo.")
    datos = {"tipo": "sos" if nuevo else "aviso", "entrega": item.pk, "token": token, "ttl": min(ttl, 120)}
    with connect() as canal:
        entrada, salida, _ = canal.exec_command(COMANDO, timeout=30)
        entrada.write(json.dumps(datos))
        entrada.flush()
        entrada.channel.shutdown_write()
        respuesta = salida.read()
        if salida.channel.recv_exit_status() or b"ACEPTADA-DEMO" not in respuesta:
            raise RuntimeError("FCM no confirmó la entrega de prueba.")
    print("FCM aceptó el aviso de prueba", datos["tipo"], flush=True)


if __name__ == "__main__":
    if (settings.SETTINGS_MODULE != "myproject.settings_movil_local" or settings.FCM_CREDENTIALS
            or connection.vendor != "sqlite"
            or Path(connection.settings_dict["NAME"]).resolve() != BASE / "tmp/movil/demo.sqlite3"):
        raise SystemExit("Solo se permite la base de la demo local.")
    marca = settings.DATOS_DEMO / "push.activo"
    if marca.exists() and time.time() - marca.stat().st_mtime < 45:
        raise SystemExit("Ya existe un emisor activo.")
    settings.FCM_ENVIO_DEMO = enviar
    print("Emisor local de SOS listo.", flush=True)
    try:
        while True:
            close_old_connections()
            marca.touch()
            try:
                procesar_lote()
            except OperationalError:
                print("La base de prueba está ocupada, se reintentará.", flush=True)
            time.sleep(1)
    finally:
        marca.unlink(missing_ok=True)
