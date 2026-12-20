from datetime import date
from datetime import timedelta
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit
from unittest.mock import patch
from django.core import mail
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone
from accounts.models import User, UsuarioColonia
from colonias.models import Casa, Colonia
from residentes.models import Responsable
from .models import ComprobantePago, ComprobanteCuota, CuotaMensual, Pago, TarifaColonia


class EnlacesListado(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.enlaces = []
        self.feed(response.content.decode(response.charset))

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.enlaces.append(dict(attrs))

    def pestana(self, estado):
        return next(a for a in self.enlaces
                    if parse_qs(urlsplit(a.get('href', '')).query).get('estado') == [estado]
                    and 'nav-link' in a.get('class', '').split())


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEFAULT_FROM_EMAIL='avisos@example.com')
class RevisionComprobanteTests(TestCase):
    def setUp(self):
        self.enterContext(patch("django.utils.timezone.localdate", return_value=date(2026, 11, 14)))
        self.colonia=Colonia.objects.create(nombre='Residencial de prueba')
        self.user=User.objects.create_user('residente',rol='RESIDENTE',email='residente@example.com')
        self.responsable=Responsable.objects.create(nombre_completo='Residente',identidad='123',usuario=self.user)
        self.casa=Casa.objects.create(colonia=self.colonia,codigo='A1',responsable_actual=self.responsable)
        self.tesorero=User.objects.create_user('tesorero',rol='TESORERO')
        UsuarioColonia.objects.create(usuario=self.tesorero,colonia=self.colonia)
        TarifaColonia.objects.create(colonia=self.colonia,monto=500,fecha_inicio=date(2026,1,1))
        self.cuota=CuotaMensual.objects.create(casa=self.casa,colonia=self.colonia,responsable=self.responsable,anio=2026,mes=10,monto_original=500,saldo=500)
        self.item=ComprobantePago.objects.create(casa=self.casa,colonia=self.colonia,responsable=self.responsable,enviado_por=self.user,monto=500,metodo_pago='TRANSFERENCIA',archivo='comprobantes/prueba.png')
        ComprobanteCuota.objects.create(comprobante=self.item,cuota=self.cuota)
        self.url=f'/comprobantes/{self.item.pk}/revisar/'
        self.correo=f'/comprobantes/{self.item.pk}/correo/'
        self.client.force_login(self.tesorero)

    def aceptar(self, **datos):
        return self.client.post(self.url, {'estado':'APROBADO','anio':2026,'mes':10,**datos})

    def test_cobros_manuales_bloqueados_hasta_resolver_todos_los_comprobantes(self):
        otra_casa = Casa.objects.create(colonia=self.colonia, codigo="A2", responsable_actual=self.responsable)
        otro = Responsable.objects.create(nombre_completo="Otro vecino", identidad="456")
        casa_libre = Casa.objects.create(colonia=self.colonia, codigo="A3", responsable_actual=otro)
        segundo = ComprobantePago.objects.create(
            casa=otra_casa, colonia=self.colonia, responsable=self.responsable, enviado_por=self.user,
            monto=500, metodo_pago="TRANSFERENCIA", archivo="comprobantes/segundo.pdf",
        )
        for ruta in ("pago_efectivo", "comprobante_tesoreria", "pago_nuevo"):
            with self.subTest(ruta=ruta):
                for enviar in (self.client.get, self.client.post):
                    respuesta = enviar(reverse(ruta), {"casa": otra_casa.pk})
                    self.assertContains(respuesta, f"Revisar comprobante #{self.item.pk}")
                    self.assertNotContains(respuesta, "Confirmar pago y generar recibo")
                self.assertContains(self.client.get(reverse(ruta), {"casa": casa_libre.pk}),
                                    "Confirmar pago y generar recibo")
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.aceptar().status_code, 302)
        url = reverse("pago_efectivo")
        self.assertContains(self.client.get(url, {"casa": self.casa.pk}), f"Revisar comprobante #{segundo.pk}")
        self.client.post(reverse("comprobante_revisar", args=[segundo.pk]), {"estado": "RECHAZADO"})
        self.assertContains(self.client.get(url, {"casa": self.casa.pk}), "Confirmar pago y generar recibo")
        respuesta = self.client.post(url, {"casa": self.casa.pk, "anio": 2026, "mes": 11,
                                            "fecha_pago": "2026-11-14", "monto_total": "500"})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Pago.objects.count(), 2)

    @patch("facturacion.views.primer_comprobante_pendiente", return_value=None)
    def test_revalida_dentro_de_la_transaccion_si_llega_un_comprobante(self, consulta_inicial):
        respuesta = self.client.post(reverse("pago_efectivo"), {
            "casa": self.casa.pk, "anio": 2026, "mes": 10, "fecha_pago": "2026-11-14", "monto_total": "500",
        })
        self.assertContains(respuesta, f"Revisar comprobante #{self.item.pk}")
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.saldo, 500)
        self.assertFalse(Pago.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_corrige_periodo_registra_y_notifica(self):
        self.assertContains(self.client.get(reverse('comprobantes_gestion')), 'name="referencia"')
        self.assertEqual(self.aceptar(referencia="001-BAC").status_code,302)
        self.item.refresh_from_db();self.cuota.refresh_from_db()
        self.assertEqual(self.item.estado,'APROBADO');self.assertIsNotNone(self.item.pago_id)
        self.assertEqual(self.item.referencia, "001-BAC")
        self.assertEqual(self.item.pago.referencia, "001-BAC")
        self.assertContains(self.client.get(self.url), "001-BAC")
        self.assertEqual(self.cuota.saldo,0)
        self.assertEqual(self.item.cuotas.get().mes,10)
        self.assertEqual(self.item.cuotas.get().saldo,0)
        self.assertEqual(self.item.periodos_solicitados,[{'anio':2026,'mes':10}])
        self.assertEqual(len(mail.outbox),1);self.assertEqual(mail.outbox[0].to,['residente@example.com'])
        self.assertIn('Pagado',mail.outbox[0].body)
        self.assertNotIn('image/png', [p.get_content_type() for p in mail.outbox[0].message().walk()])

    def test_correo_del_recibo_incluye_sello_en_linea_y_pdf_adjunto(self):
        self.colonia.nombre = "Residencial Villa Olimpica"
        self.colonia.save(update_fields=["nombre"])
        self.assertEqual(self.aceptar().status_code, 302)
        self.item.refresh_from_db()
        numero = self.item.pago.numero_recibo
        correo, = mail.outbox
        mensaje = BytesParser(policy=policy.default).parsebytes(correo.message().as_bytes())
        self.assertEqual(mensaje.get_content_type(), "multipart/mixed")
        alternativas, pdf = mensaje.iter_parts()
        self.assertEqual(alternativas.get_content_type(), "multipart/alternative")
        texto, cuerpo = alternativas.iter_parts()
        self.assertEqual(texto.get_content_type(), "text/plain")
        self.assertIn(numero, texto.get_content())
        self.assertIn("Comité de Seguridad", texto.get_content())
        self.assertEqual(cuerpo.get_content_type(), "multipart/related")
        contenido, sello = cuerpo.iter_parts()
        self.assertEqual(contenido.get_content_type(), "text/html")
        html = contenido.get_content()
        self.assertIn(numero, html)
        self.assertIn('alt="Comité de Seguridad"', html)
        self.assertEqual(sello.get_content_type(), "image/png")
        self.assertEqual(sello.get_content_disposition(), "inline")
        self.assertTrue(sello.get_content().startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertRegex(sello["Content-ID"], r"^<[^<>]+>$")
        self.assertIn(f'src="cid:{sello["Content-ID"][1:-1]}"', html)
        self.assertEqual(pdf.get_content_disposition(), "attachment")
        self.assertEqual(pdf.get_filename(), f"{numero}.pdf")
        self.assertEqual(pdf.get_content_type(), "application/pdf")
        self.assertTrue(pdf.get_content().startswith(b"%PDF"))

    def test_referencia_duplicada_no_aplica_otro_mes(self):
        self.aceptar(referencia="001 BC")
        segundo = ComprobantePago.objects.create(
            casa=self.casa, colonia=self.colonia, responsable=self.responsable, enviado_por=self.user,
            monto=500, metodo_pago='TRANSFERENCIA', archivo='comprobantes/segundo.png',
        )
        url = reverse('comprobante_revisar', args=[segundo.pk])
        datos = {'anio': 2026, 'mes': 11, 'estado': 'APROBADO', 'referencia': '001bc'}
        self.assertContains(self.client.post(url, datos), "referencia bancaria ya se usó")
        segundo.refresh_from_db()
        self.assertEqual(segundo.estado, 'PENDIENTE')
        self.assertFalse(segundo.cuotas.exists())
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.client.post(url, {**datos, 'referencia': ''}).status_code, 302)

    def test_doble_aceptacion_no_duplica_pago_ni_correo(self):
        self.aceptar();response=self.aceptar(mes=12)
        self.assertContains(response,'ya está registrado')
        self.assertEqual(Pago.objects.count(),1);self.assertEqual(len(mail.outbox),1)
        self.item.refresh_from_db();self.assertEqual(self.item.cuotas.get().mes,10)
        self.client.post(self.url,{'estado':'RECHAZADO'})
        self.item.refresh_from_db();self.assertEqual(self.item.estado,'APROBADO')

    def test_sin_correo_registra_sin_enviar(self):
        self.user.email='';self.user.save()
        self.assertEqual(self.aceptar().status_code,302)
        self.assertEqual(len(mail.outbox),0);self.assertEqual(Pago.objects.count(),1)

    def test_correo_manual_no_aprueba_ni_cambia_periodo(self):
        response=self.client.post(self.correo,{'estado':'APROBADO','anio':2027,'mes':1})
        self.assertEqual(response.status_code,302)
        self.item.refresh_from_db();self.assertEqual(self.item.estado,'PENDIENTE')
        self.assertIsNone(self.item.pago_id);self.assertEqual(self.item.cuotas.get(),self.cuota)
        self.assertEqual(len(mail.outbox),1);self.assertIn('Pendiente',mail.outbox[0].body)
        self.client.post(self.correo);self.assertEqual(len(mail.outbox),1)

    def test_fallback_correo_responsable(self):
        self.user.email='';self.user.save()
        self.responsable.correo='contacto@example.com';self.responsable.save()
        self.client.post(self.correo)
        self.assertEqual(mail.outbox[0].to,['contacto@example.com'])

    @patch('facturacion.services.comprobantes.EmailMultiAlternatives.send',side_effect=OSError)
    def test_fallo_smtp_no_revierte_pago(self, send):
        self.assertEqual(self.aceptar().status_code,302)
        self.item.refresh_from_db();self.assertIsNotNone(self.item.pago_id)
        self.assertTrue(self.item.correo_error);self.assertIsNone(self.item.correo_enviado_en)

    def test_saldo_insuficiente_revierte_cambio_periodo(self):
        self.item.monto=600;self.item.save()
        self.assertContains(self.aceptar(),'supera el saldo')
        self.assertFalse(Pago.objects.exists());self.assertEqual(self.item.cuotas.get(),self.cuota)
        self.assertFalse(CuotaMensual.objects.filter(mes=11).exists())
        self.assertEqual(len(mail.outbox),0)

    def test_aislamiento_roles_csrf_y_metodo(self):
        self.assertEqual(self.client.get(self.correo).status_code,405)
        c=Client(enforce_csrf_checks=True);c.force_login(self.tesorero)
        self.assertEqual(c.post(self.correo).status_code,403)
        self.client.force_login(self.user);self.assertEqual(self.client.post(self.correo).status_code,403)
        self.client.force_login(self.tesorero)
        UsuarioColonia.objects.filter(usuario=self.tesorero).delete()
        self.assertEqual(self.client.post(self.correo).status_code,404)
        self.assertEqual(self.aceptar().status_code,404)

    def test_tabla_miniatura_periodos_y_botones(self):
        response=self.client.get('/comprobantes/')
        for fragment in ['data-preview-type="image"','Confirmar pago y generar recibo','Enviar correo',f'form="revision-{self.item.pk}"','name="anio"','name="mes"']:
            self.assertContains(response,fragment)
        self.assertEqual(self.client.get(self.url).status_code,200)

    def test_abre_pendientes_y_permite_consultar_rechazados_sin_exponer_otras_residenciales(self):
        url = reverse('comprobantes_gestion')
        otra = Colonia.objects.create(nombre='Otra residencial')
        ajeno = Responsable.objects.create(nombre_completo='Responsable de otra residencial')
        casa_ajena = Casa.objects.create(colonia=otra, codigo='B1', responsable_actual=ajeno)
        estados = ComprobantePago.Estado
        def solicitud(casa, estado):
            return ComprobantePago.objects.create(
                casa=casa, colonia=casa.colonia, responsable=casa.responsable_actual, enviado_por=self.user,
                monto=500, metodo_pago='TRANSFERENCIA', archivo='comprobantes/prueba.png', estado=estado,
            )
        rechazado = solicitud(self.casa, estados.RECHAZADO)
        solicitud(self.casa, estados.APROBADO)
        solicitud(casa_ajena, estados.PENDIENTE)
        solicitud(casa_ajena, estados.RECHAZADO)
        for filtros in ({}, {'estado': ''}, {'estado': estados.PENDIENTE, 'colonia': otra.pk}):
            respuesta = self.client.get(url, filtros)
            self.assertEqual(list(respuesta.context['comprobantes']), [self.item])
            self.assertNotContains(respuesta, ajeno.nombre_completo)
            pestanas = EnlacesListado(respuesta)
            self.assertEqual(pestanas.pestana(estados.PENDIENTE).get('aria-current'), 'page')
            self.assertNotIn('aria-current', pestanas.pestana(estados.RECHAZADO))
        destino = urljoin(url, pestanas.pestana(estados.RECHAZADO)['href'])
        respuesta = self.client.get(destino)
        self.assertEqual(list(respuesta.context['comprobantes']), [rechazado])
        self.assertNotContains(respuesta, ajeno.nombre_completo)
        self.assertEqual(EnlacesListado(respuesta).pestana(estados.RECHAZADO).get('aria-current'), 'page')
        for estado in (estados.APROBADO, 'desconocido'):
            self.assertEqual(self.client.get(url, {'estado': estado}).context['page_obj'].paginator.count, 0)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(destino).status_code, 403)

    def test_paginacion_y_cambio_de_pestana_mantienen_residente_y_orden(self):
        url = reverse('comprobantes_gestion')
        rechazados = [ComprobantePago(
            casa=self.casa, colonia=self.colonia, responsable=self.responsable, enviado_por=self.user,
            monto=500, metodo_pago='TRANSFERENCIA', archivo='comprobantes/prueba.png',
            estado=ComprobantePago.Estado.RECHAZADO,
        ) for _ in range(26)]
        ComprobantePago.objects.bulk_create(rechazados)
        filtros = {'estado': 'RECHAZADO', 'residente': str(self.responsable.pk), 'orden': 'residente'}
        primera = self.client.get(url, filtros)
        self.assertEqual(primera.context['page_obj'].paginator.count, 26)
        siguiente = next(a['href'] for a in EnlacesListado(primera).enlaces
                         if parse_qs(urlsplit(a.get('href', '')).query).get('page') == ['2'])
        segunda = self.client.get(urljoin(url, siguiente))
        self.assertEqual(list(segunda.context['comprobantes']), [rechazados[-1]])
        self.assertEqual(segunda.context['residente'], filtros['residente'])
        self.assertEqual(segunda.context['orden'], filtros['orden'])
        pendientes = EnlacesListado(segunda).pestana('PENDIENTE')['href']
        parametros = parse_qs(urlsplit(pendientes).query)
        self.assertIn(parametros.get('page'), (None, ['1']))
        self.assertEqual(parametros['residente'], [filtros['residente']])
        self.assertEqual(parametros['orden'], [filtros['orden']])
        self.assertEqual(list(self.client.get(urljoin(url, pendientes)).context['comprobantes']), [self.item])

    def test_periodo_parcial_rechazado(self):
        response=self.client.post(self.url,{'estado':'APROBADO','anio':2026})
        self.assertContains(response,'Indica tanto')
        self.assertFalse(Pago.objects.exists())

    def test_inicio_tesorero_solicitudes_y_orden_por_antiguedad_o_residente(self):
        self.assertRedirects(self.client.get(reverse('dashboard')), reverse('comprobantes_gestion'))
        persona = Responsable.objects.create(nombre_completo='Ana', identidad='456')
        casa = Casa.objects.create(colonia=self.colonia, codigo='A2', responsable_actual=persona)
        nuevo = ComprobantePago.objects.create(casa=casa, colonia=self.colonia,
            responsable=persona, enviado_por=self.user, monto=500,
            metodo_pago='TRANSFERENCIA', archivo='comprobantes/ana.png')
        ComprobantePago.objects.filter(pk=self.item.pk).update(created_at=timezone.now()-timedelta(days=2))
        response = self.client.get(reverse('comprobantes_gestion'))
        self.assertEqual([c.pk for c in response.context['comprobantes']], [self.item.pk, nuevo.pk])
        response = self.client.get(reverse('comprobantes_gestion'), {'orden': 'residente'})
        self.assertEqual([c.pk for c in response.context['comprobantes']], [nuevo.pk, self.item.pk])
        response = self.client.get(reverse('comprobantes_gestion'), {'residente': persona.pk})
        self.assertEqual([c.pk for c in response.context['comprobantes']], [nuevo.pk])
        otra = Colonia.objects.create(nombre='Otra colonia')
        Casa.objects.filter(pk=casa.pk).update(colonia=otra)
        ComprobantePago.objects.filter(pk=nuevo.pk).update(colonia=otra)
        response = self.client.get(reverse('comprobantes_gestion'), {'colonia': otra.pk})
        self.assertEqual([c.pk for c in response.context['comprobantes']], [self.item.pk])
        self.assertNotContains(response, 'Ana')
        self.assertEqual(self.client.post(reverse('comprobante_revisar', args=[nuevo.pk]), {'estado':'APROBADO'}).status_code, 404)

    def test_confirmacion_muestra_recibo_y_periodo_pagado_al_residente(self):
        response = self.client.get(reverse('comprobantes_gestion'))
        self.assertNotContains(response, 'Ver recibo')
        self.assertEqual(self.aceptar(mes=10).status_code, 302)
        self.item.refresh_from_db()
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.estado, 'PAGADA')
        self.assertEqual(self.cuota.saldo, 0)
        self.assertEqual(self.item.estado_visible, 'Pagado')
        recibo = reverse('recibo_detalle', args=[self.item.pago_id])
        response = self.client.get(reverse('comprobantes_gestion'))
        self.assertNotContains(response, recibo)
        self.assertEqual(response.context['page_obj'].paginator.count, 0)
        response = self.client.get(reverse('comprobantes_gestion'), {'estado': 'APROBADO'})
        self.assertEqual(response.context['page_obj'].paginator.count, 0)
        response = self.client.get(reverse('tesoreria'), {'anio': 2026, 'mes': 10})
        self.assertContains(response, recibo)
        self.assertContains(response, 'Ver comprobante / correo')
        self.assertEqual(response.context['recaudado'], 500)
        self.assertNotContains(response, 'Confirmar pago y generar recibo')
        self.assertEqual(self.client.get(recibo).status_code, 200)
        self.client.force_login(self.user)
        response = self.client.get(reverse('comprobantes_residente', args=[self.casa.pk]))
        self.assertContains(response, 'Pagado')
        self.assertContains(response, recibo)
        self.assertEqual(self.client.get(recibo).status_code, 200)
        response = self.client.get(reverse('mi_cuenta_casa', args=[self.casa.pk]), {'anio': 2026})
        octubre = next(c for c in response.context['cuotas'] if c['numero'] == 10)
        self.assertEqual(octubre['cuota'].estado, 'PAGADA')

    def test_correo_siempre_disponible_sin_destinatario_y_sin_pago(self):
        self.user.email = ''
        self.user.save()
        response = self.client.get(reverse('comprobantes_gestion'))
        self.assertContains(response, '<button class="btn btn-outline-primary mt-2">Enviar correo</button>', html=True)
        self.client.post(self.correo)
        self.item.refresh_from_db()
        self.assertEqual(self.item.estado, 'PENDIENTE')
        self.assertIsNone(self.item.pago_id)
        self.assertEqual(len(mail.outbox), 0)

    def test_abono_no_marca_mes_completo_y_anulacion_restaura_estado(self):
        from .services import anular_pago
        self.item.monto = 200
        self.item.save()
        self.aceptar(mes=10)
        self.cuota.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(self.cuota.estado, 'PARCIAL')
        self.assertEqual(self.cuota.saldo, 300)
        anular_pago(pago=self.item.pago, motivo='Prueba de anulación', usuario=self.tesorero)
        self.item.refresh_from_db()
        self.cuota.refresh_from_db()
        self.assertEqual(self.item.estado_visible, 'Pago anulado')
        self.assertEqual(self.cuota.estado, 'PENDIENTE')
