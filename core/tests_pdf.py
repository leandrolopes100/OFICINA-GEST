from datetime import datetime, timezone as fuso
from decimal import Decimal
from unittest.mock import patch

from orcamentos.models import Orcamento
from orcamentos.pdf import gerar_pdf_orcamento
from orcamentos.tests import BaseOrcamentoTestCase
from ordens_servico.models import OrdemServico
from ordens_servico.pdf import gerar_pdf_os
from ordens_servico.tests import BaseOrdemTestCase

NOITE_DE_20_EM_UTC = datetime(2026, 11, 21, 1, 43, tzinfo=fuso.utc)


@patch('reportlab.rl_config.pageCompression', 0)
class FormatoBrasileiroNosPdfsTests(BaseOrdemTestCase):
    def conferir(self, pdf):
        self.assertIn(b'R$ 1.234,50', pdf)
        self.assertIn(b'(2,5)', pdf)
        self.assertIn(b'- R$ 10,00', pdf)
        self.assertNotIn(b'1,234.50', pdf)
        self.assertNotIn(b'21/11/2026', pdf)

    def test_ordem_de_servico(self):
        ordem = self.criar_ordem()
        ordem.itens_peca.update(quantidade=Decimal('2.5'), preco_unitario=Decimal('1234.50'))
        OrdemServico.objects.filter(pk=ordem.pk).update(
            data_abertura=NOITE_DE_20_EM_UTC, desconto_valor=Decimal('10'),
        )
        pdf = gerar_pdf_os(OrdemServico.objects.get(pk=ordem.pk))
        self.assertIn(b'20/11/2026 22:43', pdf)
        self.conferir(pdf)

    def test_orcamento(self):
        orcamento = BaseOrcamentoTestCase.criar_orcamento(self)
        orcamento.itens_peca.update(quantidade=Decimal('2.5'), preco_unitario=Decimal('1234.50'))
        Orcamento.objects.filter(pk=orcamento.pk).update(
            data_criacao=NOITE_DE_20_EM_UTC, desconto_valor=Decimal('10'),
        )
        pdf = gerar_pdf_orcamento(Orcamento.objects.get(pk=orcamento.pk))
        self.assertIn(b'20/11/2026', pdf)
        self.conferir(pdf)
