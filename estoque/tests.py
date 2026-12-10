from datetime import datetime
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomUser

from .forms import MovimentacaoForm, ProdutoForm
from .models import EstornoInvalido, Fornecedor, MovimentacaoEstoque, Produto


def dados_produto(**extras):
    dados = {
        'codigo': 'FL-01', 'nome': 'Filtro de óleo', 'unidade': 'un',
        'preco_custo': '1.00', 'margem_lucro': '1400', 'preco_venda': '15.00',
        'estoque_minimo': '0', 'estoque_maximo': '0', 'ativo': 'on',
    }
    dados.update(extras)
    return dados


class MargemLucroFormTests(TestCase):
    def test_margem_acima_de_999_e_aceita(self):
        form = ProdutoForm(data=dados_produto())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['margem_lucro'], Decimal('1400.00'))

    def test_margem_calculada_pelo_preco_de_venda_e_aceita(self):
        form = ProdutoForm(data=dados_produto(
            preco_custo='0.01', preco_venda='250.00', margem_lucro='2499900.00',
        ))
        self.assertTrue(form.is_valid(), form.errors)

    def test_margem_com_muitas_casas_decimais_e_arredondada(self):
        form = ProdutoForm(data=dados_produto(margem_lucro='33.3333333'))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['margem_lucro'], Decimal('33.33'))

    def test_margem_negativa_continua_aceita(self):
        form = ProdutoForm(data=dados_produto(margem_lucro='-20', preco_venda='0.80'))
        self.assertTrue(form.is_valid(), form.errors)

    def test_margem_acima_do_limite_mostra_mensagem_clara(self):
        form = ProdutoForm(data=dados_produto(margem_lucro='100000000'))
        self.assertFalse(form.is_valid())
        self.assertIn('A margem máxima aceita é 99.999.999,99%.', form.errors['margem_lucro'])

    def test_preco_resultante_acima_do_limite_mostra_mensagem_clara(self):
        form = ProdutoForm(data=dados_produto(preco_custo='1000000', margem_lucro='10000'))
        self.assertFalse(form.is_valid())
        self.assertIn('acima do limite', form.errors['margem_lucro'][0])

    def test_campo_aceita_qualquer_casa_decimal_no_navegador(self):
        self.assertEqual(ProdutoForm().fields['margem_lucro'].widget.attrs['step'], 'any')


class MargemLucroViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = CustomUser.objects.create_user(
            username='estoquista', password='senha-forte-123', role='admin',
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def test_cadastro_com_margem_alta_salva(self):
        resposta = self.client.post(reverse('estoque:create'), dados_produto())
        produto = Produto.objects.get(codigo='FL-01')
        self.assertRedirects(resposta, reverse('estoque:detail', args=[produto.pk]))
        self.assertEqual(produto.margem_lucro, Decimal('1400.00'))

    def test_edicao_com_margem_alta_salva(self):
        produto = Produto.objects.create(codigo='FL-01', nome='Filtro de óleo', preco_custo=Decimal('1'))
        resposta = self.client.post(
            reverse('estoque:update', args=[produto.pk]),
            dados_produto(margem_lucro='5000', preco_venda='51.00'),
        )
        self.assertRedirects(resposta, reverse('estoque:detail', args=[produto.pk]))
        produto.refresh_from_db()
        self.assertEqual(produto.margem_lucro, Decimal('5000.00'))


class EntradaComMargemAltaTests(TestCase):
    def test_entrada_recalcula_preco_com_margem_alta(self):
        produto = Produto.objects.create(
            codigo='FL-01', nome='Filtro', preco_custo=Decimal('1'), margem_lucro=Decimal('1400'),
        )
        MovimentacaoEstoque.objects.create(
            produto=produto, tipo='entrada', quantidade=Decimal('1'), custo_unitario=Decimal('2'),
        )
        produto.refresh_from_db()
        self.assertEqual(produto.preco_venda, Decimal('30.00'))

    def test_entrada_que_estouraria_preco_registra_sem_recalcular(self):
        produto = Produto.objects.create(
            codigo='FL-01', nome='Filtro', preco_custo=Decimal('1'),
            preco_venda=Decimal('1000'), margem_lucro=Decimal('99999900'),
        )
        movimentacao = MovimentacaoEstoque.objects.create(
            produto=produto, tipo='entrada', quantidade=Decimal('3'), custo_unitario=Decimal('500'),
        )
        produto.refresh_from_db()
        self.assertTrue(movimentacao.preco_venda_nao_recalculado)
        self.assertEqual(produto.estoque_atual, Decimal('3'))
        self.assertEqual(produto.preco_custo, Decimal('500'))
        self.assertEqual(produto.preco_venda, Decimal('1000'))


class PaginacaoMovimentacoesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = CustomUser.objects.create_user(
            username='estoquista', password='senha-forte-123', role='admin',
        )
        produto = Produto.objects.create(codigo='FL-01', nome='Filtro')
        for _ in range(23):
            MovimentacaoEstoque.objects.create(
                produto=produto, tipo='entrada', quantidade=Decimal('1'), custo_unitario=Decimal('0'),
            )

    def setUp(self):
        self.client.force_login(self.usuario)

    def test_primeira_pagina_mostra_20_e_contador(self):
        resposta = self.client.get(reverse('estoque:movimentacao_list'))
        self.assertEqual(len(resposta.context['movimentacoes']), 20)
        self.assertContains(resposta, 'Mostrando 1–20 de 23 movimentações')
        self.assertContains(resposta, '?page=2')

    def test_segunda_pagina_mostra_o_restante(self):
        resposta = self.client.get(reverse('estoque:movimentacao_list'), {'page': 2})
        self.assertEqual(len(resposta.context['movimentacoes']), 3)
        self.assertContains(resposta, 'Mostrando 21–23 de 23 movimentações')


class FiltrosEEstornoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = CustomUser.objects.create_user(username='dono', password='senha-forte-123', role='admin')
        cls.recepcao = CustomUser.objects.create_user(
            username='balcao', password='senha-forte-123', role='recepcionista',
        )
        cls.mecanico = CustomUser.objects.create_user(
            username='mecanico', password='senha-forte-123', role='mecanico',
        )
        cls.alfa = Fornecedor.objects.create(nome='Alfa Peças')
        cls.beta = Fornecedor.objects.create(nome='Beta Peças')

    def setUp(self):
        self.client.force_login(self.admin)
        self.filtro = Produto.objects.create(
            codigo='FL-01', nome='Filtro', fornecedor=self.alfa,
            preco_custo=Decimal('10'), preco_venda=Decimal('20'), margem_lucro=Decimal('100'),
        )
        self.vela = Produto.objects.create(codigo='VE-01', nome='Vela', fornecedor=self.beta)

    def movimentar(self, produto, tipo='entrada', quantidade='5', custo='0', **extras):
        return MovimentacaoEstoque.objects.create(
            produto=produto, tipo=tipo, quantidade=Decimal(quantidade), custo_unitario=Decimal(custo), **extras,
        )

    def listar(self, **filtros):
        resposta = self.client.get(reverse('estoque:movimentacao_list'), filtros)
        self.assertEqual(resposta.status_code, 200)
        return list(resposta.context['movimentacoes'])

    def em(self, movimentacao, dia, hora=12):
        data = timezone.make_aware(datetime(2026, 10, dia, hora))
        MovimentacaoEstoque.objects.filter(pk=movimentacao.pk).update(data=data)

    def test_filtro_de_data_inclui_o_dia_final_no_fuso_local(self):
        antiga, recente = self.movimentar(self.filtro), self.movimentar(self.filtro)
        self.em(antiga, 5)
        self.em(recente, 10, hora=23)
        self.assertEqual(self.listar(de='2026-10-06', ate='2026-10-10'), [recente])
        self.assertEqual(self.listar(ate='2026-10-09'), [antiga])
        self.assertEqual(len(self.listar(de='xx', fornecedor='abc', tipo='nada')), 2)

    def test_busca_tipo_e_fornecedor(self):
        do_filtro = self.movimentar(self.filtro, nota_fiscal='NF-77')
        da_vela = self.movimentar(self.vela)
        saida = self.movimentar(self.vela, tipo='saida', quantidade='1')
        self.assertEqual(self.listar(q='nf-77'), [do_filtro])
        self.assertEqual(self.listar(q='ve-01', tipo='saida'), [saida])
        self.assertEqual(self.listar(fornecedor=self.beta.pk), [saida, da_vela])

    def test_fornecedor_da_compra_vale_mais_que_o_do_cadastro(self):
        compra = self.movimentar(self.filtro, fornecedor=self.beta)
        padrao = self.movimentar(self.filtro)
        self.assertEqual(padrao.fornecedor, self.alfa)
        self.assertEqual(self.listar(fornecedor=self.beta.pk), [compra])
        Produto.objects.filter(pk=self.filtro.pk).update(fornecedor=self.beta)
        self.assertEqual(self.listar(fornecedor=self.alfa.pk), [padrao])

    def test_produtos_por_fornecedor(self):
        resposta = self.client.get(reverse('estoque:list'), {'fornecedor': self.alfa.pk})
        self.assertEqual(list(resposta.context['produtos']), [self.filtro])

    def test_fornecedor_com_compra_nao_e_excluido(self):
        self.movimentar(self.filtro)
        self.client.post(reverse('estoque:fornecedor_delete', args=[self.alfa.pk]), {'acao': 'excluir'})
        self.assertTrue(Fornecedor.objects.filter(pk=self.alfa.pk).exists())

    def test_formulario_recusa_quantidade_negativa_ou_zero(self):
        for tipo, quantidade, valido in [
            ('saida', '-5', False), ('entrada', '0', False), ('ajuste', '-1', False), ('ajuste', '0', True),
        ]:
            form = MovimentacaoForm({
                'produto': self.filtro.pk, 'tipo': tipo, 'quantidade': quantidade, 'custo_unitario': '0',
            })
            self.assertEqual(form.is_valid(), valido, (tipo, quantidade))

    def test_salvar_de_novo_nao_reaplica_no_estoque(self):
        movimentacao = self.movimentar(self.filtro)
        movimentacao.observacao = 'corrigida'
        movimentacao.save()
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.estoque_atual, Decimal('5'))

    def test_estorno_de_entrada_restaura_estoque_custo_e_preco(self):
        entrada = self.movimentar(self.filtro, custo='15')
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.preco_venda, Decimal('30'))
        self.client.post(reverse('estoque:movimentacao_estornar', args=[entrada.pk]), {'motivo': 'Digitei errado'})
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.estoque_atual, Decimal('0'))
        self.assertEqual(self.filtro.preco_custo, Decimal('10'))
        self.assertEqual(self.filtro.preco_venda, Decimal('20'))
        self.assertEqual([m.estorno_de for m in self.listar(tipo='estorno')], [entrada])
        self.assertEqual(self.listar(tipo='saida'), [])
        entrada = MovimentacaoEstoque.objects.get(pk=entrada.pk)
        with self.assertRaises(EstornoInvalido):
            entrada.estornar(usuario=self.admin, motivo='de novo')

    def test_estorno_nao_mexe_no_custo_de_compra_posterior(self):
        errada = self.movimentar(self.filtro, custo='15')
        self.movimentar(self.filtro, custo='18')
        estorno = errada.estornar(usuario=self.admin, motivo='x')
        self.assertIs(estorno.custo_restaurado, False)
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.preco_custo, Decimal('18'))
        self.assertEqual(self.filtro.estoque_atual, Decimal('5'))

    def test_estorno_de_saida_devolve_ao_estoque(self):
        self.movimentar(self.filtro)
        self.movimentar(self.filtro, tipo='saida', quantidade='2').estornar(usuario=self.admin, motivo='x')
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.estoque_atual, Decimal('5'))

    def test_estorno_bloqueado_sem_saldo_sem_motivo_ou_apos_inventario(self):
        entrada = self.movimentar(self.filtro)
        with self.assertRaises(EstornoInvalido):
            entrada.estornar(usuario=self.admin, motivo=' ')
        self.movimentar(self.filtro, tipo='saida', quantidade='3')
        with self.assertRaisesMessage(EstornoInvalido, 'Estoque insuficiente'):
            entrada.estornar(usuario=self.admin, motivo='x')
        self.movimentar(self.filtro, tipo='ajuste', quantidade='20')
        with self.assertRaisesMessage(EstornoInvalido, 'recontado'):
            entrada.estornar(usuario=self.admin, motivo='x')

    def test_mecanico_nao_estorna_e_recepcao_precisa_de_observacao(self):
        entrada = self.movimentar(self.filtro)
        url = reverse('estoque:movimentacao_estornar', args=[entrada.pk])
        self.client.force_login(self.mecanico)
        self.assertNotContains(self.client.get(reverse('estoque:movimentacao_list')), 'modalEstornar')
        self.assertEqual(self.client.post(url, {'motivo': 'x'}).status_code, 403)
        self.client.force_login(self.recepcao)
        self.client.post(url, {'motivo': ' '})
        self.assertFalse(MovimentacaoEstoque.objects.filter(estorno_de=entrada).exists())
        self.client.post(url, {'motivo': 'Digitado em dobro'})
        self.assertTrue(MovimentacaoEstoque.objects.filter(estorno_de=entrada).exists())
