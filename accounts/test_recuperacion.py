from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import User


class RecuperacionTests(TestCase):
    def test_cierre_de_todas_las_sesiones_solo_de_la_cuenta_afectada(self):
        cuenta = User.objects.create_user("afectada", debe_cambiar_password=True)
        otra = User.objects.create_user("otra")
        apk, navegador, vecino = Client(enforce_csrf_checks=True), Client(), Client()
        apk.force_login(cuenta)
        navegador.force_login(cuenta)
        vecino.force_login(otra)
        self.assertEqual(apk.head(reverse("recuperar")).status_code, 204)
        self.assertContains(apk.get(reverse("service_worker")), "data-interrumpida")
        url = reverse("recuperar_sesion")
        datos = apk.get(url).json()
        self.assertEqual(apk.post(url, {"sesion": datos["sesion"]}).status_code, 403)
        self.assertEqual(apk.post(url, {"sesion": "anterior"}, HTTP_X_CSRFTOKEN=datos["csrf"]).status_code, 409)
        self.assertIn("_auth_user_id", apk.session)
        self.assertEqual(apk.post(url, {"sesion": datos["sesion"]}, HTTP_X_CSRFTOKEN=datos["csrf"]).json()["login"], "/login/")
        self.assertNotIn("_auth_user_id", apk.session)
        self.assertNotIn("_auth_user_id", navegador.session)
        self.assertEqual(vecino.session["_auth_user_id"], str(otra.pk))
