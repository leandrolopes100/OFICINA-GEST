from django.contrib import messages
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect
from django.utils.functional import cached_property
from django.views import View
from django.views.generic import FormView, ListView

from core.mixins import RoleRequiredMixin
from core.utils import periodo_do_request
from estoque.models import Fornecedor, MovimentacaoEstoque
from financeiro.models import FormaPagamento

from .forms import DesfechoFornecedorForm, EnvioFornecedorForm
from .itens import PERFIS_QUE_DEVOLVEM
from .models import DevolucaoFornecedor, DevolucaoInvalida, DevolucaoPeca


class DevolucaoFornecedorListView(RoleRequiredMixin, ListView):
    allowed_roles = PERFIS_QUE_DEVOLVEM
    template_name = 'devolucoes/fornecedor_lista.html'
    context_object_name = 'devolucoes'
    paginate_by = 20

    def get_queryset(self):
        qs = DevolucaoFornecedor.objects.select_related(
            'produto', 'fornecedor', 'usuario', 'resolvida_por', 'retorno',
            'devolucao_cliente__item_os__ordem_servico', 'devolucao_cliente__item_venda__venda',
        )
        busca = self.request.GET.get('q', '').strip()
        situacao = self.request.GET.get('situacao', '')
        fornecedor = self.request.GET.get('fornecedor', '')
        de, ate = periodo_do_request(self.request)
        if busca:
            qs = qs.filter(
                Q(produto__nome__icontains=busca)
                | Q(produto__codigo__icontains=busca)
                | Q(nota_fiscal__icontains=busca)
            )
        if situacao in dict(DevolucaoFornecedor.SITUACAO_CHOICES):
            qs = qs.filter(situacao=situacao)
        if fornecedor.isdecimal() and len(fornecedor) <= 9:
            qs = qs.filter(fornecedor_id=fornecedor)
        if de:
            qs = qs.filter(data__date__gte=de)
        if ate:
            qs = qs.filter(data__date__lte=ate)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        de, ate = periodo_do_request(self.request)
        ctx['busca'] = self.request.GET.get('q', '')
        ctx['situacao_atual'] = self.request.GET.get('situacao', '')
        ctx['situacao_choices'] = DevolucaoFornecedor.SITUACAO_CHOICES
        ctx['desfecho_choices'] = DevolucaoFornecedor.DESFECHO_CHOICES
        ctx['fornecedores'] = Fornecedor.objects.all()
        ctx['fornecedor_filtro'] = self.request.GET.get('fornecedor', '')
        ctx['data_de'] = de.isoformat() if de else ''
        ctx['data_ate'] = ate.isoformat() if ate else ''
        ctx['formas_pagamento'] = FormaPagamento.objects.filter(ativo=True)
        aguardando = Q(situacao='aguardando')
        credito = Q(situacao='credito', credito_usado_em__isnull=True)
        ctx['resumo'] = DevolucaoFornecedor.objects.aggregate(
            qtd_aguardando=Count('pk', filter=aguardando),
            valor_aguardando=Sum('custo_total', filter=aguardando),
            qtd_credito=Count('pk', filter=credito),
            valor_credito=Sum('valor_ressarcido', filter=credito),
        )
        return ctx


class EnviarAoFornecedorView(RoleRequiredMixin, FormView):
    allowed_roles = PERFIS_QUE_DEVOLVEM
    form_class = EnvioFornecedorForm
    template_name = 'devolucoes/fornecedor_form.html'

    def form_valid(self, form):
        try:
            self.registrar(form.cleaned_data)
        except DevolucaoInvalida as erro:
            form.add_error(None, str(erro))
            return self.form_invalid(form)
        messages.success(self.request, 'Devolução registrada. Quando o fornecedor responder, clique em Resolver.')
        return redirect('devolucoes:fornecedor_lista')


class DevolverCompraView(EnviarAoFornecedorView):
    @cached_property
    def compra(self):
        return get_object_or_404(
            MovimentacaoEstoque.objects.select_related('produto__fornecedor', 'fornecedor'),
            pk=self.kwargs['pk'], tipo='entrada',
        )

    def get_initial(self):
        return {'fornecedor': self.compra.fornecedor_exibido}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['compra'] = self.compra
        ctx['produto'] = self.compra.produto
        ctx['disponivel'] = DevolucaoFornecedor.quantidade_devolvivel(self.compra)
        return ctx

    def registrar(self, dados):
        DevolucaoFornecedor.registrar_da_compra(compra=self.compra, usuario=self.request.user, **dados)


class EnviarGarantiaView(EnviarAoFornecedorView):
    @cached_property
    def devolucao(self):
        return get_object_or_404(DevolucaoPeca, pk=self.kwargs['pk'])

    def get_initial(self):
        return {'fornecedor': self.devolucao.item.produto.fornecedor, 'motivo': self.devolucao.motivo}

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), 'em_garantia': True}

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['garantia'] = self.devolucao
        ctx['produto'] = self.devolucao.item.produto
        return ctx

    def registrar(self, dados):
        DevolucaoFornecedor.registrar_garantia(
            devolucao_cliente=self.devolucao, usuario=self.request.user, **dados,
        )


class ResolverDevolucaoView(RoleRequiredMixin, View):
    allowed_roles = PERFIS_QUE_DEVOLVEM

    def post(self, request, pk):
        devolucao = get_object_or_404(DevolucaoFornecedor, pk=pk)
        form = DesfechoFornecedorForm(request.POST)
        if not form.is_valid():
            for campo, erros in form.errors.items():
                messages.error(request, f'{form.fields[campo].label}: {erros[0]}')
            return redirect('devolucoes:fornecedor_lista')
        try:
            devolucao = devolucao.resolver(usuario=request.user, **form.cleaned_data)
        except DevolucaoInvalida as erro:
            messages.error(request, str(erro))
        else:
            messages.success(request, f'{devolucao}: {devolucao.get_situacao_display().lower()}.')
        return redirect('devolucoes:fornecedor_lista')


class UsarCreditoView(RoleRequiredMixin, View):
    allowed_roles = PERFIS_QUE_DEVOLVEM

    def post(self, request, pk):
        devolucao = get_object_or_404(DevolucaoFornecedor, pk=pk)
        if devolucao.usar_credito():
            messages.success(request, f'Crédito com {devolucao.fornecedor} marcado como usado.')
        else:
            messages.error(request, 'Este crédito não está disponível.')
        return redirect('devolucoes:fornecedor_lista')
