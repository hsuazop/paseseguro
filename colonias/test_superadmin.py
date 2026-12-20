from io import BytesIO
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from accounts.models import User
from colonias.excel_residentes import leer_filas
from colonias.models import Casa, Colonia, ImportacionResidentes
from facturacion.services.cuotas import asegurar_cuota
from residentes.models import Responsable


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PanelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("qa-super", password="test-12345678")
        self.client.force_login(self.admin)

    def test_solo_staff_y_superusuario(self):
        cuenta = User.objects.create_user("staff", is_staff=True, password="test-12345678")
        self.client.force_login(cuenta)
        self.assertEqual(self.client.get(reverse("super_inicio")).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("super_inicio")), reverse("super_login"))
        self.assertEqual(self.client.post(reverse("super_login"), {"username":"staff","password":"test-12345678"}).status_code, 200)
        respuesta=self.client.post(reverse("super_login"), {"username":"qa-super","password":"test-12345678"})
        self.assertRedirects(respuesta, reverse("super_inicio"))

    def test_ver_residentes_abre_el_directorio_de_la_residencial(self):
        villa = Colonia.objects.create(nombre="Villa de prueba")
        otra = Colonia.objects.create(nombre="Otra residencial")
        for colonia, nombre in ((villa, "Vecino de Villa"), (otra, "Vecino de otra residencial")):
            persona = Responsable.objects.create(nombre_completo=nombre)
            Casa.objects.create(colonia=colonia, codigo="Casa 1", responsable_actual=persona)

        detalle = self.client.get(reverse("super_detalle", args=[villa.pk]))
        directorio = reverse("tesoreria_residentes") + f"?colonia={villa.pk}"
        enlace = f'href="{directorio}">Ver residentes</a>'
        self.assertContains(detalle, enlace, count=1)
        encabezado = detalle.content.decode().split('<h1 class="page-title">', 1)[1].split('</header>', 1)[0]
        self.assertIn(enlace, encabezado)
        self.assertNotContains(detalle, "Ver viviendas")
        lista = self.client.get(directorio)
        self.assertContains(lista, f'name="colonia" value="{villa.pk}"')
        self.client.get(reverse("tesoreria_residentes"), {"colonia": otra.pk})
        busqueda = self.client.get(reverse("tesoreria_residentes"), {"colonia": villa.pk, "q": "Vecino"})
        self.assertContains(busqueda, "Vecino de Villa")
        self.assertNotContains(busqueda, "Vecino de otra residencial")

    def test_plantilla_equipo_importacion_y_vigilancia(self):
        self.client.post(reverse("super_crear"), {"nombre":"Residencial QA","activa":"on","cuota_cuarto":"275.50","cuota_negocio":"900"})
        colonia = Colonia.objects.get(nombre="Residencial QA")
        self.assertContains(self.client.get(reverse("super_detalle",args=[colonia.pk])), "L 275.50")
        for rol in ("GUARDIA","TESORERO"):
            resp=self.client.post(reverse("super_operador",args=[colonia.pk]),{"username":rol.lower(),"rol":rol,"email":rol.lower()+"@example.com"})
            self.assertEqual(resp.status_code,302)
            u=User.objects.get(username=rol.lower())
            self.assertTrue(u.debe_cambiar_password)
            self.assertEqual(u.asignaciones_colonia.get().colonia_id,colonia.pk)
        self.assertEqual(len(mail.outbox),2)
        for aviso_operador in mail.outbox:
            self.assertIn("Cambia tu contraseña al primer ingreso.", aviso_operador.body)
        archivo=self.client.get(reverse("super_plantilla",args=[colonia.pk]))
        libro=load_workbook(BytesIO(archivo.content))
        ejemplo=list(libro["Ejemplo"].values)[1]
        libro["Residentes"].append(ejemplo)
        campos = {celda.value: celda.column for celda in libro["Residentes"][1]}
        for campo, valor in {"calle": "Del Parque", "avenida": "Segunda", "bloque": "D", "numero": "009"}.items():
            libro["Residentes"].cell(2, campos[campo], valor)
        def subir():
            buf=BytesIO();libro.save(buf);buf.seek(0);buf.name="residentes.xlsx"
            return self.client.post(reverse("super_importar",args=[colonia.pk]),{"archivo":buf})
        libro["Residentes"]["C2"]="Apartamento"
        self.assertContains(subir(),"opción válida")
        self.assertFalse(Casa.objects.exists())
        libro["Residentes"]["C2"]="Cuarto"
        self.assertEqual(subir().status_code,302)
        carga=ImportacionResidentes.objects.get()
        self.assertFalse(Casa.objects.exists())
        ruta=reverse("super_procesar",args=[colonia.pk,carga.pk])
        self.client.post(ruta)
        self.client.post(ruta)
        self.assertEqual(len(mail.outbox),3)
        self.assertEqual(Casa.objects.count(),1)
        casa=Casa.objects.get()
        self.assertEqual((casa.calle, casa.avenida, casa.bloque, casa.numero), ("Del Parque", "Segunda", "D", "009"))
        self.assertFalse(casa.responsable_actual.usuario.debe_cambiar_password)
        hoy=timezone.localdate()
        self.assertEqual(str(asegurar_cuota(casa=casa,anio=hoy.year,mes=hoy.month).saldo),"275.50")
        self.assertContains(self.client.post(reverse("super_editar",args=[colonia.pk]),{"nombre":colonia.nombre,"activa":"on","cuota_negocio":"100"}),"Conserve su tarifa")

    def test_carga_acepta_la_plantilla_anterior_sin_columnas_de_direccion(self):
        colonia = Colonia.objects.create(nombre="Residencial de prueba")
        libro = Workbook()
        libro.active.title = "Residentes"
        libro.active.append(("nombre_completo", "codigo_casa", "tipo_vivienda", "correo", "identidad",
                             "telefono", "etapa_sector", "banco", "numero_cuenta"))
        libro.active.append(("Ana López", "Casa del parque", "Casa"))
        archivo = BytesIO()
        libro.save(archivo)
        archivo.seek(0)
        fila, = leer_filas(archivo, colonia)
        self.assertEqual(fila["datos"]["codigo_casa"], "Casa del parque")
        self.assertEqual(fila["datos"]["avenida"], "")
