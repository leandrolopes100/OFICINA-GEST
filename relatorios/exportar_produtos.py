from io import BytesIO

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from .exportar_lucro import (
    COR_DESTAQUE, COR_VERDE, COR_VERMELHA, FONTE_NEGRITO, FONTE_SECAO, FONTE_SUBTITULO, FONTE_TITULO,
    FORMATO_DATA, FORMATO_PERCENTUAL, FORMATO_REAIS, PREENCHIMENTO_LUCRO, PREENCHIMENTO_PREJUIZO,
    _escrever, _linha_de_cabecalho, _linha_de_total, _percentual,
)

FORMATO_QUANTIDADE = '#,##0.###'
ORIGENS = {'': 'OS e balcão', 'os': 'Só ordens de serviço', 'balcao': 'Só venda balcão'}


def _descricao_filtros(dados):
    partes = [ORIGENS[dados['origem']]]
    if dados['nome_categoria']:
        partes.append(f'categoria {dados["nome_categoria"]}')
    if dados['busca']:
        partes.append(f'busca "{dados["busca"]}"')
    return ' · '.join(partes)


def _cabecalho(aba, titulo, dados):
    aba['A1'] = 'OFICINA GEST'
    aba['A1'].font = Font(bold=True, size=10, color=COR_DESTAQUE)
    aba['A2'] = f'{titulo} — {dados["rotulo_periodo"]}'
    aba['A2'].font = FONTE_TITULO
    aba['A3'] = (
        f'Emitido em {dados["emitido_em"]:%d/%m/%Y às %H:%M} por {dados["emitido_por"]} · '
        f'{_descricao_filtros(dados)} · considera o que foi pago no período'
    )
    aba['A3'].font = FONTE_SUBTITULO


def _tabela(aba, titulos, linhas, formatos, linha_cabecalho=5, total=None, larguras=()):
    _linha_de_cabecalho(aba, linha_cabecalho, titulos)
    linha = linha_cabecalho
    for valores in linhas:
        linha += 1
        for coluna, valor in enumerate(valores, start=1):
            celula = aba.cell(row=linha, column=coluna, value=valor)
            if coluna in formatos:
                celula.number_format = formatos[coluna]
    ultima = linha
    if linhas:
        aba.auto_filter.ref = f'A{linha_cabecalho}:{get_column_letter(len(titulos))}{ultima}'
        if total:
            linha += 1
            aba.cell(row=linha, column=1, value='Total')
            for coluna in total:
                letra = get_column_letter(coluna)
                celula = aba.cell(row=linha, column=coluna, value=f'=SUM({letra}{linha_cabecalho + 1}:{letra}{ultima})')
                celula.number_format = formatos.get(coluna, FORMATO_REAIS)
            _linha_de_total(aba, linha, len(titulos))
    else:
        aba.cell(row=linha_cabecalho + 1, column=1, value='Nada encontrado com esses filtros.')
    aba.freeze_panes = f'A{linha_cabecalho + 1}'
    for indice, largura in enumerate(larguras, start=1):
        aba.column_dimensions[get_column_letter(indice)].width = largura
    return linha_cabecalho + 1, ultima, linha


