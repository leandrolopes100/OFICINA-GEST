from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.views import View

from core.mixins import RoleRequiredMixin
from ordens_servico.models import ItemOSPeca
from vendas.models import ItemVenda

from .forms import DevolucaoForm
from .itens import PERFIS_QUE_DEVOLVEM
from .models import DevolucaoInvalida, DevolucaoPeca


class DevolverItemView(RoleRequiredMixin, View):
    allowed_roles = PERFIS_QUE_DEVOLVEM
    model = None
    url_detalhe = ''

    def post(self, request, pk):
        item = get_object_or_404(self.model, pk=pk)
        resposta = redirect(self.url_detalhe, pk=item.documento.pk)
        form = DevolucaoForm(request.POST)
        if not form.is_valid():
            for campo, erros in form.errors.items():
                messages.error(request, f'{form.fields[campo].label}: {erros[0]}')
            return resposta
        try:
            devolucao = DevolucaoPeca.registrar(item=item, usuario=request.user, **form.cleaned_data)
        except DevolucaoInvalida as erro:
            messages.error(request, str(erro))
            return resposta
        partes = ['a peça voltou ao estoque' if devolucao.condicao == 'boa' else 'a peça não voltou ao estoque']
        if devolucao.lancamento_id:
            partes.append('o reembolso foi lançado no Financeiro')
        elif devolucao.antes_do_pagamento and devolucao.valor:
            partes.append('o valor foi abatido do total da OS')
        messages.success(request, f'Devolução registrada: {" e ".join(partes)}.')
        return resposta


class DevolverItemOSView(DevolverItemView):
    model = ItemOSPeca
    url_detalhe = 'ordens_servico:os_detalhe'


class DevolverItemVendaView(DevolverItemView):
    model = ItemVenda
    url_detalhe = 'vendas:detalhe'
