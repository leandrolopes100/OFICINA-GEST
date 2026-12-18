from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser
from clientes.models import Cliente
from core.models import Historico
from estoque.models import MovimentacaoEstoque, Produto
from financeiro.models import FormaPagamento, Lancamento
from relatorios.lucro import calcular_lucro_do_mes

from .models import EstoqueInsuficiente, ItemDaVenda, VendaBalcao, VendaInvalida


class BaseVendaTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = CustomUser.objects.create_user(username='dono', password='senha-forte-123', role='admin')
        cls.recepcao = CustomUser.objects.create_user(
            username='balcao', password='senha-forte-123', role='recepcionista',
        )
        cls.mecanico = CustomUser.objects.create_user(
            username='mecanico', password='senha-forte-123', role='mecanico',
        )
        cls.cliente = Cliente.objects.create(
            nome='Maria Souza', cpf_cnpj='529.982.247-25', telefone='(51) 3333-4444',
        )
        cls.pix = FormaPagamento.objects.create(nome='Pix')
        cls.cartao = FormaPagamento.objects.create(nome='Crédito', taxa=Decimal('4'))

    def setUp(self):
        self.oleo = Produto.objects.create(
            codigo='OL-01', nome='Óleo 5W30', preco_custo=Decimal('30'),
            preco_venda=Decimal('45'), estoque_atual=Decimal('10'),
        )
        self.filtro = Produto.objects.create(
            codigo='FI-01', nome='Filtro de óleo', preco_custo=Decimal('20'),
            preco_venda=Decimal('35'), estoque_atual=Decimal('2'),
        )

    def item(self, produto, quantidade, preco=None, descricao=''):
        return ItemDaVenda(
            produto=produto, descricao=descricao, quantidade=Decimal(str(quantidade)),
            preco_unitario=produto.preco_venda if preco is None else Decimal(str(preco)),
        )

    def vender(self, itens=None, forma=None, **extras):
        return VendaBalcao.registrar(
            itens=itens or [self.item(self.oleo, 2)],
            forma_pagamento=forma or self.pix,
            usuario=extras.pop('usuario', self.recepcao),
            **extras,
        )


