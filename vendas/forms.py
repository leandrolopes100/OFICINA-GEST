from decimal import Decimal

from django import forms
from django.forms import formset_factory

from clientes.models import Cliente
from estoque.models import Produto
from financeiro.models import FormaPagamento

from .models import ItemDaVenda


class VendaBalcaoForm(forms.Form):
    cliente = forms.ModelChoiceField(
        queryset=Cliente.objects.none(), required=False, label='Cliente cadastrado',
        empty_label='— Sem cadastro —',
        widget=forms.Select(attrs={'class': 'form-select', 'id': 'id_cliente'}),
    )
    nome_cliente = forms.CharField(
        max_length=200, required=False, label='Nome do comprador',
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Opcional — quem está comprando'}),
    )
    forma_pagamento = forms.ModelChoiceField(
        queryset=FormaPagamento.objects.none(), label='Forma de pagamento',
        empty_label='— Selecione —',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    desconto = forms.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0'), label='Desconto',
        widget=forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0', 'placeholder': '0,00'}),
    )
    desconto_tipo = forms.ChoiceField(
        choices=[('valor', 'R$'), ('percentual', '%')], initial='valor', required=False,
        widget=forms.Select(attrs={'class': 'form-select', 'aria-label': 'Unidade do desconto'}),
    )
    observacoes = forms.CharField(
        required=False, label='Observações',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['cliente'].queryset = Cliente.objects.filter(ativo=True).order_by('nome')
        self.fields['forma_pagamento'].queryset = FormaPagamento.objects.filter(ativo=True)
        self.fields['forma_pagamento'].label_from_instance = (
            lambda forma: f'{forma.nome} (taxa {forma.taxa}%)' if forma.taxa else forma.nome
        )

    def clean(self):
        dados = super().clean()
        desconto = dados.get('desconto') or Decimal('0')
        dados['desconto_valor'] = Decimal('0')
        dados['desconto_percentual'] = Decimal('0')
        if dados.get('desconto_tipo') == 'percentual':
            if desconto >= 100:
                self.add_error('desconto', 'O desconto percentual precisa ser menor que 100%.')
            dados['desconto_percentual'] = desconto
        else:
            dados['desconto_valor'] = desconto
        return dados


class ItemVendaForm(forms.Form):
    produto = forms.ModelChoiceField(
        queryset=Produto.objects.none(), required=False, empty_label='— selecione a peça —',
        widget=forms.Select(attrs={'class': 'form-select sel-produto'}),
    )
    descricao = forms.CharField(
        max_length=300, required=False,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Descrição da peça'}),
    )
    quantidade = forms.DecimalField(
        max_digits=10, decimal_places=3, initial=Decimal('1'),
        widget=forms.NumberInput(attrs={'class': 'form-control qtd', 'step': '0.001', 'min': '0.001'}),
    )
    preco_unitario = forms.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0'),
        widget=forms.NumberInput(attrs={'class': 'form-control preco', 'step': '0.01', 'min': '0', 'placeholder': '0,00'}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['produto'].queryset = Produto.objects.filter(ativo=True).order_by('nome')

    def has_changed(self):
        return bool(self.data.get(self.add_prefix('produto'), ''))

    def clean_quantidade(self):
        quantidade = self.cleaned_data.get('quantidade')
        if quantidade is None or quantidade <= 0:
            raise forms.ValidationError('Informe uma quantidade maior que zero.')
        return quantidade

    def clean(self):
        dados = super().clean()
        produto = dados.get('produto')
        if not produto:
            raise forms.ValidationError('Selecione a peça.')
        if dados.get('preco_unitario') is None:
            dados['preco_unitario'] = produto.preco_venda
        if not dados.get('descricao'):
            dados['descricao'] = produto.nome
        return dados

    def item_da_venda(self):
        return ItemDaVenda(
            produto=self.cleaned_data['produto'],
            descricao=self.cleaned_data['descricao'],
            quantidade=self.cleaned_data['quantidade'],
            preco_unitario=self.cleaned_data['preco_unitario'],
        )


ItemVendaFormSet = formset_factory(ItemVendaForm, extra=1)
