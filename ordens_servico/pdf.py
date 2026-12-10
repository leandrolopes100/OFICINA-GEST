import io
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable, Image
from reportlab.lib.enums import TA_RIGHT
from django.contrib.staticfiles import finders
from django.utils import timezone

from core.pdf import desenhar_rodape, formatar_quantidade, metadados, texto_seguro
from core.templatetags.oficina_tags import currency
from core.whatsapp import mascarar_telefone


def gerar_pdf_os(os_obj, para_cliente=False, mostrar_telefone=True, url_privacidade=''):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4,
                            rightMargin=2*cm, leftMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm,
                            **metadados(f'Ordem de serviço {os_obj.numero}'))
    styles = getSampleStyleSheet()
    story = []

    small = ParagraphStyle('small', parent=styles['Normal'], fontSize=8)

    logo_path = finders.find('logo_parceiro_claro.png')
    logo = Image(logo_path, width=5.5*cm, height=1.6*cm, kind='proportional', hAlign='LEFT') if logo_path else ''
    titulo_style = ParagraphStyle('titulo', parent=styles['Normal'], alignment=TA_RIGHT, fontSize=14, fontName='Helvetica-Bold', leading=17)
    num_style = ParagraphStyle('num', parent=styles['Normal'], alignment=TA_RIGHT, fontSize=11)
    header = Table(
        [[logo, [Paragraph('ORDEM DE SERVIÇO', titulo_style), Paragraph(f'<b>OS Nº {os_obj.numero}</b>', num_style)]]],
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

    telefone = os_obj.cliente.telefone
    info_data = [
        ['Cliente:', os_obj.cliente.nome, 'Telefone:', telefone if mostrar_telefone else mascarar_telefone(telefone)],
        ['Veículo:', str(os_obj.veiculo.modelo), 'Placa:', os_obj.veiculo.placa],
        ['Abertura:', timezone.localtime(os_obj.data_abertura).strftime('%d/%m/%Y %H:%M'), 'Mecânico:', str(os_obj.mecanico) if os_obj.mecanico else '—'],
        ['KM Entrada:', str(os_obj.km_entrada), 'Status:', os_obj.get_status_display()],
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
    story.append(Spacer(1, 0.3*cm))

    story.append(Paragraph(f'<b>Defeito Relatado:</b> {texto_seguro(os_obj.defeito_relatado)}', small))
    if os_obj.diagnostico and not para_cliente:
        story.append(Paragraph(f'<b>Diagnóstico:</b> {texto_seguro(os_obj.diagnostico)}', small))
    story.append(Spacer(1, 0.3*cm))

    svc_data = [['Serviço', 'Qtd', 'Valor Unit.', 'Total']]
    for item in os_obj.itens_servico.all():
        svc_data.append([item.descricao, formatar_quantidade(item.quantidade), currency(item.preco_unitario), currency(item.total)])
    if len(svc_data) > 1:
        t = Table(svc_data, colWidths=[10*cm, 2*cm, 3*cm, 3*cm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        story.append(Paragraph('<b>SERVIÇOS</b>', styles['Heading3']))
        story.append(t)
        story.append(Spacer(1, 0.3*cm))

    peca_data = [['Peça / Material', 'Qtd', 'Valor Unit.', 'Total']]
    for item in os_obj.itens_peca.all():
        peca_data.append([item.descricao, formatar_quantidade(item.quantidade), currency(item.preco_unitario), currency(item.total)])
    if len(peca_data) > 1:
        t = Table(peca_data, colWidths=[10*cm, 2*cm, 3*cm, 3*cm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.darkgreen),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
        ]))
        story.append(Paragraph('<b>PEÇAS / MATERIAIS</b>', styles['Heading3']))
        story.append(t)
        story.append(Spacer(1, 0.3*cm))

    totais_data = [
        ['Subtotal Serviços:', currency(os_obj.subtotal_servicos)],
        ['Subtotal Peças:', currency(os_obj.subtotal_pecas)],
    ]
    if os_obj.desconto_valor:
        totais_data.append(['Desconto:', f'- {currency(os_obj.desconto_valor)}'])
    if os_obj.abatimento_devolucoes:
        totais_data.append(['Peças devolvidas:', f'- {currency(os_obj.abatimento_devolucoes)}'])
    totais_data.append(['TOTAL:', currency(os_obj.total)])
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
    story.append(Spacer(1, 1.5*cm))
    story.append(HRFlowable(width='100%'))
    story.append(Paragraph('Assinatura do Cliente: _______________________________   Data: ___/___/______', small))

    doc.url_privacidade = url_privacidade
    doc.build(story, onFirstPage=desenhar_rodape, onLaterPages=desenhar_rodape)
    return buffer.getvalue()
