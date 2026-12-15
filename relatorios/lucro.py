from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Exists, OuterRef, Sum
from django.utils import timezone

from core.templatetags.oficina_tags import currency

CATEGORIA_COMPRA_DE_PECAS = 'fornecedor'
CATEGORIA_DEVOLUCAO = 'devolucao'
CATEGORIA_RESSARCIMENTO = 'ressarcimento'
STATUS_OS_A_RECEBER = ('concluida', 'entregue')
ZERO = Decimal('0')


def _margem(lucro, receita):
    if receita <= 0:
        return None
    return (lucro / receita * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)


@dataclass
class LinhaOS:
    ordem: object
    data_pagamento: object
    recebido: Decimal
    custo_pecas: Decimal
    taxa: Decimal
    custo_estimado: bool
    abaixo_do_custo: bool

    @property
    def lucro(self):
        return self.recebido - self.custo_pecas - self.taxa

    @property
    def margem(self):
        return _margem(self.lucro, self.recebido)


ORIGENS = {
    'os': 'Ordens de serviço',
    'balcao': 'Vendas balcão',
    'avulsa': 'Receitas avulsas',
    'devolucao': 'Devoluções de clientes',
    'fornecedor': 'Devoluções a fornecedor',
}


@dataclass
class ItemDoDia:
    data: object
    origem: str
    objeto: object
    recebido: Decimal = ZERO
    custo: Decimal = ZERO
    taxa: Decimal = ZERO
    lancamento: object = None
    sem_custo: bool = False
    custo_estimado: bool = False
    abaixo_do_custo: bool = False

    @property
    def lucro(self):
        return self.recebido - self.custo - self.taxa

    @property
    def nome_origem(self):
        return ORIGENS[self.origem]

    @property
    def eh_devolucao_de_peca(self):
        return self.origem == 'devolucao' and self.objeto is not self.lancamento

    @property
    def titulo(self):
        if self.origem in ('os', 'balcao'):
            return str(self.objeto)
        if self.eh_devolucao_de_peca:
            return f'{self.objeto} ({self.objeto.item.documento})'
        if self.origem == 'fornecedor':
            return f'Devolução a fornecedor: {self.objeto}'
        return self.objeto.descricao

    @property
    def detalhe(self):
        if self.origem == 'os':
            return f'{self.objeto.cliente.nome} · {self.objeto.veiculo.placa}'
        if self.origem == 'balcao':
            return self.objeto.comprador
        if self.origem == 'avulsa':
            return self.objeto.get_categoria_display()
        if self.eh_devolucao_de_peca:
            partes = []
            if self.lancamento is not None:
                partes.append(f'reembolso {currency(-self.recebido)}')
            if self.custo:
                partes.append(f'peça voltou ao estoque (custo {currency(-self.custo)})')
            else:
                partes.append('peça com defeito, não voltou ao estoque')
            return ' · '.join(partes)
        if self.origem == 'fornecedor':
            return self.objeto.get_situacao_display()
        return 'Reembolso a cliente'

    @property
    def observacoes(self):
        avisos = []
        if self.sem_custo:
            avisos.append('sem custo de peça')
        if self.custo_estimado:
            avisos.append('custo estimado')
        if self.abaixo_do_custo:
            avisos.append('peça abaixo do custo')
        return avisos


@dataclass
class DiaDeLucro:
    data: object
    itens: list
    acumulado: Decimal = ZERO
    barra: Decimal = ZERO

    def _da_origem(self, origem):
        return [item for item in self.itens if item.origem == origem]

    def lucro_da_origem(self, origem):
        return sum((item.lucro for item in self._da_origem(origem)), ZERO)

    def quantidade_da_origem(self, origem):
        return len(self._da_origem(origem))

    def por_origem(self):
        return [
            {
                'origem': origem,
                'nome': nome,
                'quantidade': self.quantidade_da_origem(origem),
                'lucro': self.lucro_da_origem(origem),
            }
            for origem, nome in ORIGENS.items()
            if self.quantidade_da_origem(origem)
        ]

    @property
    def lucro_os(self):
        return self.lucro_da_origem('os')

    @property
    def lucro_balcao(self):
        return self.lucro_da_origem('balcao')

    @property
    def lucro_avulsas(self):
        return self.lucro_da_origem('avulsa')

    @property
    def efeito_devolucoes(self):
        return self.lucro_da_origem('devolucao') + self.lucro_da_origem('fornecedor')

    @property
    def qtd_os(self):
        return self.quantidade_da_origem('os')

    @property
    def qtd_balcao(self):
        return self.quantidade_da_origem('balcao')

    @property
    def qtd_avulsas(self):
        return self.quantidade_da_origem('avulsa')

    @property
    def qtd_devolucoes(self):
        return self.quantidade_da_origem('devolucao') + self.quantidade_da_origem('fornecedor')

    @property
    def recebido(self):
        return sum((item.recebido for item in self.itens if item.recebido > 0), ZERO)

    @property
    def receita_liquida(self):
        return sum((item.recebido for item in self.itens), ZERO)

    @property
    def lucro(self):
        return sum((item.lucro for item in self.itens), ZERO)

    @property
    def margem(self):
        return _margem(self.lucro, self.receita_liquida)

    @property
    def qtd_sem_custo(self):
        return sum(1 for item in self.itens if item.sem_custo)


