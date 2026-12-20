import logging
import time
from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from django.db import close_old_connections
from comunidad.push import procesar_lote
from comunidad.recordatorios import fecha_envio, programar_recordatorios


class Command(BaseCommand):
    help = 'Procesa SOS, ingresos y avisos de Android y web. Usar --loop con supervisión.'
    def add_arguments(self, parser):
        parser.add_argument('--loop', action='store_true')
    def handle(self, *args, **options):
        if not settings.FCM_CREDENTIALS and not all((settings.WEBPUSH_PRIVATE_KEY, settings.WEBPUSH_PUBLIC_KEY, settings.WEBPUSH_SUBJECT)):
            raise CommandError('Configura FCM_CREDENTIALS o las tres variables WEBPUSH antes de iniciar.')
        proximo = 0
        while True:
            if options['loop']:
                close_old_connections()
            if time.monotonic() >= proximo and fecha_envio():
                try:
                    programar_recordatorios()
                except Exception:
                    logging.getLogger(__name__).exception("Error al programar recordatorios de comprobante")
                    proximo = time.monotonic() + 60
                else:
                    proximo = time.monotonic() + 900
            count=procesar_lote()
            if not options['loop']:
                self.stdout.write(f'Entregas procesadas: {count}')
                return
            time.sleep(2)
