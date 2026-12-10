from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.utils import registrar_historico
from estoque.models import MovimentacaoEstoque
from financeiro.models import Lancamento
from ordens_servico.models import ItemOSPeca, OrdemServico
from vendas.models import ItemVenda, VendaBalcao

from .fornecedor import DevolucaoFornecedor
from .itens import ZERO, dinheiro


class DevolucaoInvalida(Exception):
    pass


class DevolucaoPeca(models.Model):
    CONDICAO_CHOICES = [
        ('boa', 'Peça boa — volta ao estoque'),
        ('defeito', 'Com defeito — não volta ao estoque'),
    ]
    item_os = models.ForeignKey(
        ItemOSPeca, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucoes', verbose_name='Peça da OS',
    )
    item_venda = models.ForeignKey(
        ItemVenda, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucoes', verbose_name='Peça da venda',
    )
    quantidade = models.DecimalField('Quantidade', max_digits=10, decimal_places=3)
    condicao = models.CharField('Condição', max_length=10, choices=CONDICAO_CHOICES)
    valor = models.DecimalField('Valor devolvido', max_digits=10, decimal_places=2)
    custo_total = models.DecimalField('Custo das peças', max_digits=12, decimal_places=2)
    antes_do_pagamento = models.BooleanField('Abatida antes do pagamento', default=False)
    motivo = models.TextField('Motivo')
    lancamento = models.OneToOneField(
        Lancamento, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucao', verbose_name='Reembolso',
    )
    movimentacao = models.OneToOneField(
        MovimentacaoEstoque, on_delete=models.PROTECT, null=True, blank=True,
        related_name='devolucao', verbose_name='Movimentação de estoque',
    )
    usuario = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='devolucoes_registradas', verbose_name='Registrada por',
    )
    data = models.DateTimeField('Data', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Devolução de Peça'
        verbose_name_plural = 'Devoluções de Peças'
        ordering = ['-data', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(item_os__isnull=False, item_venda__isnull=True)
                    | Q(item_os__isnull=True, item_venda__isnull=False)
                ),
                name='devolucao_de_os_ou_venda',
            ),
            models.CheckConstraint(condition=Q(quantidade__gt=0), name='devolucao_quantidade_positiva'),
            models.CheckConstraint(condition=Q(valor__gte=0), name='devolucao_valor_nao_negativo'),
        ]

    def __str__(self):
        return f'Devolução de {float(self.quantidade):g} × {self.item.descricao}'

    @property
    def item(self):
        return self.item_os or self.item_venda

    @property
    def envio_ao_fornecedor(self):
        return next(iter(self.envios_fornecedor.all()), None)

    @property
    def pode_ir_ao_fornecedor(self):
        return self.condicao == 'defeito' and all(
            envio.situacao == 'recusada' for envio in self.envios_fornecedor.all()
        )

    @classmethod
    def registrar(cls, *, item, quantidade, condicao, motivo, usuario, valor=None, forma_pagamento=None):
        motivo = (motivo or '').strip()
        if not motivo:
            raise DevolucaoInvalida('Informe o motivo da devolução.')
        if condicao not in dict(cls.CONDICAO_CHOICES):
            raise DevolucaoInvalida('Informe a condição da peça.')
        if quantidade is None or quantidade <= 0:
            raise DevolucaoInvalida('Informe uma quantidade maior que zero.')

        with transaction.atomic():
            documento = type(item.documento).objects.select_for_update().get(pk=item.documento.pk)
            item = type(item).objects.select_related('produto').get(pk=item.pk)
            de_os = isinstance(documento, OrdemServico)
            vinculo = {'ordem_servico': documento} if de_os else {'venda_balcao': documento}

            if not documento.aceita_devolucao:
                raise DevolucaoInvalida(
                    'Só é possível devolver peça de OS concluída ou entregue.' if de_os
                    else 'Não é possível devolver peça de uma venda cancelada.'
                )
            if quantidade > item.quantidade_disponivel:
                raise DevolucaoInvalida(
                    f'Quantidade maior que a disponível para devolução de "{item.descricao}" '
                    f'({float(item.quantidade_disponivel):g}).'
                )

            recebido = Lancamento.objects.filter(
                tipo='receita', status='pago', **vinculo,
            ).aggregate(t=Sum('valor'))['t']
            pago = recebido is not None
            if not pago and not de_os:
                raise DevolucaoInvalida('A venda está sem recebimento pago no Financeiro. Corrija o lançamento antes.')
            saldo = recebido - cls.total_reembolsado(documento) if pago else documento.total
            maximo = min(item.valor_da_devolucao(quantidade), max(saldo, ZERO))
            valor = maximo if valor is None else dinheiro(valor)
            if valor < 0:
                raise DevolucaoInvalida('O valor devolvido não pode ser negativo.')
            if valor > maximo:
                raise DevolucaoInvalida(
                    f'O valor não pode passar de R$ {_reais(maximo)}: é o máximo para essa quantidade, '
                    'considerando o desconto e o que já foi devolvido.'
                )
            if pago and valor > 0 and forma_pagamento is None:
                raise DevolucaoInvalida('Selecione a forma do reembolso.')

            custo_unitario = item.custo_unitario if item.custo_unitario is not None else item.produto.preco_custo
            referencia = f'{documento} — {item.descricao}'

            movimentacao = None
            if condicao == 'boa':
                movimentacao = MovimentacaoEstoque.objects.create(
                    produto=item.produto, tipo='devolucao', quantidade=quantidade,
                    custo_unitario=custo_unitario, usuario=usuario,
                    observacao=f'Devolução do cliente: {referencia}. Motivo: {motivo}',
                    **vinculo,
                )

            lancamento = None
            if pago and valor > 0:
                hoje = timezone.localdate()
                lancamento = Lancamento.objects.create(
                    tipo='despesa', categoria='devolucao', status='pago',
                    descricao=f'Reembolso de peça: {referencia}'[:300],
                    valor=valor, forma_pagamento=forma_pagamento,
                    data_competencia=hoje, data_vencimento=hoje, data_pagamento=hoje,
                    observacoes=motivo, **vinculo,
                )
            elif valor > 0:
                documento.abatimento_devolucoes += valor
                documento.save(update_fields=['abatimento_devolucoes'])
                documento.recalcular_totais()

            devolucao = cls.objects.create(
                item_os=item if de_os else None,
                item_venda=None if de_os else item,
                quantidade=quantidade, condicao=condicao, valor=valor,
                custo_total=dinheiro(quantidade * custo_unitario),
                antes_do_pagamento=not pago, motivo=motivo,
                lancamento=lancamento, movimentacao=movimentacao, usuario=usuario,
            )

        destino = 'voltou ao estoque' if condicao == 'boa' else 'com defeito, não voltou ao estoque'
        if pago:
            efeito = f'reembolso de R$ {_reais(valor)}' if valor else 'sem reembolso'
        else:
            efeito = f'R$ {_reais(valor)} abatidos do total'
        registrar_historico(
            tipo='outro', usuario=usuario,
            descricao=f'Devolução de {float(quantidade):g} × {item.descricao} ({destino}); {efeito}. Motivo: {motivo}',
            **vinculo,
        )
        return devolucao

    @classmethod
    def do_documento(cls, documento):
        if isinstance(documento, VendaBalcao):
            return cls.objects.filter(item_venda__venda=documento)
        return cls.objects.filter(item_os__ordem_servico=documento)

    @classmethod
    def total_reembolsado(cls, documento):
        return cls.do_documento(documento).filter(
            antes_do_pagamento=False,
        ).aggregate(t=Sum('valor'))['t'] or ZERO

    @classmethod
    def recuperado_do_documento(cls, documento):
        devolucoes = cls.do_documento(documento)
        return cls.custo_recuperado(devolucoes) + DevolucaoFornecedor.total_recuperado(
            DevolucaoFornecedor.objects.filter(devolucao_cliente__in=devolucoes)
        )

    @classmethod
    def custo_recuperado(cls, devolucoes):
        return devolucoes.filter(
            antes_do_pagamento=False, condicao='boa',
        ).aggregate(t=Sum('custo_total'))['t'] or ZERO


def _reais(valor):
    return f'{valor:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