def _aba_resumo(livro, dados):
    relatorio, estoque = dados['relatorio'], dados['estoque']
    aba = livro.active
    aba.title = 'Resumo'
    _cabecalho(aba, 'Relatório de Produtos', dados)
    linha = 5
    aba.cell(row=linha, column=1, value='Vendas no período').font = FONTE_SECAO
    linhas = [
        ('Receita bruta das peças', relatorio.receita_bruta, FORMATO_REAIS),
        ('(−) Descontos rateados e abatimentos', -relatorio.desconto_total, FORMATO_REAIS),
        ('(−) Devolvido a clientes', -relatorio.devolvido, FORMATO_REAIS),
        ('Receita com peças', relatorio.receita_liquida, FORMATO_REAIS),
        ('(−) Custo das peças', -relatorio.custo_liquido, FORMATO_REAIS),
    ]
    for rotulo, valor, formato in linhas:
        linha += 1
        _escrever(aba, linha, rotulo, float(valor), formato, recuo=1)
    linha += 1
    _escrever(
        aba, linha, 'Lucro com peças', float(relatorio.lucro), FORMATO_REAIS, fonte=FONTE_NEGRITO,
        preenchimento=PREENCHIMENTO_LUCRO if relatorio.lucro >= 0 else PREENCHIMENTO_PREJUIZO,
    )
    linha += 1
    _escrever(aba, linha, 'Margem', _percentual(relatorio.margem), FORMATO_PERCENTUAL, recuo=1)
    linha += 1
    _escrever(aba, linha, 'Vendas com peças', relatorio.qtd_vendas, '0', recuo=1)
    linha += 1
    _escrever(aba, linha, 'Produtos diferentes vendidos', relatorio.qtd_produtos, '0', recuo=1)

    linha += 2
    aba.cell(row=linha, column=1, value='Estoque hoje').font = FONTE_SECAO
    for rotulo, valor, formato in [
        ('Valor em estoque (custo de compra)', float(estoque.valor_total), FORMATO_REAIS),
        (f'Parado há {dados["dias_parado"]}+ dias', float(estoque.valor_parado), FORMATO_REAIS),
        ('Produtos parados', len(estoque.parados), '0'),
        ('Produtos que podem faltar', len(estoque.pode_faltar), '0'),
    ]:
        linha += 1
        _escrever(aba, linha, rotulo, valor, formato, recuo=1)

    linha += 2
    aba.cell(row=linha, column=1, value=(
        'O desconto de cada OS ou venda é dividido entre os itens pelo valor de cada um. Devoluções contam na data '
        'em que aconteceram. Taxas de cartão não entram por produto.'
    )).font = FONTE_SUBTITULO
    aba.column_dimensions['A'].width = 48
    aba.column_dimensions['B'].width = 18
    aba.sheet_view.showGridLines = False


def _observacoes(linha):
    observacoes = []
    if linha.qtd_abaixo_do_custo:
        observacoes.append('vendido abaixo do custo')
    if linha.custo_estimado:
        observacoes.append('custo estimado')
    return ', '.join(observacoes)


def _aba_produtos(livro, dados):
    aba = livro.create_sheet('Produtos')
    _cabecalho(aba, 'Ranking de produtos', dados)
    titulos = [
        'Código', 'Produto', 'Categoria', 'Unid.', 'Qtd. vendida', 'Qtd. devolvida', 'Vendas', 'Receita bruta',
        'Desconto', 'Devolvido', 'Receita', 'Custo', 'Lucro', 'Margem', '% do lucro', 'Observação',
    ]
    linhas = [
        [
            linha.produto.codigo, linha.produto.nome, linha.produto.categoria.nome if linha.produto.categoria else '',
            linha.produto.unidade, float(linha.quantidade), float(linha.quantidade_devolvida), linha.qtd_vendas,
            float(linha.receita_bruta), float(linha.desconto_total), float(linha.devolvido), float(linha.receita_liquida),
            float(linha.custo_liquido), float(linha.lucro), _percentual(linha.margem), _percentual(linha.participacao),
            _observacoes(linha),
        ]
        for linha in dados['linhas']
    ]
    formatos = {5: FORMATO_QUANTIDADE, 6: FORMATO_QUANTIDADE, 7: '0', 14: FORMATO_PERCENTUAL, 15: FORMATO_PERCENTUAL}
    formatos.update({coluna: FORMATO_REAIS for coluna in range(8, 14)})
    primeira, ultima, total = _tabela(
        aba, titulos, linhas, formatos, total=range(8, 14),
        larguras=(12, 34, 16, 7, 12, 13, 9, 15, 13, 13, 15, 15, 15, 10, 11, 28),
    )
    for indice, linha in enumerate(dados['linhas'], start=primeira):
        aba.cell(row=indice, column=13).font = Font(bold=True, color=COR_VERMELHA if linha.lucro < 0 else COR_VERDE)
    if linhas:
        margem = aba.cell(row=total, column=14, value=f'=IF(K{total}=0,"",M{total}/K{total})')
        margem.number_format = FORMATO_PERCENTUAL
        margem.font = FONTE_NEGRITO


def _aba_categorias(livro, dados):
    aba = livro.create_sheet('Categorias')
    _cabecalho(aba, 'Por categoria', dados)
    linhas = [
        [grupo['nome'], grupo['produtos'], float(grupo['receita']), float(grupo['custo']), float(grupo['lucro']), _percentual(grupo['margem'])]
        for grupo in dados['categorias_resumo']
    ]
    formatos = {2: '0', 3: FORMATO_REAIS, 4: FORMATO_REAIS, 5: FORMATO_REAIS, 6: FORMATO_PERCENTUAL}
    _tabela(aba, ['Categoria', 'Produtos', 'Receita', 'Custo', 'Lucro', 'Margem'], linhas, formatos,
            total=(2, 3, 4, 5), larguras=(28, 11, 16, 16, 16, 11))


