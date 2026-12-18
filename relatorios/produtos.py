import calendar
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Max, Q, Sum
from django.utils import timezone

ZERO = Decimal('0')
CENTAVO = Decimal('0.01')
PERIODOS = {
    'mes': 'Mês',
    '3m': 'Últimos 3 meses',
    '6m': 'Últimos 6 meses',
    '12m': 'Últimos 12 meses',
    'ano': 'Ano inteiro',
}
MESES_ABREVIADOS = ['', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
CORES_CATEGORIA = [
    ('#0d6efd', False), ('#20c997', True), ('#6f42c1', False), ('#fd7e14', True),
    ('#0dcaf0', True), ('#d63384', False), ('#ffc107', True), ('#6610f2', False),
]
COR_SEM_CATEGORIA = ('#adb5bd', True)
DIAS_PARADO = 90
DIAS_RITMO_DE_SAIDA = 90
ORDENACOES = {
    'lucro': lambda linha: linha.lucro,
    'receita': lambda linha: linha.receita_liquida,
    'quantidade': lambda linha: linha.quantidade_liquida,
    'vendas': lambda linha: linha.qtd_vendas,
    'margem': lambda linha: linha.margem if linha.margem is not None else Decimal('-999999'),
    'custo': lambda linha: linha.custo_liquido,
}


def _margem(lucro, receita):
    if receita <= 0:
        return None
    return (lucro / receita * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


def cor_da_categoria(categoria_id):
    if not categoria_id:
        return COR_SEM_CATEGORIA
    return CORES_CATEGORIA[(categoria_id - 1) % len(CORES_CATEGORIA)]


def _somar_meses(ano, mes, meses):
    indice = ano * 12 + (mes - 1) + meses
    return indice // 12, indice % 12 + 1


def periodo_do_relatorio(periodo, mes, ano):
    if periodo == 'ano':
        return date(ano, 1, 1), date(ano, 12, 31), str(ano)
    meses = {'3m': 3, '6m': 6, '12m': 12}.get(periodo, 1)
    ano_inicio, mes_inicio = _somar_meses(ano, mes, -(meses - 1))
    de = date(ano_inicio, mes_inicio, 1)
    ate = date(ano, mes, calendar.monthrange(ano, mes)[1])
    if meses == 1:
        return de, ate, f'{MESES_ABREVIADOS[mes]}/{ano}'
    return de, ate, f'{MESES_ABREVIADOS[mes_inicio]}/{ano_inicio} a {MESES_ABREVIADOS[mes]}/{ano}'


def navegar_periodo(periodo, mes, ano, passo):
    if periodo == 'ano':
        return mes, ano + passo
    novo_ano, novo_mes = _somar_meses(ano, mes, passo)
    return novo_mes, novo_ano


def ratear(valor, bases):
    total = sum(bases, ZERO)
    if not valor or total <= 0:
        return [ZERO for _ in bases]
    brutos = [valor * base / total for base in bases]
    partes = [bruto.quantize(CENTAVO, rounding=ROUND_HALF_UP) for bruto in brutos]
    sobra = valor - sum(partes, ZERO)
    if sobra and partes:
        maior = max(range(len(bases)), key=lambda indice: bases[indice])
        partes[maior] += sobra
    return partes


@dataclass
class Ocorrencia:
    data: object
    origem: str
    documento: object
    quantidade: Decimal
    preco_unitario: Decimal = ZERO
    receita: Decimal = ZERO
    desconto: Decimal = ZERO
    custo: Decimal = ZERO
    devolucao: bool = False
    condicao: str = ''

    @property
    def lucro(self):
        return self.receita - self.custo

    @property
    def rotulo_documento(self):
        prefixo = 'OS' if self.origem == 'os' else 'V'
        return f'{prefixo}-{self.documento.numero}'


@dataclass
class LinhaProduto:
    produto: object
    quantidade: Decimal = ZERO
    quantidade_devolvida: Decimal = ZERO
    receita_bruta: Decimal = ZERO
    desconto: Decimal = ZERO
    abatido: Decimal = ZERO
    devolvido: Decimal = ZERO
    custo: Decimal = ZERO
    custo_recuperado: Decimal = ZERO
    quantidade_os: Decimal = ZERO
    quantidade_balcao: Decimal = ZERO
    receita_os: Decimal = ZERO
    receita_balcao: Decimal = ZERO
    documentos: set = field(default_factory=set)
    qtd_custo_estimado: int = 0
    qtd_abaixo_do_custo: int = 0
    participacao: Decimal | None = None
    ocorrencias: list = field(default_factory=list)

    @property
    def qtd_vendas(self):
        return len(self.documentos)

    @property
    def receita(self):
        return self.receita_bruta - self.desconto - self.abatido

    @property
    def quantidade_liquida(self):
        return self.quantidade - self.quantidade_devolvida

    @property
    def receita_liquida(self):
        return self.receita - self.devolvido

    @property
    def custo_liquido(self):
        return self.custo - self.custo_recuperado

    @property
    def lucro(self):
        return self.receita_liquida - self.custo_liquido

    @property
    def margem(self):
        return _margem(self.lucro, self.receita_liquida)

    @property
    def custo_estimado(self):
        return self.qtd_custo_estimado > 0

    @property
    def desconto_total(self):
        return self.desconto + self.abatido

    @property
    def preco_medio(self):
        if self.quantidade <= 0:
            return None
        return (self.receita / self.quantidade).quantize(CENTAVO, rounding=ROUND_HALF_UP)

    @property
    def abaixo_da_tabela(self):
        tabela = self.produto.preco_venda
        if self.preco_medio is None or tabela <= 0 or self.preco_medio >= tabela:
            return None
        return ((1 - self.preco_medio / tabela) * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)

    @property
    def cor_categoria(self):
        return cor_da_categoria(self.produto.categoria_id)[0]


@dataclass
class RelatorioProdutos:
    de: object
    ate: object
    linhas_por_produto: dict = field(default_factory=dict)

    def linha(self, produto):
        if produto.pk not in self.linhas_por_produto:
            self.linhas_por_produto[produto.pk] = LinhaProduto(produto=produto)
        return self.linhas_por_produto[produto.pk]

    def linhas(self, ordem='lucro'):
        chave = ORDENACOES.get(ordem, ORDENACOES['lucro'])
        por_nome = sorted(self.linhas_por_produto.values(), key=lambda linha: linha.produto.nome.lower())
        lucro_total = self.lucro
        for linha in por_nome:
            linha.participacao = (
                (linha.lucro / lucro_total * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
                if lucro_total > 0 else None
            )
        return sorted(por_nome, key=chave, reverse=True)

    def _somar(self, atributo):
        return sum((getattr(linha, atributo) for linha in self.linhas_por_produto.values()), ZERO)

    @property
    def qtd_produtos(self):
        return len(self.linhas_por_produto)

    @property
    def qtd_vendas(self):
        return len(set().union(*(linha.documentos for linha in self.linhas_por_produto.values())))

    @property
    def quantidade_liquida(self):
        return self._somar('quantidade_liquida')

    @property
    def receita_bruta(self):
        return self._somar('receita_bruta')

    @property
    def desconto(self):
        return self._somar('desconto')

    @property
    def receita(self):
        return self._somar('receita')

    @property
    def desconto_total(self):
        return self._somar('desconto_total')

    @property
    def devolvido(self):
        return self._somar('devolvido')

    @property
    def receita_liquida(self):
        return self._somar('receita_liquida')

    @property
    def custo(self):
        return self._somar('custo')

    @property
    def custo_recuperado(self):
        return self._somar('custo_recuperado')

    @property
    def custo_liquido(self):
        return self._somar('custo_liquido')

    @property
    def lucro(self):
        return self._somar('lucro')

    @property
    def margem(self):
        return _margem(self.lucro, self.receita_liquida)

    @property
    def receita_os(self):
        return self._somar('receita_os')

    @property
    def receita_balcao(self):
        return self._somar('receita_balcao')

    @property
    def qtd_custo_estimado(self):
        return sum(linha.qtd_custo_estimado for linha in self.linhas_por_produto.values())

    @property
    def qtd_abaixo_do_custo(self):
        return sum(linha.qtd_abaixo_do_custo for linha in self.linhas_por_produto.values())

    def por_categoria(self):
        grupos = defaultdict(lambda: {'receita': ZERO, 'custo': ZERO, 'lucro': ZERO, 'quantidade': ZERO, 'produtos': 0})
        nomes = {}
        for linha in self.linhas_por_produto.values():
            categoria = linha.produto.categoria
            chave = categoria.pk if categoria else None
            nomes[chave] = categoria.nome if categoria else 'Sem categoria'
            grupo = grupos[chave]
            grupo['receita'] += linha.receita_liquida
            grupo['custo'] += linha.custo_liquido
            grupo['lucro'] += linha.lucro
            grupo['quantidade'] += linha.quantidade_liquida
            grupo['produtos'] += 1
        receita_total = sum((grupo['receita'] for grupo in grupos.values() if grupo['receita'] > 0), ZERO)
        resultado = []
        for chave, grupo in grupos.items():
            cor, texto_escuro = cor_da_categoria(chave)
            resultado.append({
                'categoria_id': chave,
                'nome': nomes[chave],
                'margem': _margem(grupo['lucro'], grupo['receita']),
                'percentual': (
                    (grupo['receita'] / receita_total * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
                    if receita_total > 0 and grupo['receita'] > 0 else ZERO
                ),
                'cor': cor,
                'texto_escuro': texto_escuro,
                **grupo,
            })
        return sorted(resultado, key=lambda grupo: grupo['lucro'], reverse=True)


def _filtro_de_produto(prefixo, categoria, busca):
    filtro = Q()
    if categoria:
        filtro &= Q(**{f'{prefixo}categoria_id': categoria})
    if busca:
        filtro &= Q(**{f'{prefixo}nome__icontains': busca}) | Q(**{f'{prefixo}codigo__icontains': busca})
    return filtro


def _produto_no_filtro(produto, categoria, busca, produto_id=None):
    if produto_id and produto.pk != produto_id:
        return False
    if categoria and str(produto.categoria_id) != str(categoria):
        return False
    if busca:
        termo = busca.lower()
        return termo in produto.nome.lower() or termo in produto.codigo.lower()
    return True


def _somar_os(relatorio, de, ate, categoria, busca, produto_id):
    from financeiro.models import Lancamento
    from ordens_servico.models import ItemOSPeca

    pagas = dict(
        Lancamento.objects.filter(
            tipo='receita', status='pago', data_pagamento__range=(de, ate), ordem_servico__isnull=False,
        ).exclude(ordem_servico__status='cancelada').values_list('ordem_servico_id', 'data_pagamento')
    )
    if not pagas:
        return
    itens_por_os = defaultdict(list)
    for item in (
        ItemOSPeca.objects.filter(ordem_servico_id__in=pagas)
        .select_related('ordem_servico', 'produto__categoria')
        .prefetch_related('devolucoes')
        .order_by('pk')
    ):
        itens_por_os[item.ordem_servico_id].append(item)

    for itens in itens_por_os.values():
        ordem = itens[0].ordem_servico
        descontos = ratear(ordem.desconto_valor, [ordem.subtotal_servicos] + [item.total for item in itens])[1:]
        for item, desconto in zip(itens, descontos):
            if not _produto_no_filtro(item.produto, categoria, busca, produto_id):
                continue
            antes = [devolucao for devolucao in item.devolucoes.all() if devolucao.antes_do_pagamento]
            quantidade = item.quantidade - sum((devolucao.quantidade for devolucao in antes), ZERO)
            abatido = sum((devolucao.valor for devolucao in antes), ZERO)
            linha = relatorio.linha(item.produto)
            linha.quantidade += quantidade
            linha.quantidade_os += quantidade
            linha.receita_bruta += item.total
            linha.desconto += desconto
            linha.abatido += abatido
            linha.receita_os += item.total - desconto - abatido
            linha.custo += item.custo_total
            linha.documentos.add(('os', ordem.pk))
            linha.qtd_custo_estimado += item.custo_estimado or item.custo_unitario is None
            linha.qtd_abaixo_do_custo += item.abaixo_do_custo
            linha.ocorrencias.append(Ocorrencia(
                data=pagas[ordem.pk], origem='os', documento=ordem, quantidade=quantidade,
                preco_unitario=item.preco_unitario, receita=item.total - desconto - abatido,
                desconto=desconto + abatido, custo=item.custo_total,
            ))


def _somar_balcao(relatorio, de, ate, categoria, busca, produto_id):
    from financeiro.models import Lancamento
    from vendas.models import ItemVenda

    pagas = dict(
        Lancamento.objects.filter(
            tipo='receita', status='pago', data_pagamento__range=(de, ate),
            venda_balcao__isnull=False, venda_balcao__status='finalizada',
        ).values_list('venda_balcao_id', 'data_pagamento')
    )
    if not pagas:
        return
    itens_por_venda = defaultdict(list)
    for item in (
        ItemVenda.objects.filter(venda_id__in=pagas)
        .select_related('venda', 'produto__categoria')
        .order_by('pk')
    ):
        itens_por_venda[item.venda_id].append(item)

    for itens in itens_por_venda.values():
        venda = itens[0].venda
        descontos = ratear(venda.desconto_valor, [item.total for item in itens])
        for item, desconto in zip(itens, descontos):
            if not _produto_no_filtro(item.produto, categoria, busca, produto_id):
                continue
            linha = relatorio.linha(item.produto)
            linha.quantidade += item.quantidade
            linha.quantidade_balcao += item.quantidade
            linha.receita_bruta += item.total
            linha.desconto += desconto
            linha.receita_balcao += item.total - desconto
            linha.custo += item.custo_total
            linha.documentos.add(('balcao', venda.pk))
            linha.qtd_abaixo_do_custo += item.abaixo_do_custo
            linha.ocorrencias.append(Ocorrencia(
                data=pagas[venda.pk], origem='balcao', documento=venda, quantidade=item.quantidade,
                preco_unitario=item.preco_unitario, receita=item.total - desconto,
                desconto=desconto, custo=item.custo_total,
            ))


def _somar_devolucoes(relatorio, de, ate, origem, categoria, busca, produto_id):
    from devolucoes.models import DevolucaoPeca

    devolucoes = DevolucaoPeca.objects.filter(antes_do_pagamento=False, data__date__range=(de, ate))
    if origem == 'os':
        devolucoes = devolucoes.filter(item_os__isnull=False)
    elif origem == 'balcao':
        devolucoes = devolucoes.filter(item_venda__isnull=False)
    if produto_id:
        devolucoes = devolucoes.filter(Q(item_os__produto_id=produto_id) | Q(item_venda__produto_id=produto_id))
    devolucoes = devolucoes.filter(
        _filtro_de_produto('item_os__produto__', categoria, busca)
        | _filtro_de_produto('item_venda__produto__', categoria, busca)
    ).select_related(
        'item_os__produto__categoria', 'item_os__ordem_servico',
        'item_venda__produto__categoria', 'item_venda__venda',
    ).order_by('data', 'pk')

    for devolucao in devolucoes:
        item = devolucao.item_os or devolucao.item_venda
        linha = relatorio.linha(item.produto)
        recuperado = devolucao.custo_total if devolucao.condicao == 'boa' else ZERO
        linha.quantidade_devolvida += devolucao.quantidade
        linha.devolvido += devolucao.valor
        linha.custo_recuperado += recuperado
        linha.ocorrencias.append(Ocorrencia(
            data=timezone.localdate(devolucao.data), origem='os' if devolucao.item_os_id else 'balcao',
            documento=item.documento, quantidade=-devolucao.quantidade, receita=-devolucao.valor,
            custo=-recuperado, devolucao=True, condicao=devolucao.condicao,
        ))


def calcular_produtos(de, ate, origem='', categoria=None, busca='', produto_id=None):
    busca = (busca or '').strip()
    relatorio = RelatorioProdutos(de=de, ate=ate)
    if origem in ('', 'os'):
        _somar_os(relatorio, de, ate, categoria, busca, produto_id)
    if origem in ('', 'balcao'):
        _somar_balcao(relatorio, de, ate, categoria, busca, produto_id)
    _somar_devolucoes(relatorio, de, ate, origem, categoria, busca, produto_id)
    for linha in relatorio.linhas_por_produto.values():
        linha.ocorrencias.sort(key=lambda ocorrencia: (ocorrencia.data, ocorrencia.devolucao))
    return relatorio


@dataclass
class LinhaEstoque:
    produto: object
    saida_no_ritmo: Decimal = ZERO
    ultima_venda: object = None

    @property
    def valor(self):
        return self.produto.valor_estoque

    @property
    def vende(self):
        return self.saida_no_ritmo > 0

    @property
    def dias_de_cobertura(self):
        if not self.vende:
            return None
        if self.produto.estoque_atual <= 0:
            return 0
        return int(self.produto.estoque_atual / (self.saida_no_ritmo / DIAS_RITMO_DE_SAIDA))

    @property
    def dias_sem_vender(self):
        referencia = self.ultima_venda or self.produto.criado_em
        return (timezone.now() - referencia).days


@dataclass
class SituacaoEstoque:
    linhas: list = field(default_factory=list)

    @property
    def valor_total(self):
        return sum((linha.valor for linha in self.linhas if linha.valor > 0), ZERO)

    @cached_property
    def parados(self):
        return sorted(
            (
                linha for linha in self.linhas
                if linha.produto.estoque_atual > 0 and linha.dias_sem_vender >= DIAS_PARADO
            ),
            key=lambda linha: (-linha.valor, linha.produto.nome.lower()),
        )

    @property
    def valor_parado(self):
        return sum((linha.valor for linha in self.parados), ZERO)

    @cached_property
    def pode_faltar(self):
        return sorted(
            (linha for linha in self.linhas if linha.vende and linha.produto.abaixo_minimo),
            key=lambda linha: (linha.dias_de_cobertura, linha.produto.nome.lower()),
        )


def calcular_situacao_estoque(categoria=None, busca='', produto_id=None):
    from estoque.models import MovimentacaoEstoque, Produto

    busca = (busca or '').strip()
    if produto_id:
        produtos = Produto.objects.filter(pk=produto_id)
    else:
        produtos = Produto.objects.filter(ativo=True).filter(_filtro_de_produto('', categoria, busca))
    produtos = produtos.select_related('categoria')
    de_documento = Q(ordem_servico__isnull=False) | Q(venda_balcao__isnull=False)
    desde = timezone.now() - timedelta(days=DIAS_RITMO_DE_SAIDA)
    movimentos = {
        linha['produto']: linha
        for linha in MovimentacaoEstoque.objects.filter(de_documento, produto__in=produtos)
        .values('produto')
        .annotate(
            ultima_venda=Max('data', filter=Q(tipo='saida')),
            saidas=Sum('quantidade', filter=Q(tipo='saida', data__gte=desde)),
            voltas=Sum('quantidade', filter=Q(tipo='devolucao', data__gte=desde)),
        )
    }
    situacao = SituacaoEstoque()
    for produto in produtos:
        movimento = movimentos.get(produto.pk, {})
        situacao.linhas.append(LinhaEstoque(
            produto=produto,
            saida_no_ritmo=max((movimento.get('saidas') or ZERO) - (movimento.get('voltas') or ZERO), ZERO),
            ultima_venda=movimento.get('ultima_venda'),
        ))
    return situacao
