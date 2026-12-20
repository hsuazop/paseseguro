from functools import lru_cache
from io import BytesIO
from pathlib import Path
from subprocess import run

import reportlab
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont
from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


ESCALA = 4
ANCHO = 310 * ESCALA
MARGEN = 15 * ESCALA
AZUL = "#0d6efd"
TEXTO = "#212529"


def generar_qr(url, *, ancho_maximo=None):
    qr = QRCode(None, QRErrorCorrectLevel.M)
    qr.addData(url)
    qr.make()
    lado = qr.getModuleCount()
    # Conservar cuatro módulos blancos en cada borde y escalar por múltiplos enteros.
    imagen = Image.new("1", (lado + 8, lado + 8), 1)
    for y in range(lado):
        for x in range(lado):
            if qr.isDark(y, x):
                imagen.putpixel((x + 4, y + 4), 0)
    modulo = max(1, ancho_maximo // imagen.width) if ancho_maximo else 8
    return imagen.resize((imagen.width * modulo, imagen.height * modulo), Image.Resampling.NEAREST)


def _ruta_fuente(negrita):
    nombre = "VeraBd.ttf" if negrita else "Vera.ttf"
    return Path(reportlab.__file__).parent / "fonts" / nombre


class _FuentePDF:
    def __init__(self, tamano, negrita):
        self.nombre = "PaseVeraBold" if negrita else "PaseVera"
        self.tamano = tamano * ESCALA
        if self.nombre not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(self.nombre, str(_ruta_fuente(negrita))))

    def getlength(self, texto):
        return pdfmetrics.stringWidth(texto, self.nombre, self.tamano)


@lru_cache(maxsize=16)
def _fuente(tamano, negrita=False):
    try:
        return ImageFont.truetype(str(_ruta_fuente(negrita)), size=tamano * ESCALA)
    except ImportError:
        # Algunas instalaciones de Pillow pueden procesar PNG pero carecen de FreeType.
        return _FuentePDF(tamano, negrita)


def _agregar_textos(imagen, textos):
    if isinstance(textos[0][3], _FuentePDF):
        pdf = BytesIO()
        pagina = Canvas(pdf, pagesize=imagen.size, pageCompression=1)
        pagina.drawInlineImage(imagen, 0, 0, *imagen.size)
        for x, y, contenido, fuente, color in textos:
            ascenso, descenso = pdfmetrics.getAscentDescent(fuente.nombre, fuente.tamano)
            linea_base = imagen.height - y - (ascenso + descenso) / 2
            pagina.setFillColor(HexColor(color))
            pagina.setFont(fuente.nombre, fuente.tamano)
            pagina.drawString(x, linea_base, contenido)
        pagina.showPage()
        pagina.save()
        png = run(
            ["pdftoppm", "-singlefile", "-r", "72", "-png", "-"],
            input=pdf.getvalue(), capture_output=True, check=True, timeout=15,
        ).stdout
        with Image.open(BytesIO(png)) as pagina_png:
            return pagina_png.convert("RGB")

    dibujo = ImageDraw.Draw(imagen)
    for x, y, contenido, fuente, color in textos:
        dibujo.text((x, y), contenido, font=fuente, fill=color, anchor="lm")
    return imagen


def _lineas(texto, fuente):
    ancho = ANCHO - 2 * MARGEN
    lineas = []
    actual = ""
    for palabra in texto.split():
        nueva = f"{actual} {palabra}".strip()
        if fuente.getlength(nueva) <= ancho:
            actual = nueva
            continue
        if actual:
            lineas.append(actual)
        actual = palabra
        if fuente.getlength(palabra) > ancho:
            actual = ""
            for letra in palabra:
                if actual and fuente.getlength(actual + letra) > ancho:
                    lineas.append(actual)
                    actual = ""
                actual += letra
    lineas.append(actual)
    return lineas


