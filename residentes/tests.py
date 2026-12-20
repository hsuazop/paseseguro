from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook

from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from facturacion.models import CuentaPagoColonia
from colonias.services import ENCABEZADOS, analizar_importacion, guardar_importacion
from .forms import ResponsableForm
from .models import Responsable
from .services import crear_usuario_residente


class DireccionAltaSuperadminTests(TestCase):
    def setUp(self):
        self.colonia = Colonia.objects.create(nombre="Residencial Norte")
        self.alta = reverse("super_residente", args=[self.colonia.pk])
        self.client.force_login(User.objects.create_superuser("administrador", password=None))

    def registrar(self, direccion, **detalles):
        respuesta = self.client.post(self.alta, {
            "nombre_completo": "Ana López", "codigo_casa": direccion,
            "tipo_vivienda": "CASA", "activo": "on", **detalles,
        })
        self.assertContains(respuesta, "fue registrado correctamente")
        return Casa.objects.get(colonia=self.colonia, codigo=direccion)

    def test_ubicacion_opcional_al_registrar_residente(self):
        pagina = self.client.get(self.alta)
        formulario = pagina.context["form"]
        for nombre in ("bloque", "calle", "avenida", "numero"):
            self.assertFalse(formulario.fields[nombre].required)
            self.assertContains(pagina, f'name="{nombre}"')

        casa = self.registrar("Frente al parque", bloque="B-03", calle="Las Flores", avenida="Central", numero="007-A")
        self.assertEqual((casa.bloque, casa.calle, casa.avenida, casa.numero), ("B-03", "Las Flores", "Central", "007-A"))
        sin_detalles = self.registrar("Frente a la escuela")
        self.assertEqual((sin_detalles.bloque, sin_detalles.calle, sin_detalles.avenida, sin_detalles.numero),
                         ("", "", "", ""))
        self.assertIsNotNone(sin_detalles.responsable_actual_id)

    def test_alta_solo_actualiza_datos_informados_en_viviendas_disponibles(self):
        for direccion, detalles, calle_esperada in (
            ("Al norte del parque", {}, "La Paz"),
            ("Al sur del parque", {"calle": "El Roble", "bloque": "", "numero": ""}, "El Roble"),
        ):
            with self.subTest(direccion=direccion):
                disponible = Casa.objects.create(colonia=self.colonia, codigo=direccion, bloque="C-02",
                                                 calle="La Paz", avenida="Central", numero="001-B")
                casa = self.registrar(direccion, **detalles)
                self.assertEqual(casa.pk, disponible.pk)
                self.assertEqual((casa.bloque, casa.calle, casa.numero), ("C-02", calle_esperada, "001-B"))
                self.assertEqual(casa.avenida, "Central")


class CorreoVecinoTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("admin", rol=User.Rol.ADMINISTRADOR)
        self.colonia = Colonia.objects.create(nombre="Las Palmas")
        UsuarioColonia.objects.create(usuario=self.admin, colonia=self.colonia)

    def test_alta_exige_correo_valido(self):
        for correo in ("sin-arroba",):
            form = ResponsableForm({"nombre_completo": "Ana Lopez", "identidad": "123", "correo": correo})
            self.assertFalse(form.is_valid())
            self.assertIn("correo", form.errors)

    def test_inicio_muestra_solo_cuentas_oficiales_y_prioriza_preferencia(self):
        villa = Colonia.objects.create(nombre="Residencial Villa Olímpica")
        vecino = Responsable.objects.create(nombre_completo="Ana", banco="FICOHSA", numero_cuenta="999")
        usuario, _ = crear_usuario_residente(vecino)
        usuario.debe_cambiar_password = False
        usuario.save()
        casa = Casa.objects.create(colonia=villa, codigo="A", numero="1", responsable_actual=vecino)
        for colonia, banco, numero in ((villa, "BAC", "0011"), (villa, "Ficohsa", "0022"), (self.colonia, "BAC", "0033")):
            CuentaPagoColonia.objects.create(colonia=colonia, banco=banco, numero_cuenta=numero, titular="Tesorería")
        self.client.force_login(usuario)
        response = self.client.get(reverse("portal_residente", args=[casa.pk]))
        self.assertEqual([c.numero_cuenta for c in response.context["cuentas_vigilancia"]], ["0022", "0011"])
        self.assertContains(response, 'data-copiar="0022"')
        self.assertNotContains(response, 'data-copiar="999"')

    def test_alta_guarda_correo_con_y_sin_usuario(self):
        self.client.force_login(self.admin)
        for crear_usuario in (False, True):
            datos = {"nombre_completo": "Ana Lopez", "identidad": f"123{crear_usuario}",
                     "correo": "ana@example.com", "activo": "on", "banco": "BAC", "numero_cuenta": "001234"}
            datos.update(colonia=self.colonia.pk, codigo_casa=f"Unidad-{crear_usuario}", tipo_vivienda="CASA",
                         avenida="La Paz")
            if crear_usuario:
                datos["crear_usuario"] = "on"
            response = self.client.post(reverse("responsable_crear"), datos)
            self.assertEqual(response.status_code, 200)
            vecino = Responsable.objects.get(identidad=datos["identidad"])
            casa = vecino.casas_actuales.get()
            self.assertEqual((casa.colonia_id, casa.avenida, casa.numero), (self.colonia.pk, "La Paz", ""))
            self.assertEqual(vecino.correo, "ana@example.com")
            self.assertEqual((vecino.banco, vecino.numero_cuenta), ("BAC", "001234"))
            if crear_usuario:
                self.assertEqual(vecino.usuario.email, vecino.correo)
            else:
                self.assertIsNone(vecino.usuario_id)

    def test_alta_requiere_vivienda_y_residencial_permitida(self):
        self.client.force_login(self.admin)
        otra = Colonia.objects.create(nombre="Otra residencial")
        alta = reverse("responsable_crear")
        datos = {"nombre_completo": "Residente", "activo": "on"}
        self.assertContains(self.client.get(alta), "Residencial")
        self.assertNotContains(self.client.get(alta), otra.nombre)
        falta = self.client.post(alta, datos)
        self.assertEqual(set(falta.context["form"].errors), {"colonia", "tipo_vivienda"})
        datos.update(colonia=otra.pk, tipo_vivienda="CASA", codigo_casa="A-12")
        self.assertIn("colonia", self.client.post(alta, datos).context["form"].errors)
        self.assertFalse(Responsable.objects.exists())
        datos["colonia"] = self.colonia.pk
        casa = Casa.objects.create(colonia=self.colonia, codigo="A-12", numero="12")
        self.assertContains(self.client.post(alta, datos), "fue registrado correctamente")
        casa.refresh_from_db()
        anterior = casa.responsable_actual_id
        self.assertIsNotNone(anterior)
        self.assertContains(self.client.post(alta, dict(datos, nombre_completo="Otro")), "ya tiene responsable")
        casa.refresh_from_db()
        self.assertEqual(casa.responsable_actual_id, anterior)
        self.assertEqual(Responsable.objects.count(), 1)

    def test_perfil_actualiza_correo_en_cuenta_y_vecino_y_no_permite_borrarlo(self):
        vecino = Responsable.objects.create(nombre_completo="Ana Lopez", identidad="123", correo="ana@example.com")
        usuario, _ = crear_usuario_residente(vecino)
        usuario.debe_cambiar_password = False
        usuario.save()
        casa = Casa.objects.create(colonia=self.colonia, codigo="1", numero="1", responsable_actual=vecino)
        self.client.force_login(usuario)
        url = reverse("configurar_perfil", args=(casa.pk,))
        response = self.client.post(url, {"nombre": "Ana", "apellido": "Lopez", "correo": "nuevo@example.com",
                                          "banco": "FICOHSA", "numero_cuenta": "00001234"})
        self.assertEqual(response.status_code, 302)
        vecino.refresh_from_db()
        usuario.refresh_from_db()
        self.assertEqual(vecino.correo, "nuevo@example.com")
        self.assertEqual((vecino.banco, vecino.numero_cuenta), ("FICOHSA", "00001234"))
        self.assertEqual(usuario.email, vecino.correo)
        response = self.client.post(url, {"nombre": "Ana", "correo": ""})
        self.assertIn("correo", response.context["form"].errors)
        vecino.refresh_from_db()
        self.assertEqual(vecino.correo, "nuevo@example.com")

    def archivo_importacion(self, correo):
        libro = Workbook()
        libro.active.append(ENCABEZADOS)
        libro.active.append(["Las Palmas", "1", "1", "", "Ana Lopez", "123", "99999999", "", correo])
        archivo = BytesIO()
        libro.save(archivo)
        archivo.seek(0)
        return archivo

    def test_importacion_rechaza_correo_invalido(self):
        for correo in ("incorrecto",):
            _, errores = analizar_importacion(self.archivo_importacion(correo), [self.colonia])
            self.assertTrue(any("correo" in error for error in errores))

    def test_importacion_guarda_correo_en_vecino_y_usuario(self):
        datos, errores = analizar_importacion(self.archivo_importacion("ana@example.com"), [self.colonia])
        self.assertFalse(errores)
        guardar_importacion(datos, self.admin)
        vecino = Responsable.objects.get(identidad="123")
        self.assertEqual(vecino.correo, "ana@example.com")
        self.assertEqual(vecino.usuario.email, vecino.correo)

    def test_importacion_general_con_y_sin_detalles_de_vivienda(self):
        libro = Workbook()
        columnas = ENCABEZADOS + ("tipo_vivienda", "calle", "avenida")
        libro.active.append(columnas)
        for detalles in ({"numero": "007-A", "bloque": "B-2", "calle": "El Roble", "avenida": "La Paz"}, {}):
            fila = {"colonia": self.colonia.nombre, "nombre_responsable": "Ana López", **detalles}
            libro.active.append([fila.get(campo, "") for campo in columnas])
        archivo = BytesIO()
        libro.save(archivo)
        archivo.seek(0)
        datos, errores = analizar_importacion(archivo, [self.colonia])
        self.assertEqual(errores, [])
        guardar_importacion(datos, self.admin)
        casas = Casa.objects.filter(colonia=self.colonia)
        self.assertCountEqual(casas.values_list("numero", "bloque", "calle", "avenida"),
                              [("007-A", "B-2", "El Roble", "La Paz"), ("", "", "", "")])
        self.assertEqual(len(set(casas.values_list("codigo", flat=True))), 2)
