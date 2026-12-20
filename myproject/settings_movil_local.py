"""Entorno desechable para desarrollo móvil. Solo para el equipo local."""
from .settings import *  # noqa: F403

DEBUG = True
API_MOVIL_ACTIVA = True
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "10.0.2.2", "testserver"]
SECRET_KEY = "desarrollo-local-exclusivo-para-las-pruebas-de-residencial-segura"
DATOS_DEMO = BASE_DIR / "tmp" / "movil"
DATOS_DEMO.mkdir(parents=True, exist_ok=True)
# Evita carreras al actualizar el token y la sesión desde distintos hilos de la demo.
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3", "NAME": DATOS_DEMO / "demo.sqlite3",
    "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
}}
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
WEBPUSH_PUBLIC_KEY = WEBPUSH_PRIVATE_KEY = WEBPUSH_SUBJECT = FCM_CREDENTIALS = ""
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = False
MEDIA_ROOT = DATOS_DEMO / "media"
PRIVATE_MEDIA_ROOT = DATOS_DEMO / "privado"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
