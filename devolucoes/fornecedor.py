from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from estoque.models import Fornecedor, MovimentacaoEstoque, Produto
from financeiro.models import Lancamento

from .itens import ZERO, dinheiro


class DevolucaoFornecedor(models.Model):
    SITUACAO_CHOICES = [
        ('aguardando', 'Aguardando fornecedor'),
        ('dinheiro', 'Dinheiro devolvido'),
        ('credito', 'Crédito na próxima compra'),
        ('troca', 'Peça trocada'),
        ('recusada', 'Recusada ou cancelada'),
    ]
    DESFECHO_CHOICES = SITUACAO_CHOICES[1:]

    compra = models.ForeignKey(
        MovimentacaoEstoque, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucoes_fornecedor', verbose_name='Compra',
    )
    devolucao_cliente = models.ForeignKey(
        'devolucoes.DevolucaoPeca', on_delete=models.PROTECT, null=True, blank=True,
        related_name='envios_fornecedor', verbose_name='Devolução do cliente',
    )
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT, related_name='devolucoes_fornecedor', verbose_name='Peça',
    )
    fornecedor = models.ForeignKey(
        Fornecedor, on_delete=models.PROTECT, related_name='devolucoes', verbose_name='Fornecedor',
    )
    quantidade = models.DecimalField('Quantidade', max_digits=10, decimal_places=3)
    custo_total = models.DecimalField('Custo das peças', max_digits=12, decimal_places=2)
    nota_fiscal = models.CharField('NF de devolução', max_length=50, blank=True)
    motivo = models.TextField('Motivo')
    usuario = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='devolucoes_fornecedor', verbose_name='Registrada por',
    )
    data = models.DateTimeField('Data de envio', auto_now_add=True, db_index=True)
    saida = models.OneToOneField(
        MovimentacaoEstoque, on_delete=models.PROTECT, null=True, blank=True,
        related_name='saida_ao_fornecedor', verbose_name='Saída do estoque',
    )

    situacao = models.CharField(
        'Situação', max_length=12, choices=SITUACAO_CHOICES, default='aguardando', db_index=True,
    )
    valor_ressarcido = models.DecimalField('Valor ressarcido', max_digits=12, decimal_places=2, default=0)
    efeito_no_lucro = models.DecimalField('Efeito no lucro', max_digits=12, decimal_places=2, default=0)
    observacao_desfecho = models.TextField('Observação do desfecho', blank=True)
    data_desfecho = models.DateTimeField('Data do desfecho', null=True, blank=True, db_index=True)
    resolvida_por = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='devolucoes_fornecedor_resolvidas', verbose_name='Resolvida por',
    )
    retorno = models.OneToOneField(
        MovimentacaoEstoque, on_delete=models.PROTECT, null=True, blank=True,
        related_name='retorno_do_fornecedor', verbose_name='Retorno ao estoque',
    )
    lancamento = models.OneToOneField(
        Lancamento, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucao_fornecedor', verbose_name='Recebimento',
    )
    credito_usado_em = models.DateField('Crédito usado em', null=True, blank=True)

    class Meta:
        verbose_name = 'Devolução a Fornecedor'
        verbose_name_plural = 'Devoluções a Fornecedores'
        ordering = ['-data', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(compra__isnull=False, devolucao_cliente__isnull=True)
                    | Q(compra__isnull=True, devolucao_cliente__isnull=False)
                ),
                name='dev_fornecedor_compra_ou_garantia',
            ),
            models.CheckConstraint(condition=Q(quantidade__gt=0), name='dev_fornecedor_quantidade_positiva'),
            models.UniqueConstraint(
                fields=['devolucao_cliente'], condition=~Q(situacao='recusada'),
                name='uma_garantia_ativa_por_devolucao',
            ),
        ]

    def __str__(self):
        return f'{self.produto.nome} — {self.fornecedor}'

    @property
    def em_garantia(self):
        return self.devolucao_cliente_id is not None

    @property
    def credito_disponivel(self):
        return self.situacao == 'credito' and self.credito_usado_em is None

    @classmethod
    def quantidade_devolvivel(cls, compra):
        devolvida = compra.devolucoes_fornecedor.exclude(
            situacao='recusada', retorno__isnull=False,
        ).aggregate(t=Sum('quantidade'))['t'] or ZERO
        return max(min(compra.quantidade - devolvida, compra.produto.estoque_atual), ZERO)

    @classmethod
    def registrar_da_compra(cls, *, compra, fornecedor, quantidade, motivo, usuario, nota_fiscal=''):
        from .models import DevolucaoInvalida

        motivo = _exigir_texto(motivo, 'Informe o motivo da devolução.')
        if quantidade is None or quantidade <= 0:
            raise DevolucaoInvalida('Informe uma quantidade maior que zero.')
        with transaction.atomic():
            compra = MovimentacaoEstoque.objects.select_for_update().get(pk=compra.pk)
            produto = Produto.objects.select_for_update().get(pk=compra.produto_id)
            compra.produto = produto
            if not compra.aceita_devolucao_ao_fornecedor:
                raise DevolucaoInvalida('Só é possível devolver ao fornecedor a partir de uma entrada não estornada.')
            disponivel = cls.quantidade_devolvivel(compra)
            if quantidade > disponivel:
                raise DevolucaoInvalida(
                    f'Quantidade maior que a disponível ({float(disponivel):g}): conta o que sobrou desta compra '
                    'e o que há no estoque.'
                )
            custo_unitario = compra.custo_unitario or produto.preco_custo
            saida = MovimentacaoEstoque.objects.create(
                produto=produto, tipo='saida', quantidade=quantidade, custo_unitario=custo_unitario,
                fornecedor=fornecedor, nota_fiscal=nota_fiscal, usuario=usuario,
                observacao=f'Devolução ao fornecedor {fornecedor}. Motivo: {motivo}',
            )
            return cls.objects.create(
                compra=compra, produto=produto, fornecedor=fornecedor, quantidade=quantidade,
                custo_total=dinheiro(quantidade * custo_unitario), nota_fiscal=nota_fiscal,
                motivo=motivo, usuario=usuario, saida=saida,
            )

    @classmethod
    def registrar_garantia(cls, *, devolucao_cliente, fornecedor, motivo, usuario, nota_fiscal=''):
        from .models import DevolucaoInvalida, DevolucaoPeca

        motivo = _exigir_texto(motivo, 'Informe o motivo da devolução.')
        with transaction.atomic():
            devolucao = DevolucaoPeca.objects.select_for_update().get(pk=devolucao_cliente.pk)
            if not devolucao.pode_ir_ao_fornecedor:
                raise DevolucaoInvalida('Esta peça não está com defeito ou já foi enviada ao fornecedor.')
            return cls.objects.create(
                devolucao_cliente=devolucao, produto=devolucao.item.produto, fornecedor=fornecedor,
                quantidade=devolucao.quantidade, custo_total=devolucao.custo_total,
                nota_fiscal=nota_fiscal, motivo=motivo, usuario=usuario,
            )

    def resolver(self, *, desfecho, observacao, usuario, valor=None, forma_pagamento=None, voltou_ao_estoque=False):
        from .models import DevolucaoInvalida

        observacao = _exigir_texto(observacao, 'Informe a observação do desfecho.')
        if desfecho not in dict(self.DESFECHO_CHOICES):
            raise DevolucaoInvalida('Informe como o fornecedor resolveu.')
        com_valor = desfecho in ('dinheiro', 'credito')
        if com_valor and (valor is None or valor <= 0):
            raise DevolucaoInvalida('Informe o valor ressarcido pelo fornecedor.')
        if desfecho == 'dinheiro' and forma_pagamento is None:
            raise DevolucaoInvalida('Selecione a forma do recebimento.')

        with transaction.atomic():
            devolucao = DevolucaoFornecedor.objects.select_for_update().get(pk=self.pk)
            if devolucao.situacao != 'aguardando':
                raise DevolucaoInvalida('Esta devolução já foi resolvida.')
            recebe_peca = desfecho == 'troca' or (
                desfecho == 'recusada' and voltou_ao_estoque and not devolucao.em_garantia
            )
            recuperado = ZERO
            if com_valor:
                recuperado = devolucao.valor_ressarcido = dinheiro(valor)
            elif recebe_peca:
                recuperado = devolucao.custo_total
                rotulo = 'Troca feita pelo fornecedor' if desfecho == 'troca' else 'Devolução não aceita pelo fornecedor'
                devolucao.retorno = MovimentacaoEstoque.objects.create(
                    produto=devolucao.produto, tipo='devolucao', quantidade=devolucao.quantidade,
                    custo_unitario=dinheiro(devolucao.custo_total / devolucao.quantidade),
                    fornecedor=devolucao.fornecedor, usuario=usuario,
                    observacao=f'{rotulo} {devolucao.fornecedor}. {observacao}',
                )
            if desfecho == 'dinheiro':
                hoje = timezone.localdate()
                devolucao.lancamento = Lancamento.objects.create(
                    tipo='receita', categoria='ressarcimento', status='pago',
                    descricao=f'Ressarcimento de fornecedor: {devolucao}'[:300],
                    valor=devolucao.valor_ressarcido, forma_pagamento=forma_pagamento,
                    data_competencia=hoje, data_vencimento=hoje, data_pagamento=hoje,
                    documento=devolucao.nota_fiscal, observacoes=observacao,
                )
            devolucao.efeito_no_lucro = recuperado - (ZERO if devolucao.em_garantia else devolucao.custo_total)
            devolucao.situacao = desfecho
            devolucao.observacao_desfecho = observacao
            devolucao.data_desfecho = timezone.now()
            devolucao.resolvida_por = usuario
            devolucao.save()
        return devolucao

    def usar_credito(self):
        return bool(DevolucaoFornecedor.objects.filter(
            pk=self.pk, situacao='credito', credito_usado_em__isnull=True,
        ).update(credito_usado_em=timezone.localdate()))

    @classmethod
    def total_recuperado(cls, devolucoes):
        return devolucoes.aggregate(t=Sum('efeito_no_lucro'))['t'] or ZERO


def _exigir_texto(texto, mensagem):
    from .models import DevolucaoInvalida

    texto = (texto or '').strip()
    if not texto:
        raise DevolucaoInvalida(mensagem)
    return texto
