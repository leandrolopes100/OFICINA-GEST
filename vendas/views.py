from django.contrib import messages
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, ListView, TemplateView

from core.mixins import RoleRequiredMixin
from core.utils import periodo_do_request
from devolucoes.itens import PERFIS_QUE_DEVOLVEM
from devolucoes.models import DevolucaoPeca
from estoque.models import Produto
from financeiro.models import FormaPagamento, Lancamento

from .forms import ItemVendaFormSet, VendaBalcaoForm
from .models import ItemVenda, VendaBalcao, VendaInvalida

PERFIS_DE_VENDA = ['admin', 'recepcionista']


def _catalogo_de_produtos():
    return {
        str(produto.pk): {
            'nome': produto.nome,
            'preco': float(produto.preco_venda),
            'custo': float(produto.preco_custo),
            'estoque': float(produto.estoque_atual),
            'unidade': produto.get_unidade_display(),
        }
        for produto in Produto.objects.filter(ativo=True).only(
            'pk', 'nome', 'preco_venda', 'preco_custo', 'estoque_atual', 'unidade',
        )
    }


class VendaListView(RoleRequiredMixin, ListView):
    allowed_roles = PERFIS_DE_VENDA
    template_name = 'vendas/lista.html'
    context_object_name = 'vendas'
    paginate_by = 20

    def get_queryset(self):
        qs = VendaBalcao.objects.select_related('cliente', 'forma_pagamento', 'vendedor')
        busca = self.request.GET.get('q', '').strip()
        status = self.request.GET.get('status', '')
        de, ate = periodo_do_request(self.request)
        if busca:
            numero = busca.upper().removeprefix('V-').replace('-', '').replace(' ', '')
            filtro = Q(cliente__nome__icontains=busca) | Q(nome_cliente__icontains=busca)
            filtro |= Q(itens__descricao__icontains=busca)
            if numero:
                filtro |= Q(numero__icontains=numero)
            qs = qs.filter(filtro).distinct()
        if status in dict(VendaBalcao.STATUS_CHOICES):
            qs = qs.filter(status=status)
        if de:
            qs = qs.filter(data_venda__date__gte=de)
        if ate:
            qs = qs.filter(data_venda__date__lte=ate)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        de, ate = periodo_do_request(self.request)
        ctx['busca'] = self.request.GET.get('q', '')
        ctx['status_atual'] = self.request.GET.get('status', '')
        ctx['status_choices'] = VendaBalcao.STATUS_CHOICES
        ctx['data_de'] = de.isoformat() if de else ''
        ctx['data_ate'] = ate.isoformat() if ate else ''
        return ctx


class VendaCreateView(RoleRequiredMixin, TemplateView):
    allowed_roles = PERFIS_DE_VENDA
    template_name = 'vendas/form.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.setdefault('form', VendaBalcaoForm())
        ctx.setdefault('formset', ItemVendaFormSet(prefix='item'))
        ctx['produtos_data'] = _catalogo_de_produtos()
        return ctx

    def post(self, request):
        form = VendaBalcaoForm(request.POST)
        formset = ItemVendaFormSet(request.POST, prefix='item')
        if form.is_valid() and formset.is_valid():
            itens = [f.item_da_venda() for f in formset if f.has_changed()]
            dados = form.cleaned_data
            try:
                venda = VendaBalcao.registrar(
                    itens=itens,
                    forma_pagamento=dados['forma_pagamento'],
                    usuario=request.user,
                    cliente=dados['cliente'],
                    nome_cliente=dados['nome_cliente'],
                    desconto=dados['desconto_valor'],
                    desconto_percentual=dados['desconto_percentual'],
                    observacoes=dados['observacoes'],
                )
            except VendaInvalida as erro:
                messages.error(request, str(erro))
            else:
                messages.success(request, f'Venda V-{venda.numero} registrada e paga. Estoque atualizado.')
                abaixo = [item for item in venda.itens.all() if item.abaixo_do_custo]
                if abaixo:
                    messages.warning(
                        request,
                        'Atenção: peça vendida abaixo do custo — '
                        + '; '.join(item.descricao for item in abaixo) + '.',
                    )
                return redirect('vendas:detalhe', pk=venda.pk)
        else:
            for erro in formset.non_form_errors():
                messages.error(request, erro)
        return self.render_to_response(self.get_context_data(form=form, formset=formset))


class VendaDetailView(RoleRequiredMixin, DetailView):
    allowed_roles = PERFIS_DE_VENDA
    template_name = 'vendas/detalhe.html'
    context_object_name = 'venda'

    def get_queryset(self):
        return VendaBalcao.objects.select_related(
            'cliente', 'forma_pagamento', 'vendedor', 'cancelado_por',
        ).prefetch_related(
            Prefetch('itens', queryset=ItemVenda.objects.select_related('produto').prefetch_related('devolucoes')),
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        venda = self.object
        ctx['lancamento'] = Lancamento.objects.filter(venda_balcao=venda, tipo='receita').first()
        ctx['historico_list'] = venda.historico.select_related('usuario')[:15]
        ctx['itens_abaixo_do_custo'] = [item for item in venda.itens.all() if item.abaixo_do_custo]
        ctx['pode_enviar_ao_fornecedor'] = self.request.user.role in PERFIS_QUE_DEVOLVEM
        ctx['devolucoes'] = DevolucaoPeca.do_documento(venda).select_related(
            'item_os', 'item_venda', 'lancamento__forma_pagamento', 'usuario',
        ).prefetch_related('envios_fornecedor')
        ctx['ja_pago'] = True
        ctx['pode_devolver'] = venda.aceita_devolucao and self.request.user.role in PERFIS_QUE_DEVOLVEM
        ctx['formas_pagamento'] = FormaPagamento.objects.filter(ativo=True)
        if self.request.user.role == 'admin':
            ctx['resultado'] = venda.resultado()
        return ctx


class VendaCancelarView(RoleRequiredMixin, View):
    allowed_roles = ['admin']

    def post(self, request, pk):
        venda = get_object_or_404(VendaBalcao, pk=pk)
        try:
            venda.cancelar(usuario=request.user, motivo=request.POST.get('motivo', ''))
        except VendaInvalida as erro:
            messages.error(request, str(erro))
        else:
            messages.success(request, f'Venda V-{venda.numero} cancelada. Peças devolvidas ao estoque.')
        return redirect(reverse('vendas:detalhe', kwargs={'pk': pk}))


class VendaComprovanteView(VendaDetailView):
    template_name = 'vendas/comprovante.html'
