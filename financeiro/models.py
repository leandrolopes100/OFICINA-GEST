from django.db import models


CORES_FORMA_PAGAMENTO = [
    ('#0d6efd', False), ('#20c997', True), ('#6f42c1', False), ('#fd7e14', True),
    ('#0dcaf0', True), ('#d63384', False), ('#ffc107', True), ('#6610f2', False),
]
COR_FORMA_NAO_INFORMADA = ('#adb5bd', True)
ICONES_FORMA_PAGAMENTO = [
    ('pix', 'bi-qr-code'),
    ('créd', 'bi-credit-card'), ('cred', 'bi-credit-card'),
    ('déb', 'bi-credit-card-2-front'), ('deb', 'bi-credit-card-2-front'), ('cart', 'bi-credit-card'),
    ('dinheiro', 'bi-cash'), ('espécie', 'bi-cash'), ('especie', 'bi-cash'),
    ('boleto', 'bi-upc'),
    ('transf', 'bi-bank'), ('ted', 'bi-bank'), ('depós', 'bi-bank'), ('depos', 'bi-bank'),
    ('cheque', 'bi-journal-text'),
]


def aparencia_forma_pagamento(pk, nome):
    if pk is None:
        cor, texto_escuro = COR_FORMA_NAO_INFORMADA
        return {'cor': cor, 'texto_escuro': texto_escuro, 'icone': 'bi-question-circle'}
    cor, texto_escuro = CORES_FORMA_PAGAMENTO[(pk - 1) % len(CORES_FORMA_PAGAMENTO)]
    nome = (nome or '').lower()
    icone = next((icone for trecho, icone in ICONES_FORMA_PAGAMENTO if trecho in nome), 'bi-wallet2')
    return {'cor': cor, 'texto_escuro': texto_escuro, 'icone': icone}


class FormaPagamento(models.Model):
    nome = models.CharField('Nome', max_length=100)
    taxa = models.DecimalField('Taxa (%)', max_digits=5, decimal_places=2, default=0)
    prazo_dias = models.PositiveSmallIntegerField('Prazo (dias)', default=0)
    ativo = models.BooleanField('Ativo', default=True)

    class Meta:
        verbose_name = 'Forma de Pagamento'
        verbose_name_plural = 'Formas de Pagamento'
        ordering = ['nome']

    def __str__(self):
        return self.nome

    @property
    def aparencia(self):
        return aparencia_forma_pagamento(self.pk, self.nome)


class Lancamento(models.Model):
    TIPO_CHOICES = [
        ('receita', 'Receita'),
        ('despesa', 'Despesa'),
    ]
    STATUS_CHOICES = [
        ('pendente', 'Pendente'),
        ('pago', 'Pago / Recebido'),
        ('vencido', 'Vencido'),
        ('cancelado', 'Cancelado'),
    ]
    CATEGORIA_CHOICES = [
        ('servico', 'Serviço'),
        ('venda_peca', 'Venda de Peça'),
        ('fornecedor', 'Fornecedor / Compra'),
        ('devolucao', 'Devolução ao Cliente'),
        ('ressarcimento', 'Ressarcimento de Fornecedor'),
        ('salario', 'Salário'),
        ('aluguel', 'Aluguel'),
        ('utilidades', 'Água / Luz / Internet'),
        ('manutencao', 'Manutenção'),
        ('outros', 'Outros'),
    ]
    tipo = models.CharField('Tipo', max_length=10, choices=TIPO_CHOICES, db_index=True)
    categoria = models.CharField('Categoria', max_length=20, choices=CATEGORIA_CHOICES, default='outros')
    ordem_servico = models.ForeignKey(
        'ordens_servico.OrdemServico', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='lancamentos', verbose_name='Ordem de Serviço'
    )
    venda_balcao = models.ForeignKey(
        'vendas.VendaBalcao', on_delete=models.SET_NULL,
        null=True, blank=True, editable=False,
        related_name='lancamentos', verbose_name='Venda Balcão',
    )
    forma_pagamento = models.ForeignKey(
        FormaPagamento, on_delete=models.SET_NULL,
        null=True, blank=True, verbose_name='Forma de Pagamento'
    )
    descricao = models.CharField('Descrição', max_length=300)
    valor = models.DecimalField('Valor', max_digits=12, decimal_places=2)
    valor_taxa = models.DecimalField('Taxa Cobrada (R$)', max_digits=10, decimal_places=2, default=0)
    data_competencia = models.DateField('Data de Competência', db_index=True)
    data_vencimento = models.DateField('Data de Vencimento', null=True, blank=True)
    data_pagamento = models.DateField('Data de Pagamento', null=True, blank=True, db_index=True)
    status = models.CharField('Status', max_length=10, choices=STATUS_CHOICES, default='pendente', db_index=True)
    observacoes = models.TextField('Observações', blank=True)
    documento = models.CharField('Nº Documento/NF', max_length=50, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Lançamento'
        verbose_name_plural = 'Lançamentos'
        ordering = ['-data_competencia']
        constraints = [
            models.UniqueConstraint(
                fields=['ordem_servico'], condition=models.Q(tipo='receita'), name='uma_receita_por_os',
            ),
        ]
        indexes = [
            models.Index(fields=['tipo', 'status'], name='lancamento_tipo_status_idx'),
            models.Index(fields=['data_pagamento', 'tipo'], name='lancamento_pgto_tipo_idx'),
            models.Index(fields=['data_competencia', 'tipo'], name='lancamento_comp_tipo_idx'),
        ]

    def __str__(self):
        return f'{self.get_tipo_display()} — {self.descricao} — R$ {self.valor}'