class RegistrarVendaTests(BaseVendaTestCase):
    def test_venda_baixa_estoque_lanca_receita_paga_e_congela_custo(self):
        venda = self.vender([self.item(self.oleo, 2), self.item(self.filtro, 1)], forma=self.cartao)

        self.oleo.refresh_from_db()
        self.filtro.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('8'))
        self.assertEqual(self.filtro.estoque_atual, Decimal('1'))
        self.assertEqual(venda.total, Decimal('125.00'))
        self.assertEqual(venda.status, 'finalizada')

        lancamento = Lancamento.objects.get(venda_balcao=venda)
        self.assertEqual(lancamento.status, 'pago')
        self.assertEqual(lancamento.categoria, 'venda_peca')
        self.assertEqual(lancamento.valor, Decimal('125.00'))
        self.assertEqual(lancamento.valor_taxa, Decimal('5.00'))
        self.assertEqual(lancamento.data_pagamento, timezone.localdate())

        saidas = MovimentacaoEstoque.objects.filter(venda_balcao=venda, tipo='saida')
        self.assertEqual(saidas.count(), 2)
        self.assertEqual(
            sorted(venda.itens.values_list('custo_unitario', flat=True)), [Decimal('20'), Decimal('30')],
        )

    def test_custo_fica_fixo_mesmo_se_o_cadastro_mudar_depois(self):
        venda = self.vender()
        Produto.objects.filter(pk=self.oleo.pk).update(preco_custo=Decimal('99'))
        self.assertEqual(venda.resultado().custo_pecas, Decimal('60.00'))

    def test_registra_historico_de_criacao_e_pagamento(self):
        venda = self.vender()
        tipos = set(Historico.objects.filter(venda_balcao=venda).values_list('tipo', flat=True))
        self.assertEqual(tipos, {'criacao', 'pagamento'})

    def test_estoque_insuficiente_somando_linhas_do_mesmo_produto_nao_grava_nada(self):
        with self.assertRaises(EstoqueInsuficiente):
            self.vender([self.item(self.filtro, 1), self.item(self.filtro, 2)])
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.estoque_atual, Decimal('2'))
        self.assertFalse(VendaBalcao.objects.exists())
        self.assertFalse(Lancamento.objects.exists())

    def test_desconto_maior_que_o_total_e_recusado(self):
        with self.assertRaises(VendaInvalida):
            self.vender(desconto=Decimal('91'))
        self.assertFalse(VendaBalcao.objects.exists())

    def test_desconto_reduz_o_total_e_a_receita(self):
        venda = self.vender(desconto=Decimal('10'))
        self.assertEqual(venda.total, Decimal('80.00'))
        self.assertEqual(Lancamento.objects.get(venda_balcao=venda).valor, Decimal('80.00'))

    def test_desconto_percentual_calcula_sobre_as_pecas_e_arredonda(self):
        venda = self.vender(
            [self.item(self.oleo, 1, preco='33.33')], desconto_percentual=Decimal('12.5'),
        )
        self.assertEqual(venda.subtotal, Decimal('33.33'))
        self.assertEqual(venda.desconto_valor, Decimal('4.17'))
        self.assertEqual(venda.desconto_percentual, Decimal('12.50'))
        self.assertEqual(venda.total, Decimal('29.16'))
        self.assertEqual(Lancamento.objects.get(venda_balcao=venda).valor, Decimal('29.16'))
        self.assertTrue(
            Historico.objects.filter(venda_balcao=venda, descricao__contains='Desconto de 12.5% (R$ 4.17)').exists()
        )

    def test_desconto_percentual_de_100_ou_mais_e_recusado(self):
        for percentual in ('100', '150'):
            with self.assertRaises(VendaInvalida):
                self.vender(desconto_percentual=Decimal(percentual))
        self.assertFalse(VendaBalcao.objects.exists())

    def test_desconto_em_reais_e_percentual_juntos_e_recusado(self):
        with self.assertRaises(VendaInvalida):
            self.vender(desconto=Decimal('5'), desconto_percentual=Decimal('5'))
        self.assertFalse(VendaBalcao.objects.exists())

    def test_desconto_em_reais_nao_grava_percentual(self):
        venda = self.vender(desconto=Decimal('10'))
        self.assertEqual(venda.desconto_percentual, Decimal('0'))

    def test_venda_sem_itens_e_recusada(self):
        with self.assertRaises(VendaInvalida):
            VendaBalcao.registrar(itens=[], forma_pagamento=self.pix, usuario=self.recepcao)

    def test_abaixo_do_custo_e_permitido_e_fica_no_historico(self):
        venda = self.vender([self.item(self.oleo, 1, preco=25)])
        self.assertTrue(venda.itens.get().abaixo_do_custo)
        self.assertTrue(
            Historico.objects.filter(venda_balcao=venda, descricao__contains='abaixo do custo').exists()
        )

    def test_comprador_sem_cadastro(self):
        self.assertEqual(self.vender(nome_cliente='  João  ').comprador, 'João')
        self.assertEqual(self.vender().comprador, 'Consumidor')
        venda = self.vender(cliente=self.cliente, nome_cliente='ignorado')
        self.assertEqual(venda.comprador, 'Maria Souza')
        self.assertEqual(venda.nome_cliente, '')

    def test_numeracao_sequencial(self):
        primeira = self.vender()
        segunda = self.vender()
        self.assertEqual(int(segunda.numero), int(primeira.numero) + 1)
        self.assertEqual(str(primeira), f'V-{primeira.numero}')


