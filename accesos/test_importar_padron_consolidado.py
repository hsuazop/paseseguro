import hashlib
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command, CommandError
from django.test import TestCase

from accesos.models import VehiculoColonia
from colonias.models import Colonia, VILLA_OLIMPICA


def sha(texto):
    return hashlib.sha256(texto.encode()).hexdigest()


def vehiculo(numero, placa='', **datos):
    return {
        'clave_importacion': sha(str(numero)), 'placa': placa, 'marca_modelo': 'Modelo',
        'sector': 1, 'origen': {'fuentes': [{
            'archivo': 'INFORMACION VEHICULAR SECTOR 1.xlsx', 'hoja': 'Hoja1',
            'sha256': sha('sector1'), 'fila': numero,
        }], 'revision': []}, **datos,
    }


class ImportarConsolidadoTests(TestCase):
    def setUp(self):
        self.villa = Colonia.objects.create(nombre=VILLA_OLIMPICA)
        self.otra = Colonia.objects.create(nombre='Otra colonia')
        self.archivo = Path(self.enterContext(TemporaryDirectory())) / 'vehiculos.json'

    def importar(self, filas, colonia=None, simulacion=False):
        self.archivo.write_text(json.dumps(filas), encoding='utf-8')
        salida = StringIO()
        call_command('importar_padron_consolidado', str(self.archivo), colonia_id=(colonia or self.villa).pk,
                     dry_run=simulacion, stdout=salida)
        return json.loads(salida.getvalue())

    def test_simular_importar_y_repetir_conserva_ediciones(self):
        fila = vehiculo(10, 'HAA1234', telefono='12345678')
        ajeno = VehiculoColonia.objects.create(colonia=self.otra, placa='HAA1234')
        self.assertEqual(self.importar([fila], simulacion=True)['creados'], 1)
        self.assertFalse(self.villa.padron_vehicular.exists())
        self.assertEqual(self.importar([fila])['creados'], 1)
        registro = self.villa.padron_vehicular.get()
        registro.telefono = ''
        registro.placa = 'HAB1234'
        registro.activo = False
        registro.save()
        self.assertEqual(self.importar([fila])['existentes'], 1)
        registro.refresh_from_db()
        ajeno.refresh_from_db()
        self.assertEqual((registro.telefono, registro.placa, registro.activo, registro.sector), ('', 'HAB1234', False, 1))
        self.assertFalse(ajeno.origen)
        with self.assertRaises(CommandError):
            self.importar([fila], colonia=self.otra)

    def test_concilia_manual_por_placa_y_legado_por_fila_sin_inventar_vinculos(self):
        preexistente = VehiculoColonia.objects.create(colonia=self.villa, placa='HAA-0001', color='rojo', activo=False)
        clave_legada = sha(f"{sha('sector1')}:Hoja1:12")
        anterior = VehiculoColonia.objects.create(colonia=self.villa, clave_importacion=clave_legada,
                                                 propietario='Origen', origen={'celdas': {'A': 'PRUEBA'}})
        filas = [vehiculo(10, 'HAA0001', color='azul'), vehiculo(12, propietario='Origen'),
                 vehiculo(13, propietario='Origen')]
        self.assertEqual(self.importar(filas, simulacion=True)['conciliados'], 2)
        self.assertEqual(self.villa.padron_vehicular.count(), 2)
        resultado = self.importar(filas)
        self.assertEqual((resultado['creados'], resultado['conciliados']), (1, 2))
        anterior.refresh_from_db()
        preexistente.refresh_from_db()
        self.assertTrue(preexistente.revisar)
        self.assertEqual((preexistente.color, preexistente.activo, preexistente.marca_modelo), ('rojo', False, 'Modelo'))
        self.assertEqual(anterior.origen['celdas'], {'A': 'PRUEBA'})
        self.assertEqual(anterior.clave_importacion, clave_legada)
        self.assertEqual(self.importar(filas)['existentes'], 3)

    def test_no_altera_duplicados_y_rechaza_todo_archivo_invalido(self):
        for propietario in ('Primero', 'Segundo'):
            VehiculoColonia.objects.create(colonia=self.villa, placa='HAA1234', propietario=propietario)
        resultado = self.importar([vehiculo(5, 'HAA1234')])
        self.assertEqual((resultado['creados'], resultado['omitidos'], resultado['conflictos']), (0, 1, 1))
        self.assertEqual(len(resultado['casos_revision'][0]['registros']), 2)
        self.assertTrue(all(not registro.origen for registro in self.villa.padron_vehicular.all()))
        with self.assertRaises(CommandError):
            self.importar([vehiculo(6, 'HAB1234'), vehiculo(7, sector=-1)])
        self.assertEqual(self.villa.padron_vehicular.count(), 2)