def _aba_vendas(livro, dados):
    aba = livro.create_sheet('Vendas por item')
    _cabecalho(aba, 'Cada venda e devolução', dados)
    ocorrencias = sorted(
        (
            (linha.produto, ocorrencia)
            for linha in dados['relatorio'].linhas_por_produto.values()
            for ocorrencia in linha.ocorrencias
        ),
        key=lambda par: (par[1].data, par[1].devolucao, par[1].rotulo_documento, par[0].nome),
    )
    linhas = [
        [
            ocorrencia.data, ocorrencia.rotulo_documento,
            'Devolução' if ocorrencia.devolucao else ('OS' if ocorrencia.origem == 'os' else 'Balcão'),
            produto.codigo, produto.nome, float(ocorrencia.quantidade),
            None if ocorrencia.devolucao else float(ocorrencia.preco_unitario), float(ocorrencia.desconto),
            float(ocorrencia.receita), float(ocorrencia.custo), float(ocorrencia.lucro),
        ]
        for produto, ocorrencia in ocorrencias
    ]
    formatos = {1: FORMATO_DATA, 6: FORMATO_QUANTIDADE}
    formatos.update({coluna: FORMATO_REAIS for coluna in range(7, 12)})
    _tabela(
        aba, ['Data', 'Documento', 'Tipo', 'Código', 'Produto', 'Qtd.', 'Preço un.', 'Desconto', 'Receita', 'Custo', 'Lucro'],
        linhas, formatos, total=(8, 9, 10, 11), larguras=(12, 12, 11, 12, 34, 9, 13, 13, 14, 14, 14),
    )


def _aba_estoque(livro, dados):
    estoque = dados['estoque']
    aba = livro.create_sheet('Pode faltar')
    _cabecalho(aba, f'Pode faltar — ritmo dos últimos {dados["dias_ritmo"]} dias (situação de hoje)', dados)
    linhas = [
        [
            linha.produto.codigo, linha.produto.nome, float(linha.produto.estoque_atual), float(linha.produto.estoque_minimo),
            float(linha.saida_no_ritmo), linha.dias_de_cobertura,
        ]
        for linha in estoque.pode_faltar
    ]
    _tabela(
        aba, ['Código', 'Produto', 'Estoque', 'Mínimo', f'Saída {dados["dias_ritmo"]}d', 'Dura (dias)'], linhas,
        {3: FORMATO_QUANTIDADE, 4: FORMATO_QUANTIDADE, 5: FORMATO_QUANTIDADE, 6: '0'}, larguras=(12, 34, 11, 11, 12, 12),
    )

    aba = livro.create_sheet('Parados')
    _cabecalho(aba, f'Parados há {dados["dias_parado"]}+ dias (situação de hoje)', dados)
    linhas = [
        [
            linha.produto.codigo, linha.produto.nome, float(linha.produto.estoque_atual), float(linha.valor),
            _data_local(linha.ultima_venda), linha.dias_sem_vender,
        ]
        for linha in estoque.parados
    ]
    _tabela(
        aba, ['Código', 'Produto', 'Estoque', 'Valor parado', 'Última venda', 'Dias sem vender'], linhas,
        {3: FORMATO_QUANTIDADE, 4: FORMATO_REAIS, 5: FORMATO_DATA, 6: '0'}, total=(4,), larguras=(12, 34, 11, 15, 14, 15),
    )


def _data_local(momento):
    return timezone.localtime(momento).date() if momento else None


def gerar_planilha_produtos(dados):
    livro = Workbook()
    _aba_resumo(livro, dados)
    _aba_produtos(livro, dados)
    _aba_categorias(livro, dados)
    _aba_vendas(livro, dados)
    _aba_estoque(livro, dados)
    for aba in livro.worksheets[1:]:
        aba.cell(row=5, column=1).alignment = Alignment(horizontal='left', vertical='center')
    livro.properties.title = f'Relatório de Produtos {dados["rotulo_periodo"]}'
    livro.properties.creator = 'Oficina Gest'
    saida = BytesIO()
    livro.save(saida)
    return saida.getvalue()
