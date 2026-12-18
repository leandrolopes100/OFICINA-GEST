import calendar
from datetime import date, timedelta

from django.core.paginator import Paginator
from django.views import View
from django.views.generic import TemplateView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.db.models import Sum, Count, Q
from decimal import Decimal

from core.mixins import RoleRequiredMixin
from core.utils import parse_mes_ano
from financeiro.models import aparencia_forma_pagamento


class DashboardView(LoginRequiredMixin, TemplateView):
    template_name = 'relatorios/dashboard.html'

    def get_context_data(self, **kwargs):
        from ordens_servico.models import OrdemServico
        from orcamentos.models import Orcamento
        from clientes.models import Cliente
        from estoque.models import Produto
        from financeiro.models import Lancamento
        from django.db.models import F

        ctx = super().get_context_data(**kwargs)
        hoje       = timezone.localdate()
        mes_atual  = hoje.month
        ano_atual  = hoje.year

        ctx['hoje'] = hoje

        ctx['total_clientes'] = Cliente.objects.filter(ativo=True).count()
        ctx['os_abertas'] = OrdemServico.objects.filter(
            status__in=['aberta', 'em_andamento', 'aguardando']
        ).count()
        ctx['orcamentos_pendentes'] = Orcamento.objects.filter(
            status__in=['rascunho', 'enviado']
        ).count()
        ctx['aprovados_cliente_sem_os'] = Orcamento.objects.filter(
            status='aprovado',
            ordem_servico__isnull=True,
            respostas_cliente__decisao='aprovado',
        ).distinct().count()
        ctx['alertas_estoque'] = Produto.objects.filter(
            estoque_atual__lte=F('estoque_minimo'), ativo=True
        ).count()
        # Usa data_pagamento (regime de caixa) — mesmo critério do Relatório de Faturamento
        ctx['faturamento_mes'] = Lancamento.objects.filter(
            tipo='receita', status='pago',
            data_pagamento__month=mes_atual,
            data_pagamento__year=ano_atual,
        ).exclude(categoria='ressarcimento').aggregate(t=Sum('valor'))['t'] or Decimal('0')
        ctx['valor_a_receber'], ctx['qtd_a_receber'] = OrdemServico.total_a_receber()
        if self.request.user.role == 'admin':
            from .lucro import calcular_lucro_do_mes
            lucro_mes = calcular_lucro_do_mes(mes_atual, ano_atual)
            ontem = hoje - timedelta(days=1)
            lucro_de_ontem = lucro_mes if ontem.month == mes_atual else calcular_lucro_do_mes(ontem.month, ontem.year)
            ctx.update({
                'lucro_mes': lucro_mes,
                'lucro_hoje': lucro_mes.dia(hoje),
                'lucro_ontem': lucro_de_ontem.dia(ontem),
                'ontem': ontem,
            })

        ctx['ordens_recentes'] = OrdemServico.objects.select_related(
            'cliente', 'veiculo'
        ).order_by('-data_abertura')[:8]
        ctx['orcamentos_recentes'] = Orcamento.objects.select_related(
            'cliente'
        ).order_by('-data_criacao')[:5]

        prazo_alerta = hoje + timedelta(days=7)
        orcamentos_expirando_qs = Orcamento.objects.filter(
            status__in=['rascunho', 'enviado'],
            data_validade__gte=hoje,
            data_validade__lte=prazo_alerta,
        ).select_related('cliente', 'veiculo').order_by('data_validade')

        ctx['orcamentos_expirando'] = [
            {
                'orc': orc,
                'dias_restantes': (orc.data_validade - hoje).days,
            }
            for orc in orcamentos_expirando_qs
        ]

        return ctx


# [S-01] Endpoint de API financeira protegido por autenticação
@login_required
def dashboard_data_api(request):
    """Retorna dados do gráfico de 6 meses. 12 queries → 1 query."""
    from financeiro.models import Lancamento

    hoje = timezone.localdate()

    meses = []
    for i in range(5, -1, -1):
        m = hoje.month - i
        if m <= 0:
            meses.append((hoje.year - 1, m + 12))
        else:
            meses.append((hoje.year, m))

    inicio    = date(meses[0][0], meses[0][1], 1)
    ultimo_dia = calendar.monthrange(meses[-1][0], meses[-1][1])[1]
    fim       = date(meses[-1][0], meses[-1][1], ultimo_dia)

    rows = (
        Lancamento.objects
        .filter(status='pago', data_pagamento__gte=inicio, data_pagamento__lte=fim)
        .values('data_pagamento__year', 'data_pagamento__month', 'tipo')
        .annotate(t=Sum('valor'))
    )
    lookup = {
        (r['data_pagamento__year'], r['data_pagamento__month'], r['tipo']): float(r['t'])
        for r in rows
    }

    labels, receitas, despesas = [], [], []
    for ano_i, mes_i in meses:
        labels.append(f'{mes_i:02d}/{ano_i}')
        receitas.append(lookup.get((ano_i, mes_i, 'receita'), 0))
        despesas.append(lookup.get((ano_i, mes_i, 'despesa'), 0))

    return JsonResponse({'labels': labels, 'receitas': receitas, 'despesas': despesas})


