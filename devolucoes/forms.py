from decimal import Decimal

from django import forms
from django.db.models import Q

from estoque.models import Fornecedor
from financeiro.models import FormaPagamento

from .models import DevolucaoFornecedor, DevolucaoPeca


class DevolucaoForm(forms.Form):
    quantidade = forms.DecimalField(label='Quantidade', max_digits=10, decimal_places=3, min_value=Decimal('0.001'))
    condicao = forms.ChoiceField(label='Condição da peça', choices=DevolucaoPeca.CONDICAO_CHOICES)
    valor = forms.DecimalField(
        label='Valor devolvido', max_digits=10, decimal_places=2, min_value=Decimal('0'), required=False,
    )
    forma_pagamento = forms.ModelChoiceField(
        label='Forma do reembolso', queryset=FormaPagamento.objects.filter(ativo=True), required=False,
    )
    motivo = forms.CharField(label='Motivo', max_length=500)


class EnvioFornecedorForm(forms.Form):
    fornecedor = forms.ModelChoiceField(
        label='Fornecedor', queryset=Fornecedor.objects.none(), empty_label='— Selecione —',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    quantidade = forms.DecimalField(
        label='Quantidade', max_digits=10, decimal_places=3, min_value=Decimal('0.001'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.001'}),
    )
    nota_fiscal = forms.CharField(
        label='NF de devolução', max_length=50, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional'}),
    )
    motivo = forms.CharField(
        label='Observação / motivo', max_length=500,
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
    )

    def __init__(self, *args, em_garantia=False, **kwargs):
        super().__init__(*args, **kwargs)
        sugerido = self.initial.get('fornecedor')
        self.fields['fornecedor'].queryset = Fornecedor.objects.filter(
            Q(ativo=True) | Q(pk=sugerido.pk if sugerido else None)
        )
        if em_garantia:
            del self.fields['quantidade']


class DesfechoFornecedorForm(forms.Form):
    desfecho = forms.ChoiceField(label='Como foi resolvido', choices=DevolucaoFornecedor.DESFECHO_CHOICES)
    valor = forms.DecimalField(
        label='Valor ressarcido', max_digits=10, decimal_places=2, min_value=Decimal('0'), required=False,
    )
    forma_pagamento = forms.ModelChoiceField(
        label='Forma do recebimento', queryset=FormaPagamento.objects.filter(ativo=True), required=False,
    )
    voltou_ao_estoque = forms.BooleanField(label='A peça voltou ao estoque', required=False)
    observacao = forms.CharField(label='Observação', max_length=500)
