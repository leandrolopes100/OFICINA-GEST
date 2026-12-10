import io
from decimal import Decimal
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, Image
from reportlab.lib.enums import TA_RIGHT
from django.conf import settings
from django.contrib.staticfiles import finders
from django.utils import timezone

from core.pdf import desenhar_rodape, formatar_quantidade, metadados, texto_seguro
from core.templatetags.oficina_tags import currency
from core.whatsapp import mascarar_telefone


def gerar_pdf_orcamento(orcamento, mostrar_telefone=True, url_privacidade=''):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            rightMargin=2*cm, leftMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm,
                            **metadados(f'Orçamento {orcamento.numero}'))
    styles = getSampleStyleSheet()
    story = []

    normal = styles['Normal']
    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8)

    # Header
    logo_path = finders.find(settings.OFICINA_LOGO)
    logo = Image(logo_path, width=5.5*cm, height=1.6*cm, kind='proportional', hAlign='LEFT') if logo_path else ''
    titulo_style = ParagraphStyle('titulo', parent=styles['Normal'], alignment=TA_RIGHT, fontSize=14, fontName='Helvetica-Bold', leading=17)
    num_style = ParagraphStyle('num', parent=styles['Normal'], alignment=TA_RIGHT, fontSize=11)
    header = Table(
        [[logo, [Paragraph('ORÇAMENTO DE SERVIÇOS', titulo_style), Paragraph(f'<b>Nº {orcamento.numero}</b>', num_style)]]],
        colWidths=[8.5*cm, 8.5*cm],
    )
    header.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))
    story.append(header)
    story.append(HRFlowable(width='100%', thickness=2, color=colors.HexColor('#1a1a2e'), spaceBefore=6))
    story.append(Spacer(1, 0.4*cm))

    # Cliente/Veículo info
    telefone = orcamento.cliente.telefone
    info_data = [
        ['Cliente:', orcamento.cliente.nome, 'Telefone:', telefone if mostrar_telefone else mascarar_telefone(telefone)],
        ['Veículo:', str(orcamento.veiculo.modelo), 'Placa:', orcamento.veiculo.placa],
        ['Data:', timezone.localtime(orcamento.data_criacao).strftime('%d/%m/%Y'), 'Validade:', orcamento.data_validade.strftime('%d/%m/%Y')],
        ['KM:', str(orcamento.km_entrada), 'Status:', orcamento.get_status_display()],
    ]
    info_table = Table(info_data, colWidths=[3*cm, 7*cm, 3*cm, 4*cm])
    info_table.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('BACKGROUND', (2, 0), (2, -1), colors.lightgrey),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 0.5*cm))

    # Serviços
    story.append(Paragraph('<b>SERVIÇOS</b>', styles['Heading3']))
    svc_data = [['Descrição', 'Qtd', 'Valor Unit.', 'Total']]
    for item in orcamento.itens_servico.all():
        svc_data.append([
            item.descricao,
            formatar_quantidade(item.quantidade),
            currency(item.preco_unitario),
            currency(item.total),
        ])
    if len(svc_data) > 1:
        t = Table(svc_data, colWidths=[10*cm, 2*cm, 3*cm, 3*cm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightyellow]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.3*cm))

    # Peças
    story.append(Paragraph('<b>PEÇAS / MATERIAIS</b>', styles['Heading3']))
    peca_data = [['Descrição', 'Qtd', 'Valor Unit.', 'Total']]
    for item in orcamento.itens_peca.all():
        peca_data.append([
            item.descricao,
            formatar_quantidade(item.quantidade),
            currency(item.preco_unitario),
            currency(item.total),
        ])
    if len(peca_data) > 1:
        t = Table(peca_data, colWidths=[10*cm, 2*cm, 3*cm, 3*cm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkgreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgreen]),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.5*cm))

    # Totais
    totais_data = [
        ['Subtotal Serviços:', currency(orcamento.subtotal_servicos)],
        ['Subtotal Peças:', currency(orcamento.subtotal_pecas)],
    ]
    if orcamento.desconto_valor:
        totais_data.append(['Desconto:', f'- {currency(orcamento.desconto_valor)}'])
    if orcamento.taxa_valor:
        totais_data.append(['Taxa/Acréscimo:', currency(orcamento.taxa_valor)])
    totais_data.append(['TOTAL:', currency(orcamento.total)])

    t = Table(totais_data, colWidths=[13*cm, 4*cm])
    t.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, -1), (-1, -1), 12),
        ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
        ('LINEABOVE', (0, -1), (-1, -1), 1, colors.black),
    ]))
    story.append(t)

    if orcamento.observacoes:
        story.append(Spacer(1, 0.5*cm))
        story.append(Paragraph(f'<b>Observações:</b> {texto_seguro(orcamento.observacoes)}', small))
    if orcamento.condicoes:
        story.append(Paragraph(f'<b>Condições:</b> {texto_seguro(orcamento.condicoes)}', small))

    story.append(Spacer(1, 1*cm))
    story.append(HRFlowable(width='100%'))
    story.append(Paragraph('Assinatura do Cliente: _______________________________   Data: ___/___/______', small))

    doc.url_privacidade = url_privacidade
    doc.build(story, onFirstPage=desenhar_rodape, onLaterPages=desenhar_rodape)
    return buffer.getvalue()