def recebimentos_por_forma(base_caixa, total_recebido):
    linhas = []
    agrupado = (
        base_caixa.filter(tipo='receita')
        .values('forma_pagamento_id', 'forma_pagamento__nome')
        .annotate(quantidade=Count('id'), valor=Sum('valor'), taxa=Sum('valor_taxa'))
        .order_by('-valor')
    )
    for grupo in agrupado:
        percentual = (grupo['valor'] / total_recebido * 100).quantize(Decimal('0.1')) if total_recebido else Decimal('0')
        linhas.append({
            'forma': grupo['forma_pagamento__nome'],
            'quantidade': grupo['quantidade'],
            'valor': grupo['valor'],
            'taxa': grupo['taxa'],
            'liquido': grupo['valor'] - grupo['taxa'],
            'percentual': percentual,
            **aparencia_forma_pagamento(grupo['forma_pagamento_id'], grupo['forma_pagamento__nome']),
        })
    linhas.sort(key=lambda linha: linha['forma'] is None)
    return linhas


# [S-02] Relatórios financeiros restritos a admin e recepcionista
class RelatorioFaturamentoView(RoleRequiredMixin, TemplateView):
    template_name = 'relatorios/faturamento.html'
    allowed_roles = ['admin', 'recepcionista']
    paginate_by = 20

    def get_context_data(self, **kwargs):
        from financeiro.models import Lancamento
        ctx  = super().get_context_data(**kwargs)
        hoje = timezone.localdate()

        # [C-01] Validação de parâmetros GET
        mes, ano = parse_mes_ano(self.request, hoje)

        tipo_filtro   = self.request.GET.get('tipo',   '')
        status_filtro = self.request.GET.get('status', '')

        # [C-04] KPIs de valores pagos/recebidos usam data_pagamento (regime de caixa)
        # — mesmo critério do Dashboard, evitando divergência entre as duas telas.
        base_caixa = Lancamento.objects.filter(
            data_pagamento__month=mes, data_pagamento__year=ano, status='pago'
        )
        rec_pagas  = base_caixa.filter(tipo='receita').aggregate(t=Sum('valor'))['t'] or Decimal('0')
        desp_pagas = base_caixa.filter(tipo='despesa').aggregate(t=Sum('valor'))['t'] or Decimal('0')
        saldo_realizado = rec_pagas - desp_pagas

        # Pendentes e vencidos usam data_competencia (regime de competência)
        base_comp      = Lancamento.objects.filter(
            data_competencia__month=mes, data_competencia__year=ano
        )
        rec_pendentes  = base_comp.filter(tipo='receita', status__in=['pendente', 'vencido']).aggregate(t=Sum('valor'))['t'] or Decimal('0')
        desp_pendentes = base_comp.filter(tipo='despesa', status__in=['pendente', 'vencido']).aggregate(t=Sum('valor'))['t'] or Decimal('0')

        total_taxas  = base_caixa.filter(tipo='receita').aggregate(t=Sum('valor_taxa'))['t'] or Decimal('0')
        saldo_liquido = saldo_realizado - total_taxas
        por_forma = recebimentos_por_forma(base_caixa, rec_pagas)

        # Tabela: aplica filtros opcionais sobre base de competência
        qs = base_comp.select_related('forma_pagamento', 'ordem_servico')
        if tipo_filtro:
            qs = qs.filter(tipo=tipo_filtro)
        if status_filtro:
            qs = qs.filter(status=status_filtro)
        lancamentos = qs.order_by('-data_competencia', '-id')
        page_obj = Paginator(lancamentos, self.paginate_by).get_page(self.request.GET.get('page'))

        # Gráfico diário — usa data_pagamento (mesmo critério dos KPIs)
        dias_no_mes = calendar.monthrange(ano, mes)[1]
        rec_dia     = {i: 0.0 for i in range(1, dias_no_mes + 1)}
        desp_dia    = {i: 0.0 for i in range(1, dias_no_mes + 1)}
        for row in base_caixa.values('data_pagamento', 'tipo').annotate(t=Sum('valor')):
            dia = row['data_pagamento'].day
            if row['tipo'] == 'receita':
                rec_dia[dia]  += float(row['t'])
            else:
                desp_dia[dia] += float(row['t'])

        # Navegação prev/next
        prev_mes = mes - 1 if mes > 1  else 12
        prev_ano = ano     if mes > 1  else ano - 1
        next_mes = mes + 1 if mes < 12 else 1
        next_ano = ano     if mes < 12 else ano + 1

        nomes_mes = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
                     'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']

        ctx.update({
            'lancamentos':       page_obj.object_list,
            'page_obj':          page_obj,
            'is_paginated':      page_obj.has_other_pages(),
            'rec_pagas':         rec_pagas,
            'rec_pendentes':     rec_pendentes,
            'desp_pagas':        desp_pagas,
            'desp_pendentes':    desp_pendentes,
            'saldo_realizado':   saldo_realizado,
            'total_taxas':       total_taxas,
            'saldo_liquido':     saldo_liquido,
            'recebimentos_por_forma': por_forma,
            'qtd_recebimentos':  sum(linha['quantidade'] for linha in por_forma),
            'liquido_recebido':  rec_pagas - total_taxas,
            'total_receitas':    rec_pagas + rec_pendentes,
            'total_despesas':    desp_pagas + desp_pendentes,
            'saldo':             (rec_pagas + rec_pendentes) - (desp_pagas + desp_pendentes),
            'count_lancamentos': page_obj.paginator.count,
            'chart_labels':      [str(d) for d in range(1, dias_no_mes + 1)],
            'chart_receitas':    [rec_dia[d]  for d in range(1, dias_no_mes + 1)],
            'chart_despesas':    [desp_dia[d] for d in range(1, dias_no_mes + 1)],
            'mes':               mes,
            'ano':               ano,
            'nome_mes':          nomes_mes[mes],
            'tipo_filtro':       tipo_filtro,
            'status_filtro':     status_filtro,
            'prev_mes': prev_mes, 'prev_ano': prev_ano,
            'next_mes': next_mes, 'next_ano': next_ano,
        })
        return ctx


