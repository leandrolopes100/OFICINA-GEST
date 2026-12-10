from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal('0')
PERFIS_QUE_DEVOLVEM = ('admin', 'recepcionista')


def dinheiro(valor):
    return valor.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class ItemDevolvivel:
    @property
    def quantidade_devolvida(self):
        return sum((devolucao.quantidade for devolucao in self.devolucoes.all()), ZERO)

    @property
    def quantidade_disponivel(self):
        return self.quantidade - self.quantidade_devolvida

    @property
    def valor_unitario_liquido(self):
        documento = self.documento
        bruto = documento.valor_bruto
        if bruto <= 0:
            return ZERO
        return self.preco_unitario * max(bruto - documento.desconto_valor, ZERO) / bruto

    def valor_da_devolucao(self, quantidade):
        return dinheiro(self.valor_unitario_liquido * quantidade)