def generar_tarjeta(visita, url):
    nombre = _lineas(visita.nombre_visitante, _fuente(16))
    direccion = _lineas(f"{visita.casa.colonia.nombre} · Casa {visita.casa.codigo}", _fuente(12))
    y_direccion = 163 + (len(nombre) - 1) * 21
    qr = generar_qr(url, ancho_maximo=ANCHO - 2 * MARGEN)
    inicio_qr = y_direccion + (len(direccion) - 1) * 18 + 16
    alto_qr = (qr.height + ESCALA - 1) // ESCALA
    y_clave = inicio_qr + alto_qr + 12
    alto = (y_clave + 204) * ESCALA
    imagen = Image.new("RGB", (ANCHO, alto), "#f8f9fa")
    dibujo = ImageDraw.Draw(imagen)
    dibujo.rounded_rectangle((0, 0, ANCHO - 1, alto - 1), 6 * ESCALA, fill="white")
    textos = []

    def texto(centro_y, contenido, tamano, *, negrita=False, color=TEXTO):
        fuente = _fuente(tamano, negrita)
        x = (ANCHO - fuente.getlength(contenido)) / 2
        textos.append((x, centro_y * ESCALA, contenido, fuente, color))

    def recuadro(inicio, fin, radio, fondo, borde=None):
        dibujo.rounded_rectangle((MARGEN, inicio * ESCALA, ANCHO - MARGEN, fin * ESCALA),
                                 radio * ESCALA, fill=fondo, outline=borde, width=ESCALA)

    def dato(centro_y, etiqueta, valor):
        regular, negrita = _fuente(12), _fuente(12, True)
        ancho_etiqueta = negrita.getlength(etiqueta)
        x = (ANCHO - ancho_etiqueta - regular.getlength(valor)) / 2
        textos.append((x, centro_y * ESCALA, etiqueta, negrita, TEXTO))
        textos.append((x + ancho_etiqueta, centro_y * ESCALA, valor, regular, TEXTO))

    dibujo.polygon([(x * ESCALA, y * ESCALA) for x, y in ((155, 21), (167, 33), (155, 45), (143, 33))],
                   fill=AZUL)
    texto(67, "Residencial Segura", 17)
    texto(93, "Invitación de acceso", 12, color="#495057")
    dibujo.line((MARGEN, 114 * ESCALA, ANCHO - MARGEN, 114 * ESCALA), fill="#ced4da", width=ESCALA)
    for fila, linea in enumerate(nombre):
        texto(137 + fila * 21, linea, 16)
    for fila, linea in enumerate(direccion):
        texto(y_direccion + fila * 18, linea, 12)

    recuadro(y_clave, y_clave + 69, 6, "#f8f9fa")
    texto(y_clave + 22, "CLAVE DE ACCESO", 10, color="#495057")
    texto(y_clave + 44, visita.clave_acceso, 21, negrita=True, color=AZUL)
    fecha = timezone.template_localtime(visita.fecha_inicio)
    dato(y_clave + 91, "Fecha: ", fecha.strftime("%d/%m/%Y %H:%M"))
    dato(y_clave + 121, "Personas autorizadas: ", str(visita.max_personas))
    if visita.vigente:
        recuadro(y_clave + 143, y_clave + 187, 5, "#d1e7dd", "#a3cfbb")
        texto(y_clave + 165, "Acceso vigente", 12, color="#0a3622")
    else:
        recuadro(y_clave + 143, y_clave + 187, 5, "#f8d7da", "#f1aeb5")
        texto(y_clave + 165, "Acceso no vigente", 12, color="#58151c")
    imagen = _agregar_textos(imagen, textos)
    # Alinear el origen con los píxeles de la vista de 310 px para mantener nítidos los módulos.
    x_qr = ((ANCHO - qr.width) // (2 * ESCALA)) * ESCALA
    imagen.paste(qr, (x_qr, inicio_qr * ESCALA))
    return imagen
