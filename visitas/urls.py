from django.urls import path, register_converter

from . import ingresos, views
from .enlaces import TokenVisitaBase32


register_converter(TokenVisitaBase32, "visita32")

urlpatterns = [
    path("mi-cuenta/<int:casa_id>/visitas/", views.visitas_lista, name="visitas_lista"),
    path("mi-cuenta/<int:casa_id>/visitas/nueva/", views.visita_crear, name="visita_crear"),
    path("mi-cuenta/<int:casa_id>/visitas/<int:pk>/", views.visita_detalle, name="visita_detalle"),
    path("mi-cuenta/<int:casa_id>/visitas/<int:pk>/cancelar/", views.visita_cancelar, name="visita_cancelar"),
    path("mi-cuenta/<int:casa_id>/mi-qr/", views.qr_residente, name="qr_residente"),
    path("mi-cuenta/<int:casa_id>/mi-qr/token/", views.token_qr_residente, name="token_qr_residente"),
    path("accesos/residente/<str:token>/", views.verificar_qr_residente, name="verificar_qr_residente"),
    path("accesos/visita/<uuid:token>/", views.visita_publica, name="visita_publica"),
    path("V/<visita32:token>", views.visita_publica, name="visita_compacta"),
    path("accesos/visita/<uuid:token>/qr.png", views.imagen_qr_visita, name="imagen_qr_visita"),
    path("accesos/visita/<uuid:token>/pase.png", views.tarjeta_visita, name="tarjeta_visita"),
    path("control/visitas/escanear/", ingresos.escanear, name="escanear_visita"),
    path("control/visitas/ingresos/<int:pk>/", ingresos.detalle, name="detalle_ingreso_visita"),
    path("control/visitas/ingresos/<int:pk>/foto/", ingresos.foto, name="foto_ingreso_visita"),
    path("control/visitas/", views.visitas_control, name="visitas_control"),
    path("control/visitas/<int:pk>/entrada/", ingresos.registrar, name="visita_registrar_acceso"),
]
