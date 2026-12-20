from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse


class PasswordTemporalMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.user.debe_cambiar_password:
            if request.path_info.startswith("/api/v1/"):
                if request.method == "DELETE" and request.path_info == reverse("api_v1:sesion"):
                    return self.get_response(request)
                return JsonResponse(
                    {"detail": "Actualizá tu contraseña temporal en el portal antes de ingresar."},
                    status=403, headers={"Cache-Control": "no-store"},
                )
            permitidas = {
                reverse("app_manifest"),
                reverse("android_assetlinks"),
                reverse("cambiar_password_obligatorio"),
                reverse("logout"),
                reverse("service_worker"),
                reverse("recuperar"),
                reverse("recuperar_sesion"),
            }
            if request.path not in permitidas and not request.path.startswith("/static/"):
                return redirect("cambiar_password_obligatorio")
        return self.get_response(request)