class CancelarVendaTests(BaseVendaTestCase):
    def test_cancelar_devolve_estoque_estorna_receita_e_registra_historico(self):
        venda = self.vender([self.item(self.oleo, 3)])
        venda.cancelar(usuario=self.admin, motivo='Cliente devolveu')

        self.oleo.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('10'))
        self.assertEqual(venda.status, 'cancelada')
        self.assertEqual(venda.cancelado_por, self.admin)
        self.assertEqual(Lancamento.objects.get(venda_balcao=venda).status, 'cancelado')
        self.assertTrue(MovimentacaoEstoque.objects.filter(venda_balcao=venda, tipo='devolucao').exists())
        self.assertTrue(
            Historico.objects.filter(venda_balcao=venda, tipo='status', descricao__contains='Cliente devolveu').exists()
        )

    def test_nao_cancela_duas_vezes(self):
        venda = self.vender([self.item(self.oleo, 3)])
        venda.cancelar(usuario=self.admin, motivo='Erro')
        with self.assertRaises(VendaInvalida):
            venda.cancelar(usuario=self.admin, motivo='De novo')
        self.oleo.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('10'))

    def test_motivo_obrigatorio(self):
        venda = self.vender()
        with self.assertRaises(VendaInvalida):
            venda.cancelar(usuario=self.admin, motivo='   ')
        venda.refresh_from_db()
        self.assertEqual(venda.status, 'finalizada')


