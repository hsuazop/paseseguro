"""Prueba la API en un clúster PostgreSQL efímero y exclusivo de este proceso."""
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

RAIZ = Path(__file__).resolve().parents[1]


def probar(puerto, clave):
    sys.path.insert(0, str(RAIZ))
    os.environ["DJANGO_SETTINGS_MODULE"] = "myproject.settings_movil_local"
    from django.conf import settings
    from django.core.management import execute_from_command_line

    settings.DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql", "HOST": "127.0.0.1", "PORT": puerto,
        "USER": "prueba_movil", "PASSWORD": clave, "NAME": "postgres",
        "TEST": {"NAME": "test_api_movil"},
    }}
    execute_from_command_line(["manage.py", "test", "--noinput", *(sys.argv[1:] or ["api"])])


def main():
    carpeta = os.environ.get("PG_BIN")
    initdb = Path(carpeta) / "initdb" if carpeta else shutil.which("initdb")
    pg_ctl = Path(carpeta) / "pg_ctl" if carpeta else shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        sys.exit("Indicá la carpeta bin de PostgreSQL en PG_BIN.")
    if carpeta and os.name == "nt":
        initdb = initdb.with_suffix(".exe")
        pg_ctl = pg_ctl.with_suffix(".exe")
    with TemporaryDirectory(prefix="rs-api-") as temporal:
        datos = Path(temporal) / "datos"
        archivo = Path(temporal) / "inicio"
        clave = secrets.token_urlsafe(32)
        archivo.write_text(clave, encoding="ascii")
        subprocess.run([initdb, "-D", datos, "-U", "prueba_movil", "-A", "scram-sha-256",
                        "--pwfile", archivo, "--locale=C", "--encoding=UTF8"], check=True)
        archivo.unlink()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            puerto = sock.getsockname()[1]
        opciones = f"-h 127.0.0.1 -p {puerto}"
        if os.name != "nt":
            opciones += " -k ''"
        control = [pg_ctl, "-D", datos, "-w"]
        subprocess.run([*control, "-l", Path(temporal) / "pg.log", "-o", opciones, "start"], check=True)
        try:
            probar(puerto, clave)
        finally:
            subprocess.run([*control, "-m", "fast", "stop"], check=True)


if __name__ == "__main__":
    main()
