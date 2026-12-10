from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import models, transaction


class Fornecedor(models.Model):
    nome = models.CharField('Nome', max_length=200)
    cnpj = models.CharField('CNPJ', max_length=18, blank=True)
    contato = models.CharField('Contato', max_length=100, blank=True)
    telefone = models.CharField('Telefone', max_length=20, blank=True)
    email = models.EmailField(blank=True)
    observacoes = models.TextField('Observações', blank=True)
    ativo = models.BooleanField('Ativo', default=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Fornecedor'
        verbose_name_plural = 'Fornecedores'
        ordering = ['nome']

    def __str__(self):
        return self.nome


class Categoria(models.Model):
    nome = models.CharField('Nome', max_length=100, unique=True)
    descricao = models.TextField('Descrição', blank=True)

    class Meta:
        verbose_name = 'Categoria'
        verbose_name_plural = 'Categorias'
        ordering = ['nome']

    def __str__(self):
        return self.nome


class Produto(models.Model):
    UNIDADE_CHOICES = [
        ('un', 'Unidade'),
        ('kg', 'Quilograma'),
        ('lt', 'Litro'),
        ('mt', 'Metro'),
        ('cx', 'Caixa'),
        ('pc', 'Peça'),
    ]
    codigo = models.CharField('Código', max_length=50, unique=True)
    nome = models.CharField('Nome', max_length=200, db_index=True)
    descricao = models.TextField('Descrição', blank=True)
    categoria = models.ForeignKey(Categoria, on_delete=models.SET_NULL, null=True, blank=True, related_name='produtos')
    fornecedor = models.ForeignKey(Fornecedor, on_delete=models.SET_NULL, null=True, blank=True, related_name='produtos')
    preco_custo = models.DecimalField('Preço de Custo', max_digits=10, decimal_places=2, default=0)
    preco_venda = models.DecimalField('Preço de Venda', max_digits=10, decimal_places=2, default=0)
    margem_lucro = models.DecimalField('Margem de Lucro (%)', max_digits=10, decimal_places=2, default=0)
    unidade = models.CharField('Unidade', max_length=2, choices=UNIDADE_CHOICES, default='un')
    estoque_atual = models.DecimalField('Estoque Atual', max_digits=10, decimal_places=3, default=0, db_index=True)
    estoque_minimo = models.DecimalField('Estoque Mínimo', max_digits=10, decimal_places=3, default=0)
    estoque_maximo = models.DecimalField('Estoque Máximo', max_digits=10, decimal_places=3, default=0)
    localizacao = models.CharField('Localização', max_length=50, blank=True)
    ativo = models.BooleanField('Ativo', default=True, db_index=True)
    criado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Produto'
        verbose_name_plural = 'Produtos'
        ordering = ['nome']
        indexes = [
            models.Index(fields=['ativo', 'estoque_atual'], name='produto_ativo_estoque_idx'),
            models.Index(fields=['ativo', 'nome'], name='produto_ativo_nome_idx'),
        ]

    VALOR_MAXIMO = Decimal('99999999.99')

    def __str__(self):
        return f'[{self.codigo}] {self.nome}'

    @classmethod
    def preco_venda_pela_margem(cls, custo, margem):
        preco = (custo * (1 + margem / Decimal('100'))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        if preco > cls.VALOR_MAXIMO:
            return None
        return preco

    @property
    def abaixo_minimo(self):
        return self.estoque_atual <= self.estoque_minimo

    @property
    def valor_estoque(self):
        return self.estoque_atual * self.preco_custo


class EstornoInvalido(Exception):
    pass


class MovimentacaoQuerySet(models.QuerySet):
    def do_fornecedor(self, fornecedor_id):
        return self.filter(
            models.Q(fornecedor_id=fornecedor_id)
            | models.Q(fornecedor__isnull=True, produto__fornecedor_id=fornecedor_id)
        )


class MovimentacaoEstoque(models.Model):
    TIPO_CHOICES = [
        ('entrada', 'Entrada'),
        ('saida', 'Saída'),
        ('ajuste', 'Ajuste de Inventário'),
        ('devolucao', 'Devolução'),
    ]
    produto = models.ForeignKey(Produto, on_delete=models.PROTECT, related_name='movimentacoes')
    tipo = models.CharField('Tipo', max_length=10, choices=TIPO_CHOICES)
    quantidade = models.DecimalField('Quantidade', max_digits=10, decimal_places=3)
    custo_unitario = models.DecimalField('Custo Unitário', max_digits=10, decimal_places=2, default=0)
    nota_fiscal = models.CharField('Nota Fiscal', max_length=50, blank=True)
    fornecedor = models.ForeignKey(
        Fornecedor, on_delete=models.PROTECT,
        null=True, blank=True, related_name='movimentacoes', verbose_name='Fornecedor',
    )
    estorno_de = models.OneToOneField(
        'self', on_delete=models.PROTECT,
        null=True, blank=True, editable=False,
        related_name='estorno', verbose_name='Estorno de',
    )
    custo_anterior = models.DecimalField(
        'Custo anterior', max_digits=10, decimal_places=2, null=True, blank=True, editable=False,
    )
    preco_venda_anterior = models.DecimalField(
        'Preço de venda anterior', max_digits=10, decimal_places=2, null=True, blank=True, editable=False,
    )
    preco_venda_aplicado = models.DecimalField(
        'Preço de venda aplicado', max_digits=10, decimal_places=2, null=True, blank=True, editable=False,
    )
    ordem_servico = models.ForeignKey(
        'ordens_servico.OrdemServico', on_delete=models.SET_NULL,
        null=True, blank=True, editable=False,
        related_name='movimentacoes_estoque', verbose_name='Ordem de Serviço',
    )
    venda_balcao = models.ForeignKey(
        'vendas.VendaBalcao', on_delete=models.SET_NULL,
        null=True, blank=True, editable=False,
        related_name='movimentacoes_estoque', verbose_name='Venda Balcão',
    )
    observacao = models.TextField('Observação', blank=True)
    usuario = models.ForeignKey(
        'accounts.CustomUser', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='movimentacoes_estoque'
    )
    data = models.DateTimeField(auto_now_add=True)

    objects = MovimentacaoQuerySet.as_manager()

    class Meta:
        verbose_name = 'Movimentação de Estoque'
        verbose_name_plural = 'Movimentações de Estoque'
        ordering = ['-data']

    def __str__(self):
        return f'{self.rotulo_tipo} — {self.produto} ({self.quantidade})'

    @property
    def rotulo_tipo(self):
        return 'Estorno' if self.estorno_de_id else self.get_tipo_display()

    @property
    def fornecedor_exibido(self):
        return self.fornecedor or self.produto.fornecedor

    @property
    def foi_estornada(self):
        return hasattr(self, 'estorno')

    @property
    def motivo_bloqueio_estorno(self):
        if self.estorno_de_id:
            return 'Um estorno não pode ser estornado.'
        if self.foi_estornada:
            return 'Esta movimentação já foi estornada.'
        if self.ordem_servico_id:
            return 'Movimentação gerada por uma OS: use "Devolver" na própria OS.'
        if self.venda_balcao_id:
            return 'Movimentação gerada por uma venda: use "Devolver" ou "Cancelar" na própria venda.'
        if hasattr(self, 'saida_ao_fornecedor') or hasattr(self, 'retorno_do_fornecedor'):
            return 'Movimentação gerada por devolução ao fornecedor: resolva na tela Devoluções a fornecedor.'
        if self.devolucoes_fornecedor.all():
            return 'Esta compra tem devolução ao fornecedor registrada.'
        if self.tipo == 'ajuste':
            return 'Ajuste de inventário não tem estorno: registre um novo ajuste com a quantidade correta.'
        return ''

    @property
    def aceita_devolucao_ao_fornecedor(self):
        return self.tipo == 'entrada' and not self.foi_estornada

    def clean(self):
        super().clean()
        if self.quantidade is not None:
            if self.tipo == 'ajuste' and self.quantidade < 0:
                raise ValidationError({'quantidade': 'O estoque contado não pode ser negativo.'})
            if self.tipo != 'ajuste' and self.quantidade <= 0:
                raise ValidationError({'quantidade': 'Informe uma quantidade maior que zero.'})
        if self.custo_unitario is not None and self.custo_unitario < 0:
            raise ValidationError({'custo_unitario': 'O custo não pode ser negativo.'})

    def estornar(self, *, usuario, motivo):
        motivo = (motivo or '').strip()
        if not motivo:
            raise EstornoInvalido('Informe o motivo do estorno.')

        with transaction.atomic():
            original = MovimentacaoEstoque.objects.select_for_update().get(pk=self.pk)
            produto = Produto.objects.select_for_update().get(pk=original.produto_id)
            if original.motivo_bloqueio_estorno:
                raise EstornoInvalido(original.motivo_bloqueio_estorno)
            posteriores = MovimentacaoEstoque.objects.filter(produto=produto, pk__gt=original.pk)
            if posteriores.filter(tipo='ajuste').exists():
                raise EstornoInvalido(
                    f'O estoque de "{produto.nome}" foi recontado depois desta movimentação. '
                    'Se ainda houver diferença, registre um novo ajuste de inventário.'
                )
            try:
                estorno = MovimentacaoEstoque.objects.create(
                    produto=produto,
                    tipo='saida' if original.tipo in ('entrada', 'devolucao') else 'devolucao',
                    quantidade=original.quantidade,
                    custo_unitario=original.custo_unitario,
                    nota_fiscal=original.nota_fiscal,
                    fornecedor_id=original.fornecedor_id,
                    estorno_de=original,
                    observacao=f'Estorno: {motivo}',
                    usuario=usuario,
                )
            except ValueError as erro:
                raise EstornoInvalido(f'Não é possível estornar. {erro}') from erro
            estorno.custo_restaurado = original._restaurar_custo(posteriores)
        return estorno

    def _restaurar_custo(self, posteriores):
        if self.custo_anterior is None:
            return None
        produto = Produto.objects.get(pk=self.produto_id)
        houve_outra_compra = posteriores.filter(
            tipo='entrada', custo_unitario__gt=0, estorno__isnull=True,
        ).exists()
        if houve_outra_compra or produto.preco_custo != self.custo_unitario:
            return False
        produto.preco_custo = self.custo_anterior
        campos = ['preco_custo']
        if self.preco_venda_aplicado is not None and produto.preco_venda == self.preco_venda_aplicado:
            produto.preco_venda = self.preco_venda_anterior
            campos.append('preco_venda')
        produto.save(update_fields=campos)
        return True

    def save(self, *args, **kwargs):
        if self.pk is not None:
            return super().save(*args, **kwargs)

        # Prepara observação automática para movimentações de ajuste
        if self.tipo == 'ajuste' and not self.observacao:
            try:
                anterior = Produto.objects.values_list(
                    'estoque_atual', flat=True
                ).get(pk=self.produto_id)
                diferenca = self.quantidade - anterior
                sinal     = '+' if diferenca >= 0 else ''
                self.observacao = (
                    f'Inventário físico: de {float(anterior):g} para '
                    f'{float(self.quantidade):g} unidade(s) '
                    f'(diferença: {sinal}{float(diferenca):g})'
                )
            except Produto.DoesNotExist:
                pass

        # Envolve o INSERT da movimentação e o UPDATE do estoque numa transação
        # atômica com select_for_update() — agora com PostgreSQL, o lock de linha
        # real previne race conditions em movimentações simultâneas.
        with transaction.atomic():
            produto = Produto.objects.select_for_update().get(pk=self.produto_id)
            if self.tipo == 'entrada' and not self.fornecedor_id:
                self.fornecedor_id = produto.fornecedor_id

            # Bloqueia saída com estoque insuficiente
            if self.tipo == 'saida' and produto.estoque_atual < self.quantidade:
                raise ValueError(
                    f'Estoque insuficiente para "{produto.nome}": '
                    f'disponível {float(produto.estoque_atual):g}, '
                    f'solicitado {float(self.quantidade):g}.'
                )

            # Atualiza estoque
            if self.tipo in ('entrada', 'devolucao'):
                produto.estoque_atual += self.quantidade
            elif self.tipo == 'saida':
                produto.estoque_atual -= self.quantidade
            elif self.tipo == 'ajuste':
                produto.estoque_atual = self.quantidade

            # Atualiza custo e recalcula preço de venda em novas entradas com custo diferente
            update_fields = ['estoque_atual']
            novo_custo = self.custo_unitario
            if (self.tipo == 'entrada'
                    and novo_custo > 0
                    and novo_custo != produto.preco_custo):
                self.custo_anterior = produto.preco_custo
                produto.preco_custo = novo_custo
                update_fields.append('preco_custo')
                if produto.margem_lucro > 0:
                    novo_preco = Produto.preco_venda_pela_margem(novo_custo, produto.margem_lucro)
                    if novo_preco is None:
                        self.preco_venda_nao_recalculado = True
                    else:
                        self.preco_venda_anterior = produto.preco_venda
                        self.preco_venda_aplicado = novo_preco
                        produto.preco_venda = novo_preco
                        update_fields.append('preco_venda')

            super().save(*args, **kwargs)
            produto.save(update_fields=update_fields)
