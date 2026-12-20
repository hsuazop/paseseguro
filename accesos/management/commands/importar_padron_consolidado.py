import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accesos.models import VehiculoColonia
from colonias.models import Colonia, VILLA_OLIMPICA


TEXTO = ('placa', 'propietario', 'telefono', 'marca_modelo', 'color', 'direccion', 'observaciones')
SHA256 = re.compile(r'[0-9a-f]{64}')
ARCHIVO_ANTERIOR = 'informacion vehicular sector 1.xlsx'


def sin_acentos(texto):
    return ''.join(c for c in unicodedata.normalize('NFD', texto.casefold()) if not unicodedata.combining(c))


def placa_completa(texto):
    placa = re.sub(r'[\s-]+', '', texto.upper())
    return placa if re.fullmatch(r'[A-Z]{2,3}[0-9]{4}', placa) else None


def clave_de_fuente(fuente):
    return (fuente['sha256'], fuente['hoja'], fuente['fila'], fuente.get('posicion'))


def claves_anteriores(origen):
    claves = set(origen.get('claves_anteriores', []))
    for fuente in origen['fuentes']:
        if sin_acentos(fuente['archivo']) == ARCHIVO_ANTERIOR:
            ref = f"{fuente['sha256']}:{fuente['hoja']}:{fuente['fila']}"
            claves.add(hashlib.sha256(ref.encode()).hexdigest())
    return claves


