from html import escape

from django.conf import settings
from reportlab.lib import colors

TEXTO_RODAPE = 'Oficina Gest - Sistema de Gestão · lopsystem.com.br'
URL_LOPSYSTEM = 'https://lopsystem.com.br'


def texto_seguro(valor):
    return escape(str(valor or ''), quote=False).replace('\r\n', '\n').replace('\n', '<br/>')


def metadados(titulo):
    return {
        'title': titulo,
        'subject': titulo,
        'author': settings.OFICINA_NOME,
        'creator': 'Oficina Gest',
        'producer': 'Oficina Gest',
    }


def formatar_quantidade(valor):
    return f'{valor.normalize():f}'.replace('.', ',')


def desenhar_rodape(canvas, doc):
    canvas.saveState()
    canvas.setFont('Helvetica', 7.5)
    canvas.setFillColor(colors.HexColor('#6c757d'))
    largura_pagina = doc.pagesize[0]
    y = doc.bottomMargin / 2
    canvas.drawCentredString(largura_pagina / 2, y, TEXTO_RODAPE)
    largura_texto = canvas.stringWidth(TEXTO_RODAPE, 'Helvetica', 7.5)
    x0 = (largura_pagina - largura_texto) / 2
    canvas.linkURL(URL_LOPSYSTEM, (x0, y - 2, x0 + largura_texto, y + 8), relative=0)
    url_privacidade = getattr(doc, 'url_privacidade', '')
    if url_privacidade:
        texto = f'Aviso de privacidade: {url_privacidade}'
        largura_texto = canvas.stringWidth(texto, 'Helvetica', 7.5)
        x0 = (largura_pagina - largura_texto) / 2
        canvas.drawString(x0, y - 11, texto)
        canvas.linkURL(url_privacidade, (x0, y - 13, x0 + largura_texto, y - 3), relative=0)
    canvas.restoreState()
