from datetime import date, datetime, timedelta, timezone as datetime_timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia, TarifasVivienda
from facturacion.models import ComprobantePago, CuotaMensual
from facturacion.services.cuotas import calendario_comprobante
from .models import ComprobanteInscripcion, RegistroPublico, Responsable
from .registro_publico import VILLA_OLIMPICA, activar_inscripcion


class RegistroPublicoTests(TestCase):
    def setUp(self):
        self.villa = Colonia.objects.create(nombre=VILLA_OLIMPICA)

    def fotos_de_comprobante(self):
        imagen = Image.new("RGB", (32, 32), "white")
        for formato, nombre, extension in (("JPEG", "foto.jfif", ".jpg"), ("PNG", "captura.jfif", ".png")):
            contenido = BytesIO()
            imagen.save(contenido, format=formato)
            yield nombre, contenido.getvalue(), extension
        heic = Path(__file__).resolve().parents[1] / "facturacion/testdata/comprobante.heic"
        yield "foto.heic", heic.read_bytes(), ".heic"

    def verificar_selector_de_comprobante(self, pagina, nombre_formulario):
        archivo = pagina.context[nombre_formulario]["archivo"]
        self.assertContains(pagina, archivo.as_widget(), html=True)
        aceptados = archivo.field.widget.attrs["accept"].split(",")
        for tipo in ("image/*", "application/pdf", ".jpeg", ".jfif", ".heic", ".heif", ".webp", ".gif", ".bmp",
                     ".tiff", ".dng", ".avif", ".jxl", ".jp2"):
            self.assertIn(tipo, aceptados)
        self.assertContains(pagina, "128 MB")
        self.assertContains(pagina, "PDF de hasta 8 MB")

    def verificar_archivo_guardado(self, archivo, contenido, extension):
        self.assertEqual(Path(archivo.name).suffix, extension)
        with archivo.open("rb") as guardado:
            self.assertEqual(guardado.read(), contenido)

    def test_fotos_iphone_al_inscribirse_con_comprobante(self):
        ruta = reverse("registro_villa_con_comprobante")
        self.verificar_selector_de_comprobante(self.client.get(ruta), "comprobante")
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            for indice, (nombre, contenido, extension) in enumerate(self.fotos_de_comprobante()):
                with self.subTest(nombre=nombre):
                    casa = f"Casa foto {indice}"
                    enviado = self.client.post(ruta, {
                        "nombre_completo": "Residente de prueba", "codigo_casa": casa,
                        "correo": f"foto{indice}@example.com", "pago-periodos": timezone.localdate().strftime("%Y-%m"),
                        "pago-monto": "500", "pago-metodo_pago": "TRANSFERENCIA",
                        "pago-archivo": SimpleUploadedFile(nombre, contenido, "application/octet-stream"),
                    })
                    self.assertRedirects(enviado, ruta, fetch_redirect_response=False)
                    adjunto = ComprobanteInscripcion.objects.get(registro__descripcion_casa=casa)
                    comprobante = ComprobantePago.objects.get(casa__codigo=casa)
                    self.assertEqual(comprobante.archivo.name, adjunto.archivo.name)
                    self.verificar_archivo_guardado(comprobante.archivo, contenido, extension)

    def test_fotos_iphone_en_inscripcion_pendiente(self):
        ruta = reverse("comprobante_inscripcion")
        hoy = timezone.localdate()
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            for indice, (nombre, contenido, extension) in enumerate(self.fotos_de_comprobante()):
                with self.subTest(nombre=nombre):
                    usuario = User.objects.create_user(f"foto-pendiente-{indice}")
                    vecino = Responsable.objects.create(nombre_completo="Residente pendiente", usuario=usuario)
                    registro = RegistroPublico.objects.create(colonia=self.villa, responsable=vecino,
                                                             descripcion_casa=f"Casa pendiente {indice}")
                    self.client.force_login(usuario)
                    self.verificar_selector_de_comprobante(self.client.get(ruta), "form")
                    enviado = self.client.post(ruta, {
                        "anio": hoy.year, "mes": hoy.month, "monto": "500", "metodo_pago": "TRANSFERENCIA",
                        "archivo": SimpleUploadedFile(nombre, contenido, "application/octet-stream"),
                    })
                    self.assertRedirects(enviado, reverse("estado_inscripcion"), fetch_redirect_response=False)
                    adjunto = ComprobanteInscripcion.objects.get(registro=registro)
                    self.verificar_archivo_guardado(adjunto.archivo, contenido, extension)

    def test_enlaces_publicos_solo_para_villa_activa(self):
        self.villa.nombre = "Residencial Villa Olimpica"
        self.villa.save()
        normal = reverse("registro_villa_olimpica")
        con_archivo = reverse("registro_villa_con_comprobante")
        self.assertNotContains(self.client.get(normal), 'name="pago-archivo"')
        self.assertContains(self.client.get(con_archivo), 'name="pago-archivo"')
        self.assertEqual(self.client.get("/registro/molinon/").status_code, 404)
        self.villa.activa = False
        self.villa.save()
        for url in (normal, con_archivo):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_ambos_registros_publicos_requieren_un_correo_valido(self):
        for ruta in ("registro_villa_olimpica", "registro_villa_con_comprobante"):
            url = reverse(ruta)
            campo = self.client.get(url).context["form"]["correo"]
            self.assertTrue(campo.field.required)
            self.assertIn("required", campo.as_widget())
            for correo, error in ((None, "required"), ("   ", "required"), ("sin-arroba", "invalid")):
                with self.subTest(ruta=ruta, correo=correo):
                    datos = {"nombre_completo": "Residente de prueba", "codigo_casa": "Unidad 15"}
                    if correo is not None:
                        datos["correo"] = correo
                    if ruta == "registro_villa_con_comprobante":
                        datos.update({
                            "pago-periodos": timezone.localdate().strftime("%Y-%m"), "pago-monto": "500",
                            "pago-metodo_pago": "TRANSFERENCIA",
                            "pago-archivo": SimpleUploadedFile("vigilancia.pdf", b"%PDF-1.4 prueba", "application/pdf"),
                        })
                    respuesta = self.client.post(url, datos)
                    self.assertEqual(respuesta.status_code, 200)
                    errores = respuesta.context["form"].errors.as_data()
                    self.assertEqual(set(errores), {"correo"})
                    self.assertEqual(errores["correo"][0].code, error)
                    for modelo in (User, Responsable, Casa, RegistroPublico, CuotaMensual,
                                   ComprobanteInscripcion, ComprobantePago):
                        self.assertFalse(modelo.objects.exists(), modelo.__name__)
                    self.assertEqual(len(mail.outbox), 0)

    def test_registro_publico_oculta_el_tipo_y_requiere_tarifa_de_casa(self):
        rutas = [reverse("registro_villa_olimpica"), reverse("registro_villa_con_comprobante")]
        for ruta in rutas:
            respuesta = self.client.get(ruta)
            self.assertNotContains(respuesta, '<select name="tipo_vivienda"')
            self.assertNotContains(respuesta, 'APARTAMENTO')
            for campo in ("calle", "avenida", "bloque", "numero"):
                self.assertFalse(respuesta.context["form"].fields[campo].required)
                self.assertContains(respuesta, f'name="{campo}"')
        TarifasVivienda.objects.create(colonia=self.villa, desde=timezone.localdate().replace(day=1), apartamento=400)
        self.client.post(rutas[0], {"nombre_completo": "Prueba", "codigo_casa": "Casa no habilitada",
                                    "correo": "prueba@example.com"})
        self.assertFalse(Responsable.objects.exists())

    @patch("django.utils.timezone.now", return_value=datetime(2027, 1, 3, 18, tzinfo=datetime_timezone.utc))
    def test_enlace_de_villa_sigue_sugiriendo_noviembre_de_2026_en_enero(self, _):
        respuesta = self.client.get(reverse("registro_villa_con_comprobante"))
        form = respuesta.context["comprobante"]
        self.assertEqual(form["desde"].value(), "2026-11")
        self.assertEqual(form["hasta"].value(), "2026-11")
        self.assertEqual(form.calendario["primero"], 2026 * 12 + 10)
        for mes in ("2020-01", "2026-03", "2027-01"):
            self.assertTrue(form.fields["desde"].valid_value(mes))
        self.assertTrue(form.fields["desde"].valid_value("2028-12"))
        self.assertFalse(form.fields["desde"].valid_value("2029-01"))

    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 3, 18, tzinfo=datetime_timezone.utc))
    def test_primer_comprobante_anticipado_para_el_anio_siguiente(self, _):
        url = reverse("registro_villa_con_comprobante")
        TarifasVivienda.objects.create(colonia=self.villa, desde=date(2026, 11, 1), casa=500)
        TarifasVivienda.objects.create(colonia=self.villa, desde=date(2027, 1, 1), casa=650)
        form = self.client.get(url).context["comprobante"]
        for mes in range(1, 13):
            self.assertTrue(form.fields["desde"].valid_value(f"2027-{mes:02d}"))
        self.assertFalse(form.fields["desde"].valid_value("2028-01"))
        self.assertEqual(form["desde"].value(), "2026-11")
        self.assertFalse(Casa.objects.exists())
        datos = {"nombre_completo": "Residente con anticipo", "codigo_casa": "Casa anticipo",
                 "correo": "anticipo@example.com", "pago-metodo_pago": "TRANSFERENCIA", "pago-monto": "1300"}
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media, PRIVATE_MEDIA_ROOT=media):
            def enviar(periodos):
                archivo = SimpleUploadedFile("anticipo.pdf", b"%PDF-1.4 prueba", "application/pdf")
                return self.client.post(url, {**datos, "pago-archivo": archivo, **periodos})
            invalido = enviar({"pago-periodos": "2028-01,2028-02"})
            self.assertContains(invalido, "diciembre de 2027")
            self.assertFalse(Casa.objects.exists())
            self.assertRedirects(enviar({"pago-desde": "2027-01", "pago-hasta": "2027-02"}), url)
            comprobante = ComprobantePago.objects.get()
            self.assertEqual(comprobante.periodos_solicitados, [{"anio": 2027, "mes": 1}, {"anio": 2027, "mes": 2}])
            self.assertEqual(list(comprobante.cuotas.order_by("mes").values_list("saldo", flat=True)), [650, 650])
            tesorero = User.objects.create_user("tesorera_anticipo", rol=User.Rol.TESORERO)
            UsuarioColonia.objects.create(usuario=tesorero, colonia=self.villa)
            self.client.force_login(tesorero)
            self.assertEqual(self.client.get(reverse("tesoreria")).status_code, 200)
            self.assertEqual(self.client.post(reverse("comprobante_revisar", args=[comprobante.pk]),
                                              {"estado": "APROBADO"}).status_code, 302)
            comprobante.refresh_from_db()
            self.assertEqual(comprobante.pago.monto_total, 1300)
            self.assertEqual(list(comprobante.cuotas.order_by("mes").values_list("saldo", flat=True)), [0, 0])
            self.assertEqual(comprobante.casa.cuotas.get(anio=2026, mes=12).saldo, 500)

    def test_elegir_meses_sin_javascript_aplica_el_precio_de_casa_por_mes(self):
        inicio = timezone.localdate().replace(day=1)
        siguiente = (inicio + timedelta(days=32)).replace(day=1)
        TarifasVivienda.objects.create(colonia=self.villa, desde=inicio, casa=500, apartamento=400)
        TarifasVivienda.objects.create(colonia=self.villa, desde=siguiente, casa=550, apartamento=400)
        url = reverse("registro_villa_con_comprobante")
        pagina = self.client.get(url)
        self.assertContains(pagina, 'name="pago-desde"')
        self.assertContains(pagina, 'name="pago-hasta"')
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            self.assertRedirects(self.client.post(url, {
                "nombre_completo": "Registro de prueba", "codigo_casa": "Unidad 12", "correo": "unidad12@example.com",
                "pago-desde": inicio.strftime("%Y-%m"),
                "pago-hasta": siguiente.strftime("%Y-%m"), "pago-monto": "875",
                "pago-metodo_pago": "TRANSFERENCIA",
                "pago-archivo": SimpleUploadedFile("pago.pdf", b"%PDF-1.4 prueba", "application/pdf"),
            }), url)
            comprobante = ComprobantePago.objects.get()
            self.assertEqual(comprobante.monto, 875)
            self.assertEqual(list(comprobante.cuotas.order_by("anio","mes").values_list("saldo", flat=True)), [500, 550])

    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 3, 18, tzinfo=datetime_timezone.utc))
    def test_revisar_primer_pago_atrasado_deja_pendiente_el_mes_siguiente(self, _):
        TarifasVivienda.objects.create(colonia=self.villa, desde=date(2026, 12, 1), casa=500)
        url = reverse("registro_villa_con_comprobante")
        datos = {
            "nombre_completo": "Prueba de pago atrasado", "codigo_casa": "Unidad 11", "correo": "unidad11@example.com",
            "pago-monto": "1000", "pago-metodo_pago": "TRANSFERENCIA",
        }
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media, PRIVATE_MEDIA_ROOT=media):
            for meses in ("2026-09,2026-11", "2019-12,2020-01"):
                with self.subTest(meses=meses):
                    datos["pago-archivo"] = SimpleUploadedFile("pago.pdf", b"%PDF-1.4 prueba", "application/pdf")
                    self.assertEqual(self.client.post(url, {**datos, "pago-periodos": meses}).status_code, 200)
                    self.assertFalse(RegistroPublico.objects.exists())
            datos["pago-archivo"] = SimpleUploadedFile("pago.pdf", b"%PDF-1.4 prueba", "application/pdf")
            self.assertRedirects(self.client.post(url, {**datos, "pago-periodos": "2026-09,2026-10"}), url)
            comprobante = ComprobantePago.objects.get()
            self.assertEqual(comprobante.periodos_solicitados, [{"anio": 2026, "mes": 9}, {"anio": 2026, "mes": 10}])
            tesorero = User.objects.create_user("tesorero_prueba", rol=User.Rol.TESORERO)
            UsuarioColonia.objects.create(usuario=tesorero, colonia=self.villa)
            self.client.force_login(tesorero)
            revision = reverse("comprobante_revisar", args=[comprobante.pk])
            self.assertContains(self.client.get(revision), "9/2026, 10/2026")
            self.assertEqual(self.client.post(revision, {"estado": "APROBADO"}).status_code, 302)
            comprobante.refresh_from_db()
            self.assertEqual(comprobante.pago.monto_total, 1000)
            cuotas = comprobante.casa.cuotas.order_by("anio", "mes")
            self.assertEqual(list(cuotas.values_list("mes", "saldo")), [(9, 0), (10, 0), (11, 500), (12, 500)])
            self.assertEqual(calendario_comprobante(cuotas)["primero"], 2026 * 12 + 10)

    def test_alta_publica_con_y_sin_comprobante(self):
        normal = reverse("registro_villa_olimpica")
        datos = {"nombre_completo": "Residente de prueba", "correo": "UnidadA@example.com"}
        self.assertRedirects(self.client.post(normal, datos), normal)
        casa = Casa.objects.get(colonia=self.villa)
        self.assertTrue(casa.codigo)
        self.assertEqual((casa.calle, casa.avenida, casa.bloque, casa.numero), ("", "", "", ""))
        self.assertEqual(casa.clasificaciones.get().tipo, "CASA")
        self.assertFalse(casa.responsable_actual.usuario.debe_cambiar_password)
        self.assertFalse(ComprobantePago.objects.exists())
        self.assertEqual(casa.responsable_actual.usuario.username, "unidada@example.com")
        self.assertEqual(mail.outbox[0].to, ["unidada@example.com"])
        self.assertIn("Usuario: unidada@example.com", mail.outbox[0].body)
        self.assertIn("Contraseña:", mail.outbox[0].body)

        hoy = timezone.localdate()
        proximo = (hoy.replace(day=28) + timedelta(days=4)).replace(day=1)
        con_archivo = reverse("registro_villa_con_comprobante")
        datos.update(codigo_casa="Dirección B", correo="unidadb@example.com", tipo_vivienda="APARTAMENTO",
                     calle="El Pino", avenida="Central", bloque="B", numero="001-B", **{
            "pago-periodos": f"{hoy:%Y-%m},{proximo:%Y-%m}", "pago-monto": "850", "pago-metodo_pago": "TRANSFERENCIA"})
        self.assertEqual(self.client.post(con_archivo, datos).status_code, 200)
        self.assertEqual(Responsable.objects.count(), 1)
        datos["pago-archivo"] = SimpleUploadedFile("vigilancia.pdf", b"%PDF-1.4 prueba", "application/pdf")
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media, PRIVATE_MEDIA_ROOT=media):
            self.assertRedirects(self.client.post(con_archivo, datos), con_archivo)
            comprobante = ComprobantePago.objects.get()
            self.assertEqual(comprobante.estado, ComprobantePago.Estado.PENDIENTE)
            self.assertEqual(comprobante.casa.codigo, "Dirección B")
            casa = comprobante.casa
            self.assertEqual((casa.calle, casa.avenida, casa.bloque, casa.numero), ("El Pino", "Central", "B", "001-B"))
            self.assertEqual(comprobante.responsable.usuario.username, "unidadb@example.com")
            self.assertEqual(len(mail.outbox), 2)
            self.assertEqual(mail.outbox[1].to, ["unidadb@example.com"])
            self.assertIn("Usuario: unidadb@example.com", mail.outbox[1].body)
            self.assertIn("Contraseña:", mail.outbox[1].body)
            self.assertEqual(comprobante.casa.clasificaciones.get().tipo, "CASA")
            self.assertEqual(comprobante.monto, 850)
            self.assertEqual(comprobante.periodos_solicitados, [
                {"anio": hoy.year, "mes": hoy.month}, {"anio": proximo.year, "mes": proximo.month},
            ])
            self.assertEqual(list(comprobante.cuotas.values_list("saldo", flat=True)), [700, 700])
            self.assertTrue(comprobante.archivo.storage.exists(comprobante.archivo.name))

    def test_primer_ingreso_directo_al_portal_completo(self):
        ruta = reverse("registro_villa_olimpica")
        self.assertRedirects(self.client.post(ruta, {
            "nombre_completo": "Ana López", "correo": "ana@example.com", "codigo_casa": "Casa anterior",
        }), ruta)
        registro = RegistroPublico.objects.get()
        usuario = registro.responsable.usuario
        clave, = [linea.removeprefix("Contraseña: ") for linea in mail.outbox[0].body.splitlines()
                  if linea.startswith("Contraseña: ")]
        self.assertEqual(len(clave), 8)
        self.assertTrue(usuario.check_password(clave))
        self.assertIn("perfil", mail.outbox[0].body)
        inicio = self.client.post(reverse("login"), {"username": usuario.username, "password": clave}, follow=True)
        casa = Casa.objects.get(responsable_actual=registro.responsable)
        self.assertEqual(inicio.request["PATH_INFO"], reverse("portal_residente", args=[casa.pk]))
        for ruta in ("comprobante_enviar", "configurar_perfil", "mi_cuenta_casa", "visita_crear"):
            self.assertContains(inicio, f'href="{reverse(ruta, args=[casa.pk])}"')
        self.assertNotContains(inicio, "confirmando tu casa")
        url_perfil = reverse("configurar_perfil", args=[casa.pk])
        datos_perfil = {"nombre": "Ana", "apellido": "López", "correo": "ana@example.com", "telefono": "99887766"}
        perfil = self.client.post(url_perfil, datos_perfil, follow=True)
        self.assertContains(perfil, "Tu información fue actualizada")
        usuario.refresh_from_db()
        self.assertTrue(usuario.check_password(clave))
        nueva = "PruebaDeIngreso824!"
        cambio = self.client.post(url_perfil, {**datos_perfil, "password_actual": clave, "password_nueva": nueva,
                                               "confirmar_password": nueva}, follow=True)
        self.assertContains(cambio, "Tu información fue actualizada")
        usuario.refresh_from_db()
        self.assertTrue(usuario.check_password(nueva))
        self.assertFalse(usuario.check_password(clave))
        otro = Casa.objects.create(colonia=self.villa, codigo="Otra casa")
        self.assertEqual(self.client.get(reverse("portal_residente", args=[otro.pk])).status_code, 404)

    def test_activar_registro_anterior_una_vez_con_su_comprobante(self):
        usuario = User.objects.create_user("residente-anterior")
        vecino = Responsable.objects.create(nombre_completo="Vecino anterior", usuario=usuario)
        registro = RegistroPublico.objects.create(colonia=self.villa, responsable=vecino, descripcion_casa="B-12")
        adjunto = ComprobanteInscripcion.objects.create(registro=registro, archivo="comprobantes/anterior.png",
                                                       anio=2026, mes=11, monto=350, metodo_pago="TRANSFERENCIA")
        activar_inscripcion(registro.pk)
        activar_inscripcion(registro.pk)
        casa = Casa.objects.get(responsable_actual=vecino)
        self.assertEqual(casa.historial_responsables.count(), 1)
        self.assertEqual((casa.codigo, casa.numero, casa.avenida), ("B-12", "B-12", ""))
        comprobante = ComprobantePago.objects.get()
        self.assertEqual((comprobante.casa, comprobante.archivo.name), (casa, adjunto.archivo.name))
        self.assertEqual(comprobante.estado, ComprobantePago.Estado.PENDIENTE)

    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 3, 18, tzinfo=datetime_timezone.utc))
    def test_inscripcion_anterior_sugiere_2027_al_enviar_comprobante(self, _):
        usuario = User.objects.create_user("residente-pendiente")
        vecino = Responsable.objects.create(nombre_completo="Vecino pendiente", usuario=usuario)
        registro = RegistroPublico.objects.create(colonia=self.villa, responsable=vecino, descripcion_casa="B-30")
        self.client.force_login(usuario)
        ruta = reverse("comprobante_inscripcion")
        pagina = self.client.get(ruta)
        self.assertContains(pagina, 'list="anios-comprobante"')
        self.assertContains(pagina, '<option value="2027"></option>', html=True)
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media, PRIVATE_MEDIA_ROOT=media):
            enviado = self.client.post(ruta, {"anio": 2027, "mes": 12, "monto": 500, "metodo_pago": "TRANSFERENCIA",
                "archivo": SimpleUploadedFile("deposito.pdf", b"%PDF-1.4 prueba", "application/pdf")})
            self.assertRedirects(enviado, reverse("estado_inscripcion"))
        adjunto = ComprobanteInscripcion.objects.get(registro=registro)
        self.assertEqual((adjunto.anio, adjunto.mes), (2027, 12))