class RelatorioOrcamentosView(RoleRequiredMixin, TemplateView):
    template_name = 'relatorios/orcamentos.html'
    allowed_roles = ['admin', 'recepcionista']

    def get_context_data(self, **kwargs):
        from orcamentos.models import Orcamento
        ctx  = super().get_context_data(**kwargs)
        hoje = timezone.localdate()

        # [C-01] Validação de parâmetros GET
        mes, ano = parse_mes_ano(self.request, hoje)

        orcamentos = Orcamento.objects.filter(
            data_criacao__month=mes, data_criacao__year=ano
        )
        totais = orcamentos.aggregate(
            total=Count('id'),
            aprovados=Count('id', filter=Q(status='aprovado')),
            reprovados=Count('id', filter=Q(status='reprovado')),
            pendentes=Count('id', filter=Q(status__in=['rascunho', 'enviado'])),
        )
        ctx['total']      = totais['total']
        ctx['aprovados']  = totais['aprovados']
        ctx['reprovados'] = totais['reprovados']
        ctx['pendentes']  = totais['pendentes']
        ctx['orcamentos'] = orcamentos.select_related('cliente').order_by('-data_criacao')
        ctx['mes'] = mes
        ctx['ano'] = ano
        return ctx


class RelatorioServicosView(RoleRequiredMixin, TemplateView):
    template_name = 'relatorios/servicos.html'
    allowed_roles = ['admin', 'recepcionista']

    def get_context_data(self, **kwargs):
        from ordens_servico.models import ItemOSServico
        from clientes.models import Cliente
        from django.db.models import Q

        ctx  = super().get_context_data(**kwargs)
        hoje = timezone.localdate()

        # periodo: 'mes' (padrão) | 'ano' | 'todo'
        periodo = self.request.GET.get('periodo', 'mes')
        mes, ano = parse_mes_ano(self.request, hoje)

        if periodo == 'todo':
            filtro_item = Q()
            filtro_os   = Q()
        elif periodo == 'ano':
            filtro_item = Q(ordem_servico__data_abertura__year=ano)
            # Count('ordens_servico') parte do model Cliente — precisa do prefixo do relacionamento
            filtro_os   = Q(ordens_servico__data_abertura__year=ano)
        else:  # 'mes' — padrão
            filtro_item = Q(
                ordem_servico__data_abertura__year=ano,
                ordem_servico__data_abertura__month=mes,
            )
            filtro_os = Q(
                ordens_servico__data_abertura__year=ano,
                ordens_servico__data_abertura__month=mes,
            )

        ctx['servicos_mais_realizados'] = (
            ItemOSServico.objects
            .filter(filtro_item)
            .values('tipo_servico__nome')
            .annotate(total=Count('id'))
            .order_by('-total')[:10]
        )
        ctx['clientes_frequentes'] = (
            Cliente.objects.filter(ativo=True)
            .annotate(total_os=Count('ordens_servico', filter=filtro_os))
            .filter(total_os__gt=0)
            .order_by('-total_os')[:10]
        )

        prev_mes = mes - 1 if mes > 1 else 12
        prev_ano = ano     if mes > 1 else ano - 1
        next_mes = mes + 1 if mes < 12 else 1
        next_ano = ano     if mes < 12 else ano + 1

        nomes_mes = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
                     'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']

        ctx.update({
            'periodo':  periodo,
            'mes':      mes,
            'ano':      ano,
            'nome_mes': nomes_mes[mes],
            'prev_mes': prev_mes, 'prev_ano': prev_ano,
            'next_mes': next_mes, 'next_ano': next_ano,
        })
        return ctx


