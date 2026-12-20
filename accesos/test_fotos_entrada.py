from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from visitas.models import Visita
from .models import FotoEntrada, RegistroVehicular


class FotosEntradaTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        field = FotoEntrada._meta.get_field("archivo")
        original = field.storage
        field.storage = FileSystemStorage(location=self.folder.name)
        self.addCleanup(setattr, field, "storage", original)
        self.colonia = Colonia.objects.create(nombre="Fotos")
        self.otra = Colonia.objects.create(nombre="Ajena")
        self.guardia = User.objects.create_user("guardia", rol="GUARDIA")
        UsuarioColonia.objects.create(usuario=self.guardia, colonia=self.colonia)
        self.client.force_login(self.guardia)
        self.url = reverse("registrar_entrada")
        self.datos = {"placa": "HAA1234", "tipo_acceso": "VISITANTE", "personas": 1}

    def foto(self, name="foto.jpg", formato="JPEG"):
        stream = BytesIO()
        Image.new("RGB", (20, 20), "blue").save(stream, format=formato)
        return SimpleUploadedFile(name, stream.getvalue(), content_type="image/jpeg" if formato == "JPEG" else "image/png")

    def test_entrada_guarda_varias_fotos_y_enlaces_en_historial(self):
        response = self.client.post(self.url, {**self.datos, "fotos": [self.foto(), self.foto("segunda.png", "PNG")]})
        self.assertRedirects(response, reverse("dashboard_guardia"))
        registro = RegistroVehicular.objects.get()
        self.assertEqual(registro.fotos.count(), 2)
        self.assertEqual(registro.guardia_entrada, self.guardia)
        self.assertEqual(registro.colonia, self.colonia)
        gallery = reverse("fotos_entrada", args=[registro.pk])
        self.assertContains(self.client.get(reverse("historial_accesos")), gallery)
        self.assertContains(self.client.get(reverse("dashboard_guardia")), "Ver fotos (2)")
        self.assertContains(self.client.get(gallery), "Ampliar foto 2")
        for foto in registro.fotos.all():
            self.assertTrue(Path(foto.archivo.path).is_file())
            response = self.client.get(reverse("foto_entrada_archivo", args=[foto.pk]))
            self.assertEqual(response.status_code, 200)
            self.assertIn(response["Content-Type"], ("image/jpeg", "image/png"))
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertTrue(b''.join(response.streaming_content))

    def test_foto_obligatoria(self):
        response = self.client.post(self.url, self.datos)
        self.assertIn("fotos", response.context["form"].errors)
        self.assertFalse(RegistroVehicular.objects.exists())
        self.assertFalse(FotoEntrada.objects.exists())

    def test_solo_foto_guarda_fecha_hora_y_guardia(self):
        antes = timezone.now()
        response = self.client.post(self.url, {"fotos": self.foto()})
        self.assertRedirects(response, reverse("dashboard_guardia"))
        registro = RegistroVehicular.objects.get()
        self.assertEqual(registro.placa, "")
        self.assertEqual(registro.tipo_acceso, "")
        self.assertIsNone(registro.personas)
        self.assertIsNone(registro.casa_destino)
        self.assertEqual(registro.guardia_entrada, self.guardia)
        self.assertEqual(registro.colonia, self.colonia)
        self.assertEqual(registro.fotos.count(), 1)
        self.assertLessEqual(antes, registro.fecha_entrada)
        self.assertLessEqual(registro.fecha_entrada, timezone.now())

    def test_casas_solo_de_colonia_del_guardia_y_validacion_destino(self):
        propia = Casa.objects.create(colonia=self.colonia, codigo="P1", numero="1")
        ajena = Casa.objects.create(colonia=self.otra, codigo="A1", numero="1")
        Casa.objects.create(colonia=self.colonia, codigo="IN", numero="2", activa=False)
        session = self.client.session
        session["colonia_actual"] = self.otra.pk
        session.save()
        response = self.client.get(self.url, {"colonia": self.otra.pk})
        self.assertEqual(list(response.context["form"].fields["casa_destino"].queryset), [propia])
        response = self.client.post(self.url, {
            "colonia": self.otra.pk, "casa_destino": ajena.pk, "fotos": self.foto(),
        })
        self.assertIn("casa_destino", response.context["form"].errors)
        self.assertFalse(RegistroVehicular.objects.exists())
        response = self.client.post(self.url, {
            "colonia": self.otra.pk, "casa_destino": propia.pk, "fotos": self.foto(),
        })
        self.assertRedirects(response, reverse("dashboard_guardia"))
        registro = RegistroVehicular.objects.get()
        self.assertEqual(registro.casa_destino, propia)
        self.assertEqual(registro.colonia, self.colonia)

    def test_guardia_sin_colonia_no_registra(self):
        UsuarioColonia.objects.filter(usuario=self.guardia).update(activa=False)
        response = self.client.post(self.url, {"colonia": self.colonia.pk, "fotos": self.foto()})
        self.assertRedirects(response, reverse("dashboard_guardia"))
        self.assertFalse(RegistroVehicular.objects.exists())

    def test_valida_todas_las_fotos_no_solo_la_ultima(self):
        mala = SimpleUploadedFile("falsa.jpg", b"no es una imagen", content_type="image/jpeg")
        response = self.client.post(self.url, {**self.datos, "fotos": [mala, self.foto()]})
        self.assertIn("fotos", response.context["form"].errors)
        self.assertFalse(RegistroVehicular.objects.exists())
        self.assertFalse(FotoEntrada.objects.exists())

    def test_limite_cantidad_y_tamano(self):
        response = self.client.post(self.url, {**self.datos, "fotos": [self.foto() for _ in range(9)]})
        self.assertIn("fotos", response.context["form"].errors)
        grande = SimpleUploadedFile("grande.jpg", b"x" * (8 * 1024 * 1024 + 1), content_type="image/jpeg")
        response = self.client.post(self.url, {**self.datos, "fotos": [grande]})
        self.assertIn("fotos", response.context["form"].errors)
        self.assertFalse(RegistroVehicular.objects.exists())

    def test_error_de_otros_campos_no_guarda_archivos(self):
        response = self.client.post(self.url, {**self.datos, "personas": 0, "fotos": [self.foto()]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(FotoEntrada.objects.exists())
        self.assertFalse(any(Path(self.folder.name).rglob('*')))

    def test_fallo_al_guardar_revierte_entrada_y_limpia_fotos(self):
        original = FotoEntrada.save
        llamadas = 0
        def guardar(instance, *args, **kwargs):
            nonlocal llamadas
            llamadas += 1
            if llamadas == 2:
                raise OSError("Error simulado")
            return original(instance, *args, **kwargs)
        with patch.object(FotoEntrada, "save", guardar), self.assertLogs("accesos.views", level="ERROR"):
            response = self.client.post(self.url, {**self.datos, "fotos": [self.foto(), self.foto()]})
        self.assertContains(response, "No se pudo guardar la entrada")
        self.assertFalse(RegistroVehicular.objects.exists())
        self.assertFalse(FotoEntrada.objects.exists())
        self.assertFalse(any(p.is_file() for p in Path(self.folder.name).rglob('*')))

    def test_permisos_para_galeria_y_archivo(self):
        self.client.post(self.url, {**self.datos, "fotos": [self.foto()]})
        foto = FotoEntrada.objects.get()
        urls = [reverse("fotos_entrada", args=[foto.registro_id]), reverse("foto_entrada_archivo", args=[foto.pk])]
        for rol in ("GUARDIA", "ADMINISTRADOR", "RESIDENTE", "TESORERO"):
            user = User.objects.create_user("otro-" + rol, rol=rol)
            UsuarioColonia.objects.create(usuario=user, colonia=self.colonia if rol == "RESIDENTE" else self.otra)
            self.client.force_login(user)
            for url in urls:
                self.assertEqual(self.client.get(url).status_code, 403 if rol == "RESIDENTE" else 404)
        self.client.logout()
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302)

    def test_tesorero_consulta_visitas_de_su_residencial(self):
        self.client.post(self.url, {"fotos": self.foto()})
        foto = FotoEntrada.objects.get()
        tesorero = User.objects.create_user("tesorero", rol="TESORERO")
        UsuarioColonia.objects.create(usuario=tesorero, colonia=self.colonia)
        for colonia, nombre in [(self.colonia, "Visitante local"), (self.otra, "Visitante externo")]:
            casa = Casa.objects.create(colonia=colonia, codigo="Casa de prueba")
            visita = Visita.objects.create(casa=casa, creado_por=self.guardia, nombre_visitante=nombre,
                                           fecha_inicio=timezone.now())
            visita.accesos.create(registrado_por=self.guardia)
            RegistroVehicular.objects.create(colonia=colonia, conductor=nombre, guardia_entrada=self.guardia)
        propia = Casa.objects.get(colonia=self.colonia, codigo="Casa de prueba")
        Visita.objects.create(casa=propia, creado_por=self.guardia, nombre_visitante="Solo invitado", fecha_inicio=timezone.now())
        self.client.force_login(tesorero)
        url = reverse("historial_accesos")
        for tipo in ("porteria", "programadas"):
            pagina = self.client.get(url, {"tipo": tipo, "colonia": self.otra.pk})
            self.assertContains(pagina, "Visitante local")
            self.assertNotContains(pagina, "Visitante externo")
            self.assertNotContains(pagina, "Solo invitado")
            self.assertNotContains(pagina, f'href="{reverse("registrar_entrada")}"')
        galeria = reverse("fotos_entrada", args=[foto.registro_id])
        archivo = reverse("foto_entrada_archivo", args=[foto.pk])
        self.assertContains(self.client.get(url), galeria)
        self.assertContains(self.client.get(galeria), archivo)
        self.assertEqual(self.client.get(archivo).status_code, 200)
        for ruta in [self.url, reverse("registrar_salida", args=[foto.registro_id]),
                     reverse("visita_registrar_acceso", args=[visita.pk])]:
            self.assertEqual(self.client.post(ruta).status_code, 403)
        RegistroVehicular.objects.filter(pk=foto.registro_id).update(tipo_acceso="RESIDENTE")
        self.assertNotContains(self.client.get(url), galeria)
        self.assertEqual(self.client.get(archivo).status_code, 404)
        self.assertEqual(self.client.get(galeria).status_code, 404)

    def test_csrf_se_mantiene_y_boton_de_camara(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.guardia)
        self.assertEqual(c.post(self.url, {**self.datos, "fotos": [self.foto()]}).status_code, 403)
        response = self.client.get(self.url)
        self.assertContains(response, 'enctype="multipart/form-data"')
        self.assertContains(response, 'capture="environment"')
        self.assertContains(response, 'Tomar foto')