@dataclass
class LucroDoMes:
    receita_os: Decimal = ZERO
    receita_balcao: Decimal = ZERO
    custo_balcao: Decimal = ZERO
    taxas_balcao: Decimal = ZERO
    qtd_vendas_balcao: int = 0
    qtd_balcao_abaixo_do_custo: int = 0
    receita_sem_os: Decimal = ZERO
    qtd_receitas_sem_os: int = 0
    devolucoes: Decimal = ZERO
    custo_devolvido: Decimal = ZERO
    resultado_fornecedor: Decimal = ZERO
    custo_pecas: Decimal = ZERO
    taxas: Decimal = ZERO
    despesas_por_categoria: list = field(default_factory=list)
    compras_de_pecas: Decimal = ZERO
    linhas: list = field(default_factory=list)
    itens_do_dia: list = field(default_factory=list)
    qtd_a_receber: int = 0
    valor_a_receber: Decimal = ZERO

    @property
    def faturamento(self):
        return self.receita_os + self.receita_balcao + self.receita_sem_os

    @property
    def receita_liquida(self):
        return self.faturamento - self.devolucoes

    @property
    def custo_pecas_liquido(self):
        return self.custo_pecas - self.custo_devolvido - self.resultado_fornecedor

    @property
    def perda_fornecedor(self):
        return max(-self.resultado_fornecedor, ZERO)

    @property
    def lucro_bruto(self):
        return self.receita_liquida - self.custo_pecas_liquido - self.taxas

    @property
    def despesas(self):
        return sum((linha['total'] for linha in self.despesas_por_categoria), ZERO)

    @property
    def lucro_liquido(self):
        return self.lucro_bruto - self.despesas

    @property
    def margem_bruta(self):
        return _margem(self.lucro_bruto, self.receita_liquida)

    @property
    def margem_liquida(self):
        return _margem(self.lucro_liquido, self.receita_liquida)

    @property
    def custo_pecas_os(self):
        return sum((linha.custo_pecas for linha in self.linhas), ZERO)

    @property
    def lucro_balcao(self):
        return self.receita_balcao - self.custo_balcao - self.taxas_balcao

    @property
    def margem_balcao(self):
        return _margem(self.lucro_balcao, self.receita_balcao)

    @property
    def taxas_os(self):
        return sum((linha.taxa for linha in self.linhas), ZERO)

    @property
    def lucro_os(self):
        return sum((linha.lucro for linha in self.linhas), ZERO)

    @property
    def margem_os(self):
        return _margem(self.lucro_os, self.receita_os)

    @property
    def prejuizo(self):
        return self.lucro_liquido < 0

    @property
    def valor_prejuizo(self):
        return -self.lucro_liquido if self.prejuizo else ZERO

    def composicao(self):
        partes = [
            ('Peças', self.custo_pecas_liquido, '#dc3545', False),
            ('Devoluções a clientes', self.devolucoes, '#0dcaf0', True),
            ('Taxas de cartão', self.taxas, '#fd7e14', True),
            ('Despesas da oficina', self.despesas, '#6f42c1', False),
            ('Lucro líquido', max(self.lucro_liquido, ZERO), '#198754', False),
        ]
        base = sum((valor for _, valor, _, _ in partes if valor > 0), ZERO)
        if base <= 0:
            return []
        return [
            {
                'nome': nome,
                'valor': valor,
                'percentual': (valor / base * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP),
                'cor': cor,
                'texto_escuro': texto_escuro,
            }
            for nome, valor, cor, texto_escuro in partes
            if valor > 0
        ]

    @property
    def qtd_custo_estimado(self):
        return sum(1 for linha in self.linhas if linha.custo_estimado)

    @property
    def qtd_abaixo_do_custo(self):
        return sum(1 for linha in self.linhas if linha.abaixo_do_custo)

    def por_dia(self):
        itens_por_data = defaultdict(list)
        ordem_das_origens = list(ORIGENS)
        for item in sorted(self.itens_do_dia, key=lambda item: ordem_das_origens.index(item.origem)):
            itens_por_data[item.data].append(item)
        dias = []
        acumulado = ZERO
        for data in sorted(itens_por_data):
            dia = DiaDeLucro(data=data, itens=itens_por_data[data])
            acumulado += dia.lucro
            dia.acumulado = acumulado
            dias.append(dia)
        maior = max((abs(dia.lucro) for dia in dias), default=ZERO)
        if maior:
            for dia in dias:
                dia.barra = (abs(dia.lucro) / maior * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
        return dias

    @property
    def origens_no_mes(self):
        return {item.origem for item in self.itens_do_dia}

    @property
    def totais_por_origem(self):
        totais = dict.fromkeys(ORIGENS, ZERO)
        for item in self.itens_do_dia:
            totais[item.origem] += item.lucro
        totais['devolucoes'] = totais['devolucao'] + totais['fornecedor']
        return totais

    @property
    def tem_devolucoes_no_mes(self):
        return bool(self.origens_no_mes & {'devolucao', 'fornecedor'})

    def dia(self, data):
        return next((dia for dia in self.por_dia() if dia.data == data), None)


def _somar_devolucoes(resultado, despesas, mes, ano):
    from devolucoes.models import DevolucaoFornecedor, DevolucaoPeca

    devolucoes_do_mes = {
        devolucao.pk: devolucao
        for devolucao in DevolucaoPeca.objects.filter(data__month=mes, data__year=ano, antes_do_pagamento=False)
        .select_related('item_os__ordem_servico', 'item_venda__venda')
        .order_by('data', 'pk')
    }
    por_reembolso = {
        devolucao.lancamento_id: devolucao for devolucao in devolucoes_do_mes.values() if devolucao.lancamento_id
    }
    itens = {}
    for devolucao in devolucoes_do_mes.values():
        recuperado = devolucao.custo_total if devolucao.condicao == 'boa' else ZERO
        resultado.custo_devolvido += recuperado
        itens[devolucao.pk] = ItemDoDia(
            data=timezone.localdate(devolucao.data), origem='devolucao', objeto=devolucao, custo=-recuperado,
        )

    for reembolso in despesas.filter(categoria=CATEGORIA_DEVOLUCAO).order_by('data_pagamento', 'id'):
        resultado.devolucoes += reembolso.valor
        devolucao = por_reembolso.get(reembolso.pk)
        item = itens.get(devolucao.pk) if devolucao else None
        if item is not None and item.data == reembolso.data_pagamento and item.lancamento is None:
            item.recebido = -reembolso.valor
            item.lancamento = reembolso
        else:
            resultado.itens_do_dia.append(ItemDoDia(
                data=reembolso.data_pagamento, origem='devolucao', objeto=reembolso, lancamento=reembolso,
                recebido=-reembolso.valor,
            ))
    resultado.itens_do_dia.extend(itens.values())

    for envio in DevolucaoFornecedor.objects.filter(
        data_desfecho__month=mes, data_desfecho__year=ano,
    ).select_related('produto', 'fornecedor', 'lancamento').order_by('data_desfecho', 'pk'):
        resultado.resultado_fornecedor += envio.efeito_no_lucro
        resultado.itens_do_dia.append(ItemDoDia(
            data=timezone.localdate(envio.data_desfecho), origem='fornecedor', objeto=envio,
            lancamento=envio.lancamento, custo=-envio.efeito_no_lucro,
        ))


def calcular_lucro_do_mes(mes, ano):
    from financeiro.models import Lancamento
    from ordens_servico.models import ItemOSPeca, OrdemServico
    from vendas.models import ItemVenda

    resultado = LucroDoMes()
    pagos_no_mes = Lancamento.objects.filter(
        status='pago', data_pagamento__month=mes, data_pagamento__year=ano,
    )

    receitas_os = list(
        pagos_no_mes.filter(tipo='receita', ordem_servico__isnull=False)
        .select_related('ordem_servico__cliente', 'ordem_servico__veiculo')
        .order_by('data_pagamento', 'id')
    )
    ids_os = {receita.ordem_servico_id for receita in receitas_os}
    itens_por_os = defaultdict(list)
    for item in ItemOSPeca.objects.filter(
        ordem_servico_id__in=ids_os,
    ).select_related('produto').prefetch_related('devolucoes'):
        itens_por_os[item.ordem_servico_id].append(item)

    for receita in receitas_os:
        cancelada = receita.ordem_servico.status == 'cancelada'
        itens = [] if cancelada else itens_por_os[receita.ordem_servico_id]
        linha = LinhaOS(
            ordem=receita.ordem_servico,
            data_pagamento=receita.data_pagamento,
            recebido=receita.valor,
            custo_pecas=sum((item.custo_total for item in itens), ZERO),
            taxa=receita.valor_taxa,
            custo_estimado=any(item.custo_estimado or item.custo_unitario is None for item in itens),
            abaixo_do_custo=any(item.abaixo_do_custo for item in itens),
        )
        resultado.linhas.append(linha)
        resultado.receita_os += linha.recebido
        resultado.custo_pecas += linha.custo_pecas
        resultado.taxas += linha.taxa
        resultado.itens_do_dia.append(ItemDoDia(
            data=linha.data_pagamento, origem='os', objeto=linha.ordem, lancamento=receita,
            recebido=linha.recebido, custo=linha.custo_pecas, taxa=linha.taxa,
            custo_estimado=linha.custo_estimado, abaixo_do_custo=linha.abaixo_do_custo,
        ))

    receitas_balcao = list(
        pagos_no_mes.filter(tipo='receita', venda_balcao__isnull=False)
        .select_related('venda_balcao__cliente')
        .order_by('data_pagamento', 'id')
    )
    ids_vendas = {receita.venda_balcao_id for receita in receitas_balcao if receita.venda_balcao.status == 'finalizada'}
    itens_por_venda = defaultdict(list)
    for item in ItemVenda.objects.filter(venda_id__in=ids_vendas):
        itens_por_venda[item.venda_id].append(item)
    for receita in receitas_balcao:
        itens = itens_por_venda[receita.venda_balcao_id]
        custo = sum((item.custo_total for item in itens), ZERO)
        abaixo_do_custo = any(item.abaixo_do_custo for item in itens)
        resultado.receita_balcao += receita.valor
        resultado.custo_balcao += custo
        resultado.taxas_balcao += receita.valor_taxa
        resultado.qtd_vendas_balcao += 1
        resultado.qtd_balcao_abaixo_do_custo += abaixo_do_custo
        resultado.itens_do_dia.append(ItemDoDia(
            data=receita.data_pagamento, origem='balcao', objeto=receita.venda_balcao, lancamento=receita,
            recebido=receita.valor, custo=custo, taxa=receita.valor_taxa, abaixo_do_custo=abaixo_do_custo,
        ))
    resultado.custo_pecas += resultado.custo_balcao
    resultado.taxas += resultado.taxas_balcao

    sem_os = list(
        pagos_no_mes.filter(tipo='receita', ordem_servico__isnull=True, venda_balcao__isnull=True)
        .exclude(categoria=CATEGORIA_RESSARCIMENTO)
        .order_by('data_pagamento', 'id')
    )
    for receita in sem_os:
        resultado.receita_sem_os += receita.valor
        resultado.taxas += receita.valor_taxa
        resultado.itens_do_dia.append(ItemDoDia(
            data=receita.data_pagamento, origem='avulsa', objeto=receita, lancamento=receita,
            recebido=receita.valor, taxa=receita.valor_taxa, sem_custo=True,
        ))
    resultado.qtd_receitas_sem_os = len(sem_os)

    despesas = pagos_no_mes.filter(tipo='despesa')
    resultado.compras_de_pecas = (
        despesas.filter(categoria=CATEGORIA_COMPRA_DE_PECAS).aggregate(t=Sum('valor'))['t'] or ZERO
    )
    _somar_devolucoes(resultado, despesas, mes, ano)
    nomes = dict(Lancamento.CATEGORIA_CHOICES)
    resultado.despesas_por_categoria = [
        {'categoria': nomes.get(linha['categoria'], linha['categoria']), 'total': linha['total']}
        for linha in despesas.exclude(categoria__in=(CATEGORIA_COMPRA_DE_PECAS, CATEGORIA_DEVOLUCAO))
        .values('categoria').annotate(total=Sum('valor')).order_by('-total')
    ]

    receita_paga = Lancamento.objects.filter(ordem_servico_id=OuterRef('pk'), tipo='receita', status='pago')
    a_receber = OrdemServico.objects.filter(status__in=STATUS_OS_A_RECEBER).exclude(
        Exists(receita_paga)
    ).exclude(abatimento_devolucoes__gt=0, total__lte=0)
    totais_a_receber = a_receber.aggregate(total=Sum('total'))
    resultado.qtd_a_receber = a_receber.count()
    resultado.valor_a_receber = totais_a_receber['total'] or ZERO
    return resultado