class VendaViewsTests(BaseVendaTestCase):
    def dados_post(self, **extras):
        dados = {
            'cliente': '', 'nome_cliente': 'Balcão', 'forma_pagamento': self.pix.pk,
            'desconto': '', 'desconto_tipo': 'valor', 'observacoes': '',
            'item-TOTAL_FORMS': '2', 'item-INITIAL_FORMS': '0',
            'item-MIN_NUM_FORMS': '0', 'item-MAX_NUM_FORMS': '1000',
            'item-0-produto': self.oleo.pk, 'item-0-descricao': '', 'item-0-quantidade': '2',
            'item-0-preco_unitario': '',
            'item-1-produto': '', 'item-1-descricao': '', 'item-1-quantidade': '1',
            'item-1-preco_unitario': '',
        }
        dados.update(extras)
        return dados

    def test_recepcao_registra_venda_pela_tela(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(reverse('vendas:criar'), self.dados_post())
        venda = VendaBalcao.objects.get()
        self.assertRedirects(resposta, reverse('vendas:detalhe', kwargs={'pk': venda.pk}))
        self.assertEqual(venda.total, Decimal('90.00'))
        self.assertEqual(venda.itens.get().descricao, 'Óleo 5W30')
        self.assertEqual(venda.vendedor, self.recepcao)

    def test_tela_aplica_desconto_percentual(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(
            reverse('vendas:criar'), self.dados_post(desconto='10', desconto_tipo='percentual'), follow=True,
        )
        venda = VendaBalcao.objects.get()
        self.assertEqual((venda.desconto_valor, venda.total), (Decimal('9.00'), Decimal('81.00')))
        self.assertContains(resposta, 'Desconto (10%)')

    def test_tela_recusa_desconto_percentual_de_100(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(
            reverse('vendas:criar'), self.dados_post(desconto='100', desconto_tipo='percentual'),
        )
        self.assertContains(resposta, 'precisa ser menor que 100%')
        self.assertFalse(VendaBalcao.objects.exists())

    def test_tela_aplica_desconto_em_reais(self):
        self.client.force_login(self.recepcao)
        self.client.post(reverse('vendas:criar'), self.dados_post(desconto='5'))
        venda = VendaBalcao.objects.get()
        self.assertEqual((venda.desconto_valor, venda.desconto_percentual, venda.total),
                         (Decimal('5.00'), Decimal('0'), Decimal('85.00')))

    def test_tela_avisa_venda_abaixo_do_custo(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(
            reverse('vendas:criar'), self.dados_post(**{'item-0-preco_unitario': '10'}), follow=True,
        )
        self.assertContains(resposta, 'abaixo do custo')

    def test_tela_mostra_erro_de_estoque_sem_gravar(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(reverse('vendas:criar'), self.dados_post(**{'item-0-quantidade': '50'}))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'Estoque insuficiente')
        self.assertFalse(VendaBalcao.objects.exists())

    def test_sem_peca_nao_grava(self):
        self.client.force_login(self.recepcao)
        resposta = self.client.post(reverse('vendas:criar'), self.dados_post(**{'item-0-produto': ''}))
        self.assertContains(resposta, 'Adicione ao menos uma peça')
        self.assertFalse(VendaBalcao.objects.exists())

    def test_mecanico_nao_acessa(self):
        self.client.force_login(self.mecanico)
        self.assertEqual(self.client.get(reverse('vendas:lista')).status_code, 403)
        self.assertEqual(self.client.get(reverse('vendas:criar')).status_code, 403)

    def test_so_admin_cancela(self):
        venda = self.vender()
        self.client.force_login(self.recepcao)
        resposta = self.client.post(reverse('vendas:cancelar', kwargs={'pk': venda.pk}), {'motivo': 'x'})
        self.assertEqual(resposta.status_code, 403)

        self.client.force_login(self.admin)
        self.client.post(reverse('vendas:cancelar', kwargs={'pk': venda.pk}), {'motivo': 'Desistiu'})
        venda.refresh_from_db()
        self.assertEqual(venda.status, 'cancelada')

    def test_lista_detalhe_e_comprovante(self):
        venda = self.vender(nome_cliente='Carlos')
        self.client.force_login(self.recepcao)
        self.assertContains(self.client.get(reverse('vendas:lista'), {'q': 'carlos'}), f'V-{venda.numero}')
        self.assertNotContains(self.client.get(reverse('vendas:lista'), {'q': 'ninguem'}), f'V-{venda.numero}')
        self.assertContains(self.client.get(reverse('vendas:detalhe', kwargs={'pk': venda.pk})), 'Histórico')
        self.assertContains(self.client.get(reverse('vendas:comprovante', kwargs={'pk': venda.pk})), 'Carlos')

    def test_lancamento_da_venda_nao_pode_ser_excluido_no_financeiro(self):
        venda = self.vender()
        lancamento = Lancamento.objects.get(venda_balcao=venda)
        self.client.force_login(self.admin)
        resposta = self.client.post(reverse('financeiro:delete', kwargs={'pk': lancamento.pk}))
        self.assertRedirects(resposta, reverse('vendas:detalhe', kwargs={'pk': venda.pk}))
        self.assertTrue(Lancamento.objects.filter(pk=lancamento.pk).exists())


class LucroComVendaBalcaoTests(BaseVendaTestCase):
    def test_venda_entra_no_lucro_com_custo_e_taxa(self):
        self.vender([self.item(self.oleo, 2)], forma=self.cartao)
        hoje = timezone.localdate()
        lucro = calcular_lucro_do_mes(hoje.month, hoje.year)
        self.assertEqual(lucro.receita_balcao, Decimal('90.00'))
        self.assertEqual(lucro.custo_balcao, Decimal('60.00'))
        self.assertEqual(lucro.taxas_balcao, Decimal('3.60'))
        self.assertEqual(lucro.lucro_balcao, Decimal('26.40'))
        self.assertEqual(lucro.receita_sem_os, Decimal('0'))
        self.assertEqual(lucro.qtd_receitas_sem_os, 0)
        self.assertEqual(lucro.faturamento, Decimal('90.00'))
        self.assertEqual(lucro.lucro_bruto, Decimal('26.40'))

    def test_venda_cancelada_sai_do_lucro(self):
        venda = self.vender()
        venda.cancelar(usuario=self.admin, motivo='Erro de digitação')
        hoje = timezone.localdate()
        lucro = calcular_lucro_do_mes(hoje.month, hoje.year)
        self.assertEqual(lucro.receita_balcao, Decimal('0'))
        self.assertEqual(lucro.custo_pecas, Decimal('0'))
        self.assertEqual(lucro.faturamento, Decimal('0'))