def leer_filas(archivo):
    try:
        filas = json.loads(Path(archivo).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise CommandError('No se pudo leer el archivo JSON del consolidado.') from error
    if not isinstance(filas, list) or not filas:
        raise CommandError('El consolidado debe contener una lista de vehículos.')
    permitidos = set(TEXTO) | {'revisar', 'sector', 'clave_importacion', 'origen'}
    for numero, fila in enumerate(filas, 1):
        def invalida(motivo):
            raise CommandError(f'Registro {numero}: {motivo}.')
        if not isinstance(fila, dict) or set(fila) - permitidos:
            invalida('campos no reconocidos')
        if not isinstance(fila.get('clave_importacion'), str) or not SHA256.fullmatch(fila['clave_importacion']):
            invalida('clave de importación inválida')
        for campo in TEXTO:
            if not isinstance(fila.setdefault(campo, ''), str):
                invalida(f'{campo} debe ser texto')
        sector = fila.setdefault('sector', None)
        if sector is not None and (type(sector) is not int or sector < 1):
            invalida('sector inválido')
        if type(fila.setdefault('revisar', False)) is not bool:
            invalida('marca de revisión inválida')
        origen = fila.get('origen')
        if not isinstance(origen, dict) or not isinstance(origen.get('fuentes'), list) or not origen['fuentes']:
            invalida('falta la procedencia')
        for fuente in origen['fuentes']:
            if not isinstance(fuente, dict) or not all(isinstance(fuente.get(k), str) and fuente[k] for k in ('archivo', 'hoja', 'sha256')):
                invalida('referencia de origen incompleta')
            if not SHA256.fullmatch(fuente['sha256']) or type(fuente.get('fila')) is not int or fuente['fila'] < 1:
                invalida('referencia de origen inválida')
            if fuente.get('posicion') is not None and not isinstance(fuente['posicion'], (int, str)):
                invalida('posición inválida')
        for etiqueta in ('revision', 'claves_anteriores'):
            valores = origen.get(etiqueta, [])
            if not isinstance(valores, list) or not all(isinstance(v, str) for v in valores):
                invalida(f'{etiqueta} inválida')
        if not all(SHA256.fullmatch(v) for v in origen.get('claves_anteriores', [])):
            invalida('clave anterior inválida')
        try:
            VehiculoColonia(**fila).full_clean(exclude=('colonia',), validate_unique=False, validate_constraints=False)
        except ValidationError as error:
            invalida('valor inválido en ' + ', '.join(error.message_dict))
    return filas


def conciliar(registro, fila, simulacion):
    """Una clave o placa inequívoca permite completar faltantes y conservar el origen anterior."""
    clave = fila['clave_importacion']
    origen = dict(registro.origen or {})
    vinculadas = origen.get('claves_consolidadas', [])
    fuentes = {clave_de_fuente(f) for f in origen.get('fuentes', [])}
    nuevas = [f for f in fila['origen']['fuentes'] if clave_de_fuente(f) not in fuentes]
    if (registro.clave_importacion == clave or clave in vinculadas) and not nuevas:
        return False
    cambios = []
    for campo in (*TEXTO, 'sector'):
        if not getattr(registro, campo) and fila[campo]:
            setattr(registro, campo, fila[campo])
            cambios.append(campo)
    revision = list(origen.get('revision', []))
    revision.extend(v for v in fila['origen'].get('revision', []) if v not in revision)
    for campo in ('propietario', 'telefono', 'marca_modelo', 'color', 'direccion', 'sector'):
        existente, entrante = getattr(registro, campo), fila[campo]
        if existente and entrante and str(existente).strip().casefold() != str(entrante).strip().casefold():
            motivo = f'Diferencia con el dato existente en {campo}.'
            if motivo not in revision:
                revision.append(motivo)
    if (fila['revisar'] or revision) and not registro.revisar:
        registro.revisar = True
        cambios.append('revisar')
    origen.update(fuentes=[*origen.get('fuentes', []), *nuevas], revision=revision)
    if not registro.clave_importacion:
        registro.clave_importacion = clave
        cambios.append('clave_importacion')
    elif registro.clave_importacion != clave and clave not in vinculadas:
        origen['claves_consolidadas'] = [*vinculadas, clave]
    registro.origen = origen
    if not simulacion:
        registro.save(update_fields=[*cambios, 'origen', 'updated_at'])
    return True


class Command(BaseCommand):
    help = 'Incorpora el consolidado vehicular de Villa Olímpica sin asignar casas ni residentes.'

    def add_arguments(self, parser):
        parser.add_argument('archivo')
        parser.add_argument('--colonia-id', type=int, required=True)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        filas = leer_filas(options['archivo'])
        with transaction.atomic():
            colonia = Colonia.objects.select_for_update().filter(pk=options['colonia_id'], activa=True).first()
            if colonia is None or sin_acentos(colonia.nombre.strip()) != sin_acentos(VILLA_OLIMPICA):
                raise CommandError('El identificador no corresponde a Villa Olímpica activa.')
            reporte = self.importar(colonia, filas, options['dry_run'])
        self.stdout.write(json.dumps(reporte, ensure_ascii=False))

    def importar(self, colonia, filas, simulacion):
        registros = VehiculoColonia.objects.select_for_update().filter(colonia=colonia).in_bulk()
        por_clave, por_placa = defaultdict(set), defaultdict(set)
        for pk, registro in registros.items():
            origen = registro.origen or {}
            for clave in [registro.clave_importacion, *origen.get('claves_consolidadas', [])]:
                if clave:
                    por_clave[clave].add(pk)
            placa = placa_completa(registro.placa)
            if placa:
                por_placa[placa].add(pk)
        claves = Counter(f['clave_importacion'] for f in filas)
        placas = Counter(placa_completa(f['placa']) for f in filas)
        coincidencias = []
        referencias = Counter()
        for fila in filas:
            ids = set(por_placa.get(placa_completa(fila['placa']), ()))
            for clave in {fila['clave_importacion'], *claves_anteriores(fila['origen'])}:
                ids.update(por_clave.get(clave, ()))
            coincidencias.append(ids)
            referencias.update(ids)
        reporte = dict(colonia_id=colonia.pk, simulacion=simulacion, entrada=len(filas), creados=0, existentes=0,
                       conciliados=0, conflictos=0, omitidos=0, casos_revision=[])
        for fila, ids in zip(filas, coincidencias):
            clave, placa = fila['clave_importacion'], placa_completa(fila['placa'])
            motivo = ''
            if claves[clave] > 1 or (placa and placas[placa] > 1):
                motivo = 'Identificación repetida en el consolidado.'
            elif len(ids) > 1 or any(referencias[pk] > 1 for pk in ids):
                motivo = 'Coincidencia ambigua con el padrón existente.'
            if motivo:
                reporte['conflictos'] += 1
                reporte['omitidos'] += 1
                reporte['casos_revision'].append({'clave': clave, 'motivo': motivo, 'registros': sorted(ids)})
            elif ids:
                registro = registros[next(iter(ids))]
                actualizado = conciliar(registro, fila, simulacion)
                reporte['conciliados' if actualizado else 'existentes'] += 1
            else:
                if not simulacion:
                    VehiculoColonia.objects.create(colonia=colonia, **fila)
                reporte['creados'] += 1
        return reporte