ORDENACOES_LUCRO = {
    'lucro': (lambda linha: linha.lucro, True),
    'margem': (lambda linha: linha.margem if linha.margem is not None else Decimal('-999999'), False),
    'recebido': (lambda linha: linha.recebido, True),
    'data': (lambda linha: (linha.data_pagamento, linha.ordem.pk), False),
}


NOMES_MES = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
             'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']


class LucroDoMesMixin(RoleRequiredMixin):
    allowed_roles = ['admin']

    def dados_do_lucro(self):
        from .lucro import calcular_lucro_do_mes

        mes, ano = parse_mes_ano(self.request, timezone.localdate())
        ordem = self.request.GET.get('ordem', 'margem')
        if ordem not in ORDENACOES_LUCRO:
            ordem = 'margem'

        lucro = calcular_lucro_do_mes(mes, ano)
        chave, decrescente = ORDENACOES_LUCRO[ordem]
        lucro.linhas.sort(key=chave, reverse=decrescente)
        return {
            'lucro': lucro,
            'composicao': lucro.composicao(),
            'emitido_em': timezone.localtime(),
            'emitido_por': self.request.user.get_full_name() or self.request.user.username,
            'ordem': ordem,
            'mes': mes,
            'ano': ano,
            'nome_mes': NOMES_MES[mes],
        }


def _data_iso(valor):
    try:
        return date.fromisoformat(valor or '')
    except ValueError:
        return None


class RelatorioLucroView(LucroDoMesMixin, TemplateView):
    template_name = 'relatorios/lucro.html'
    paginate_by = 20

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(self.dados_do_lucro())
        mes, ano = ctx['mes'], ctx['ano']
        page_obj = Paginator(ctx['lucro'].linhas, self.paginate_by).get_page(self.request.GET.get('page'))
        ctx.update({
            'dias': ctx['lucro'].por_dia(),
            'dia_aberto': _data_iso(self.request.GET.get('dia')),
            'page_obj': page_obj,
            'is_paginated': page_obj.has_other_pages(),
            'prev_mes': mes - 1 if mes > 1 else 12,
            'prev_ano': ano if mes > 1 else ano - 1,
            'next_mes': mes + 1 if mes < 12 else 1,
            'next_ano': ano if mes < 12 else ano + 1,
        })
        return ctx


