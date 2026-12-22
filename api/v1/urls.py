from django.conf import settings
from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from . import android, comprobantes, comunidad, ingresos, perfil, residencia, sesion, sos, vehiculos, visitas

app_name = "api_v1"
urlpatterns = [
    path("csrf/", sesion.Csrf.as_view(), name="csrf"),
    path("sesion/iniciar/", sesion.IniciarSesion.as_view(), name="iniciar"),
    path("sesion/", sesion.Sesion.as_view(), name="sesion"),
    path("android/sos/", android.AndroidSOS.as_view(), name="android_sos"),
    path("sos/activas/", sos.Seguimiento.as_view(), name="seguimiento_sos"),
    path("casas/<int:casa_id>/cuenta/", residencia.Cuenta.as_view(), name="cuenta"),
    path("casas/<int:casa_id>/comprobantes/", comprobantes.Comprobantes.as_view(), name="comprobantes"),
    path("casas/<int:casa_id>/comprobantes/calendario/", comprobantes.Calendario.as_view(), name="calendario"),
    path("casas/<int:casa_id>/perfil/", perfil.MiPerfil.as_view(), name="perfil"),
    path("casas/<int:casa_id>/vehiculos/", vehiculos.MisVehiculos.as_view(), name="vehiculos"),
    path("casas/<int:casa_id>/comunicados/", comunidad.Comunicados.as_view(), name="comunicados"),
    path("casas/<int:casa_id>/comunicados/<int:pk>/<str:tipo>/",
         comunidad.ArchivoComunicado.as_view(), name="archivo_comunicado"),
    path("casas/<int:casa_id>/clasificados/", comunidad.Clasificados.as_view(), name="clasificados"),
    path("casas/<int:casa_id>/clasificados/<int:pk>/imagen/",
         comunidad.ImagenClasificado.as_view(), name="imagen_clasificado"),
    path("casas/<int:casa_id>/visitas/", visitas.Pases.as_view(), name="pases"),
    path("casas/<int:casa_id>/visitas/<int:pk>/", visitas.CancelarPase.as_view(), name="cancelar"),
    path("casas/<int:casa_id>/sos/", sos.MisAlertas.as_view(), name="sos"),
    path("guardia/sos/", sos.Bandeja.as_view(), name="bandeja"),
    path("guardia/sos/<int:pk>/", sos.GestionAlerta.as_view(), name="gestionar"),
    path("guardia/visitas/verificar/", visitas.VerificarPase.as_view(), name="verificar"),
    path("guardia/visitas/manual/", ingresos.VisitaManual.as_view(), name="visita_manual"),
    path("guardia/visitas/<int:pk>/ingresos/", visitas.RegistrarIngreso.as_view(), name="ingresos"),
]

if settings.DEBUG and settings.API_MOVIL_ACTIVA:
    urlpatterns += [
        path("esquema/", SpectacularAPIView.as_view(), name="esquema"),
        path("docs/", SpectacularSwaggerView.as_view(url_name="api_v1:esquema"), name="docs"),
    ]
