from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone

from devolucoes.itens import ItemDevolvivel
from estoque.models import Produto


class VendaInvalida(Exception):
    pass


class EstoqueInsuficiente(VendaInvalida):
    pass


@dataclass(frozen=True)
class ItemDaVenda:
    produto: Produto
    descricao: str
    quantidade: Decimal
    preco_unitario: Decimal


@dataclass(frozen=True)
class ResultadoVenda:
    receita: Decimal
    custo_pecas: Decimal
    taxa: Decimal
    lucro: Decimal
    margem: Decimal | None
    devolvido: Decimal = Decimal('0')


class VendaBalcao(models.Model):
    STATUS_CHOICES = [
        ('finalizada', 'Finalizada'),
        ('cancelada', 'Cancelada'),
    ]

    numero = models.CharField('Número', max_length=20, unique=True, editable=False)
    cliente = models.ForeignKey(
        'clientes.Cliente', on_delete=models.PROTECT,
        null=True, blank=True, related_name='vendas_balcao', verbose_name='Cliente',
    )
    nome_cliente = models.CharField('Nome do comprador', max_length=200, blank=True)
    forma_pagamento = models.ForeignKey(
        'financeiro.FormaPagamento', on_delete=models.PROTECT,
        related_name='vendas_balcao', verbose_name='Forma de Pagamento',
    )
    subtotal = models.DecimalField('Subtotal', max_digits=10, decimal_places=2, default=0)
    desconto_valor = models.DecimalField('Desconto (R$)', max_digits=10, decimal_places=2, default=0)
    desconto_percentual = models.DecimalField('Desconto (%)', max_digits=5, decimal_places=2, default=0)
    total = models.DecimalField('Total', max_digits=10, decimal_places=2, default=0)
    observacoes = models.TextField('Observações', blank=True)
    status = models.CharField('Situação', max_length=10, choices=STATUS_CHOICES, default='finalizada', db_index=True)
    vendedor = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='vendas_balcao', verbose_name='Vendedor',
    )
    data_venda = models.DateTimeField('Data da venda', auto_now_add=True, db_index=True)
    data_cancelamento = models.DateTimeField('Data do cancelamento', null=True, blank=True)
    cancelado_por = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='vendas_balcao_canceladas', verbose_name='Cancelado por',
    )
    motivo_cancelamento = models.TextField('Motivo do cancelamento', blank=True)

    class Meta:
        verbose_name = 'Venda Balcão'
        verbose_name_plural = 'Vendas Balcão'
        ordering = ['-data_venda', '-pk']

    def __str__(self):
        return f'V-{self.numero}'

    def save(self, *args, **kwargs):
        if not self.numero:
            with transaction.atomic():
                ultima = VendaBalcao.objects.select_for_update().order_by('-id').first()
                self.numero = str((ultima.id if ultima else 0) + 1).zfill(6)
                super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)

    @property
    def comprador(self):
        if self.cliente_id:
            return self.cliente.nome
        return self.nome_cliente or 'Consumidor'

    @property
    def pode_cancelar(self):
        return self.status == 'finalizada' and not self.tem_devolucao

    @property
    def tem_devolucao(self):
        return self.itens.filter(devolucoes__isnull=False).exists()

    @property
    def aceita_devolucao(self):
        return self.status == 'finalizada'

    def descricao_desconto(self):
        if not self.desconto_valor:
            return ''
        if self.desconto_percentual:
            return f' Desconto de {self.desconto_percentual.normalize():f}% (R$ {self.desconto_valor:.2f}).'
        return f' Desconto de R$ {self.desconto_valor:.2f}.'

    @property
    def valor_bruto(self):
        return self.subtotal

    @classmethod
    def registrar(cls, *, itens, forma_pagamento, usuario, cliente=None,
                  nome_cliente='', desconto=Decimal('0'), desconto_percentual=Decimal('0'),
                  observacoes=''):
        from core.utils import calcular_taxa, registrar_historico
        from estoque.models import MovimentacaoEstoque
        from financeiro.models import Lancamento

        if not itens:
            raise VendaInvalida('Adicione ao menos uma peça à venda.')
        desconto = desconto or Decimal('0')
        desconto_percentual = desconto_percentual or Decimal('0')
        if desconto < 0 or desconto_percentual < 0:
            raise VendaInvalida('O desconto não pode ser negativo.')
        if desconto and desconto_percentual:
            raise VendaInvalida('Informe o desconto em reais ou em percentual, não os dois.')
        if desconto_percentual >= 100:
            raise VendaInvalida('O desconto percentual precisa ser menor que 100%.')

        with transaction.atomic():
            ids = sorted({item.produto.pk for item in itens})
            produtos = {p.pk: p for p in Produto.objects.select_for_update().filter(pk__in=ids)}

            pedido = defaultdict(Decimal)
            for item in itens:
                pedido[item.produto.pk] += item.quantidade
            faltando = [
                f'{produtos[pk].nome} (disponível: {float(produtos[pk].estoque_atual):g} '
                f'{produtos[pk].get_unidade_display()}, pedido: {float(quantidade):g})'
                for pk, quantidade in pedido.items()
                if produtos[pk].estoque_atual < quantidade
            ]
            if faltando:
                raise EstoqueInsuficiente('Estoque insuficiente — ' + '; '.join(faltando) + '.')

            subtotal = sum(
                (_dinheiro(item.quantidade * item.preco_unitario) for item in itens), Decimal('0'),
            )
            if desconto_percentual:
                desconto = _dinheiro(subtotal * desconto_percentual / Decimal('100'))
            if desconto > subtotal:
                raise VendaInvalida('O desconto não pode ser maior que o valor das peças.')
            total = subtotal - desconto
            if total <= 0:
                raise VendaInvalida('O total da venda precisa ser maior que zero.')

            venda = cls.objects.create(
                cliente=cliente,
                nome_cliente='' if cliente else nome_cliente.strip(),
                forma_pagamento=forma_pagamento,
                subtotal=subtotal,
                desconto_valor=desconto,
                desconto_percentual=desconto_percentual,
                total=total,
                observacoes=observacoes,
                vendedor=usuario,
            )
            for item in itens:
                produto = produtos[item.produto.pk]
                ItemVenda.objects.create(
                    venda=venda,
                    produto=produto,
                    descricao=item.descricao or produto.nome,
                    quantidade=item.quantidade,
                    preco_unitario=item.preco_unitario,
                    custo_unitario=produto.preco_custo,
                )
                MovimentacaoEstoque.objects.create(
                    produto=produto,
                    venda_balcao=venda,
                    tipo='saida',
                    quantidade=item.quantidade,
                    custo_unitario=produto.preco_custo,
                    observacao=f'Venda balcão V-{venda.numero} — {venda.comprador}',
                    usuario=usuario,
                )

            hoje = timezone.localdate()
            Lancamento.objects.create(
                tipo='receita',
                categoria='venda_peca',
                venda_balcao=venda,
                forma_pagamento=forma_pagamento,
                descricao=f'Venda balcão V-{venda.numero} — {venda.comprador}',
                valor=total,
                valor_taxa=calcular_taxa(total, forma_pagamento),
                data_competencia=hoje,
                data_vencimento=hoje,
                data_pagamento=hoje,
                status='pago',
            )

        registrar_historico(
            venda_balcao=venda, tipo='criacao',
            descricao=f'Venda registrada: {len(itens)} item(ns), total R$ {total:.2f}.' + venda.descricao_desconto(),
            usuario=usuario,
        )
        registrar_historico(
            venda_balcao=venda, tipo='pagamento',
            descricao=f'Pagamento de R$ {total:.2f} recebido via {forma_pagamento.nome}.',
            usuario=usuario,
        )
        abaixo = [item for item in venda.itens.all() if item.abaixo_do_custo]
        if abaixo:
            registrar_historico(
                venda_balcao=venda, tipo='outro',
                descricao='Vendido abaixo do custo: ' + '; '.join(
                    f'{item.descricao} (R$ {item.preco_unitario:.2f} < custo R$ {item.custo_unitario:.2f})'
                    for item in abaixo
                ) + '.',
                usuario=usuario,
            )
        return venda

    def cancelar(self, *, usuario, motivo):
        from core.utils import registrar_historico
        from estoque.models import MovimentacaoEstoque
        from financeiro.models import Lancamento

        motivo = (motivo or '').strip()
        if not motivo:
            raise VendaInvalida('Informe o motivo do cancelamento.')

        with transaction.atomic():
            venda = VendaBalcao.objects.select_for_update().get(pk=self.pk)
            if venda.tem_devolucao:
                raise VendaInvalida(
                    f'A venda V-{venda.numero} já tem peça devolvida. Devolva as peças restantes em vez de cancelar.'
                )
            if not venda.pode_cancelar:
                raise VendaInvalida(f'A venda V-{venda.numero} já está cancelada.')
            for item in venda.itens.select_related('produto'):
                MovimentacaoEstoque.objects.create(
                    produto=item.produto,
                    venda_balcao=venda,
                    tipo='devolucao',
                    quantidade=item.quantidade,
                    custo_unitario=item.custo_unitario,
                    observacao=f'Cancelamento da venda balcão V-{venda.numero}',
                    usuario=usuario,
                )
            Lancamento.objects.filter(venda_balcao=venda, tipo='receita').update(status='cancelado')
            venda.status = 'cancelada'
            venda.data_cancelamento = timezone.now()
            venda.cancelado_por = usuario
            venda.motivo_cancelamento = motivo
            venda.save(update_fields=['status', 'data_cancelamento', 'cancelado_por', 'motivo_cancelamento'])
        registrar_historico(
            venda_balcao=venda, tipo='status',
            descricao=f'Venda cancelada: peças devolvidas ao estoque e receita estornada. Motivo: {motivo}',
            usuario=usuario,
        )
        self.refresh_from_db()
        return self

    def resultado(self):
        from devolucoes.models import DevolucaoPeca
        from financeiro.models import Lancamento

        if self.status == 'cancelada':
            zero = Decimal('0')
            return ResultadoVenda(receita=zero, custo_pecas=zero, taxa=zero, lucro=zero, margem=None)
        recebido = Lancamento.objects.filter(
            venda_balcao=self, tipo='receita', status='pago',
        ).aggregate(valor=Sum('valor'), taxa=Sum('valor_taxa'))
        receita = recebido['valor'] if recebido['valor'] is not None else self.total
        taxa = recebido['taxa'] or Decimal('0')
        custo = sum((item.custo_total for item in self.itens.all()), Decimal('0'))
        devolvido = DevolucaoPeca.total_reembolsado(self)
        custo -= DevolucaoPeca.recuperado_do_documento(self)
        receita_liquida = receita - devolvido
        lucro = receita_liquida - custo - taxa
        return ResultadoVenda(
            receita=receita,
            custo_pecas=custo,
            taxa=taxa,
            lucro=lucro,
            margem=(
                (lucro / receita_liquida * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
                if receita_liquida else None
            ),
            devolvido=devolvido,
        )


def _dinheiro(valor):
    return valor.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class ItemVenda(ItemDevolvivel, models.Model):
    venda = models.ForeignKey(VendaBalcao, on_delete=models.CASCADE, related_name='itens')
    produto = models.ForeignKey(Produto, on_delete=models.PROTECT, related_name='itens_venda_balcao')
    descricao = models.CharField('Descrição', max_length=300)
    quantidade = models.DecimalField('Quantidade', max_digits=10, decimal_places=3)
    preco_unitario = models.DecimalField('Preço Unitário', max_digits=10, decimal_places=2)
    total = models.DecimalField('Total', max_digits=10, decimal_places=2, default=0)
    custo_unitario = models.DecimalField('Custo Unitário', max_digits=10, decimal_places=2, editable=False)

    class Meta:
        verbose_name = 'Item da Venda Balcão'
        verbose_name_plural = 'Itens da Venda Balcão'
        ordering = ['pk']

    def __str__(self):
        return self.descricao

    def save(self, *args, **kwargs):
        self.total = _dinheiro(self.quantidade * self.preco_unitario)
        super().save(*args, **kwargs)

    @property
    def documento(self):
        return self.venda

    @property
    def custo_total(self):
        return _dinheiro(self.quantidade * self.custo_unitario)

    @property
    def abaixo_do_custo(self):
        return self.preco_unitario < self.custo_unitario