class RelatorioLucroExcelView(LucroDoMesMixin, View):
    def get(self, request):
        from .exportar_lucro import gerar_planilha_lucro

        dados = self.dados_do_lucro()
        resposta = HttpResponse(
            gerar_planilha_lucro(dados['lucro'], dados),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        resposta['Content-Disposition'] = (
            f'attachment; filename="lucratividade_{dados["ano"]}-{dados["mes"]:02d}.xlsx"'
        )
        return resposta


class FiltrosProdutosMixin(RoleRequiredMixin):
    allowed_roles = ['admin']

    def filtros_produtos(self):
        from estoque.models import Categoria
        from .produtos import ORDENACOES, PERIODOS, navegar_periodo, periodo_do_relatorio

        parametros = self.request.GET
        mes, ano = parse_mes_ano(self.request, timezone.localdate())
        periodo = parametros.get('periodo', 'mes')
        if periodo not in PERIODOS:
            periodo = 'mes'
        ordem = parametros.get('ordem', 'lucro')
        if ordem not in ORDENACOES:
            ordem = 'lucro'
        origem = parametros.get('origem', '')
        if origem not in ('os', 'balcao'):
            origem = ''
        categorias = list(Categoria.objects.order_by('nome'))
        categoria = parametros.get('categoria', '')
        if categoria not in {str(item.pk) for item in categorias}:
            categoria = ''
        busca = parametros.get('q', '').strip()[:100]
        de, ate, rotulo_periodo = periodo_do_relatorio(periodo, mes, ano)
        prev_mes, prev_ano = navegar_periodo(periodo, mes, ano, -1)
        next_mes, next_ano = navegar_periodo(periodo, mes, ano, 1)
        return {
            'de': de,
            'ate': ate,
            'periodos': PERIODOS,
            'periodo': periodo,
            'rotulo_periodo': rotulo_periodo,
            'ordem': ordem,
            'origem': origem,
            'categorias': categorias,
            'categoria': categoria,
            'nome_categoria': next((item.nome for item in categorias if str(item.pk) == categoria), ''),
            'busca': busca,
            'filtrando': bool(origem or categoria or busca),
            'mes': mes,
            'ano': ano,
            'prev_mes': prev_mes, 'prev_ano': prev_ano,
            'next_mes': next_mes, 'next_ano': next_ano,
            'emitido_em': timezone.localtime(),
            'emitido_por': self.request.user.get_full_name() or self.request.user.username,
        }

    def dados_produtos(self):
        from .produtos import DIAS_PARADO, DIAS_RITMO_DE_SAIDA, calcular_produtos, calcular_situacao_estoque

        filtros = self.filtros_produtos()
        categoria = filtros['categoria'] or None
        relatorio = calcular_produtos(
            filtros['de'], filtros['ate'], origem=filtros['origem'], categoria=categoria, busca=filtros['busca'],
        )
        return {
            **filtros,
            'relatorio': relatorio,
            'linhas': relatorio.linhas(filtros['ordem']),
            'categorias_resumo': relatorio.por_categoria(),
            'estoque': calcular_situacao_estoque(categoria=categoria, busca=filtros['busca']),
            'dias_parado': DIAS_PARADO,
            'dias_ritmo': DIAS_RITMO_DE_SAIDA,
        }


class RelatorioProdutosView(FiltrosProdutosMixin, TemplateView):
    template_name = 'relatorios/produtos.html'
    paginate_by = 25

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(self.dados_produtos())
        imprimir = self.request.GET.get('imprimir') == '1'
        linhas = ctx['linhas']
        page_obj = Paginator(linhas, max(len(linhas), 1) if imprimir else self.paginate_by).get_page(
            1 if imprimir else self.request.GET.get('page'),
        )
        ctx.update({
            'imprimir': imprimir,
            'page_obj': page_obj,
            'is_paginated': page_obj.has_other_pages(),
            'posicao_inicial': page_obj.start_index(),
        })
        return ctx


class RelatorioProdutosExcelView(FiltrosProdutosMixin, View):
    def get(self, request):
        from .exportar_produtos import gerar_planilha_produtos

        dados = self.dados_produtos()
        resposta = HttpResponse(
            gerar_planilha_produtos(dados),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        resposta['Content-Disposition'] = (
            f'attachment; filename="produtos_{dados["de"]:%Y-%m}_a_{dados["ate"]:%Y-%m}.xlsx"'
        )
        return resposta


class RelatorioProdutoDetalheView(FiltrosProdutosMixin, TemplateView):
    template_name = 'relatorios/produto_detalhe.html'

    def get_context_data(self, **kwargs):
        from django.shortcuts import get_object_or_404
        from estoque.models import Produto
        from .produtos import DIAS_RITMO_DE_SAIDA, LinhaProduto, calcular_produtos, calcular_situacao_estoque

        ctx = super().get_context_data(**kwargs)
        produto = get_object_or_404(Produto.objects.select_related('categoria', 'fornecedor'), pk=kwargs['pk'])
        filtros = self.filtros_produtos()
        relatorio = calcular_produtos(filtros['de'], filtros['ate'], origem=filtros['origem'], produto_id=produto.pk)
        ctx.update({
            **filtros,
            'produto': produto,
            'linha': relatorio.linhas_por_produto.get(produto.pk) or LinhaProduto(produto=produto),
            'estoque_linha': calcular_situacao_estoque(produto_id=produto.pk).linhas[0],
            'dias_ritmo': DIAS_RITMO_DE_SAIDA,
        })
        return ctx
