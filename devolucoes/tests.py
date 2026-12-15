from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.urls import reverse
from django.utils import timezone

from estoque.models import EstornoInvalido, Fornecedor, MovimentacaoEstoque
from financeiro.models import Lancamento
from orcamentos.models import TipoServico
from ordens_servico.models import ItemOSPeca, ItemOSServico, OrdemServico
from relatorios.lucro import calcular_lucro_do_mes
from veiculos.models import Marca, Modelo, Veiculo
from vendas.models import VendaInvalida
from vendas.tests import BaseVendaTestCase

from .models import DevolucaoFornecedor, DevolucaoInvalida, DevolucaoPeca


class BaseDevolucaoTestCase(BaseVendaTestCase):
    def devolver(self, item, quantidade='1', condicao='boa', **extras):
        extras.setdefault('forma_pagamento', self.pix)
        return DevolucaoPeca.registrar(
            item=item, quantidade=Decimal(quantidade), condicao=condicao,
            motivo=extras.pop('motivo', 'Cliente desistiu'), usuario=self.admin, **extras,
        )

    def lucro_do_mes(self):
        hoje = timezone.localdate()
        return calcular_lucro_do_mes(hoje.month, hoje.year)


class DevolucaoDeVendaTests(BaseDevolucaoTestCase):
    def test_peca_boa_volta_ao_estoque_com_reembolso_proporcional_ao_desconto(self):
        venda = self.vender([self.item(self.oleo, 2)], desconto=Decimal('9'))
        devolucao = self.devolver(venda.itens.get())

        self.oleo.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('9'))
        self.assertEqual(devolucao.valor, Decimal('40.50'))
        self.assertEqual(devolucao.movimentacao.venda_balcao, venda)
        self.assertEqual(devolucao.lancamento.tipo, 'despesa')
        self.assertEqual(devolucao.lancamento.categoria, 'devolucao')
        self.assertEqual(devolucao.lancamento.valor, Decimal('40.50'))
        self.assertEqual(Lancamento.objects.get(venda_balcao=venda, tipo='receita').valor, Decimal('81.00'))
        self.assertTrue(venda.historico.filter(descricao__contains='Devolução de 1').exists())

    def test_peca_com_defeito_nao_volta_e_vira_perda(self):
        venda = self.vender([self.item(self.oleo, 2)])
        devolucao = self.devolver(venda.itens.get(), condicao='defeito')
        self.oleo.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('8'))
        self.assertIsNone(devolucao.movimentacao)
        lucro = self.lucro_do_mes()
        self.assertEqual(lucro.devolucoes, Decimal('45.00'))
        self.assertEqual(lucro.custo_devolvido, Decimal('0'))
        self.assertEqual(lucro.lucro_liquido, Decimal('-15.00'))
        self.assertEqual(venda.resultado().lucro, Decimal('-15.00'))

    def test_lucro_desconta_reembolso_e_recupera_custo(self):
        venda = self.vender([self.item(self.oleo, 2)])
        self.devolver(venda.itens.get())
        lucro = self.lucro_do_mes()
        self.assertEqual(lucro.faturamento, Decimal('90.00'))
        self.assertEqual(lucro.lucro_liquido, Decimal('15.00'))
        self.assertEqual(lucro.despesas_por_categoria, [])
        self.assertEqual(venda.resultado().lucro, Decimal('15.00'))
        self.assertEqual(sum(p['valor'] for p in lucro.composicao()), Decimal('90.00'))

    def test_devolucao_no_mes_seguinte_nao_muda_o_mes_da_venda(self):
        venda = self.vender([self.item(self.oleo, 2)])
        hoje = timezone.localdate()
        mes_passado = hoje.replace(day=1) - timedelta(days=1)
        Lancamento.objects.filter(venda_balcao=venda).update(data_pagamento=mes_passado)
        antes = calcular_lucro_do_mes(mes_passado.month, mes_passado.year).lucro_liquido
        self.devolver(venda.itens.get())
        self.assertEqual(calcular_lucro_do_mes(mes_passado.month, mes_passado.year).lucro_liquido, antes)
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('-15.00'))

    def test_nao_devolve_mais_que_o_vendido_somando_devolucoes(self):
        item = self.vender([self.item(self.oleo, 2)]).itens.get()
        self.devolver(item)
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(item, '1.001')
        self.devolver(item)
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(item, '0.001')

    def test_valor_acima_do_pago_e_recusado_sem_mexer_no_estoque(self):
        item = self.vender([self.item(self.oleo, 2)]).itens.get()
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(item, valor=Decimal('45.01'))
        self.oleo.refresh_from_db()
        self.assertEqual(self.oleo.estoque_atual, Decimal('8'))

    def test_reembolso_exige_forma_mas_valor_zero_nao(self):
        item = self.vender([self.item(self.oleo, 2)]).itens.get()
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(item, forma_pagamento=None)
        devolucao = self.devolver(item, forma_pagamento=None, valor=Decimal('0'))
        self.assertIsNone(devolucao.lancamento)

    def test_venda_com_devolucao_nao_pode_ser_cancelada_nem_o_contrario(self):
        venda = self.vender([self.item(self.oleo, 2)])
        self.devolver(venda.itens.get())
        with self.assertRaises(VendaInvalida):
            venda.cancelar(usuario=self.admin, motivo='x')
        outra = self.vender([self.item(self.oleo, 1)])
        outra.cancelar(usuario=self.admin, motivo='x')
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(outra.itens.get())


class DevolucaoDeOSTests(BaseDevolucaoTestCase):
    def setUp(self):
        super().setUp()
        marca = Marca.objects.create(nome='Volkswagen')
        modelo = Modelo.objects.create(marca=marca, nome='Gol')
        veiculo = Veiculo.objects.create(
            cliente=self.cliente, marca=marca, modelo=modelo,
            ano_fabricacao=2020, ano_modelo=2021, cor='Prata', placa='ABC1D23',
        )
        self.ordem = OrdemServico.objects.create(
            cliente=self.cliente, veiculo=veiculo, status='em_andamento', defeito_relatado='Barulho',
        )
        self.peca = ItemOSPeca.objects.create(
            ordem_servico=self.ordem, produto=self.oleo, descricao='Óleo',
            quantidade=Decimal('4'), preco_unitario=Decimal('45'),
        )
        self.ordem.recalcular_totais()
        self.client.force_login(self.admin)
        self.url_detalhe = reverse('ordens_servico:os_detalhe', args=[self.ordem.pk])

    def concluir(self):
        self.client.post(reverse('ordens_servico:os_status', args=[self.ordem.pk]), {'status': 'concluida'})
        self.ordem.refresh_from_db()
        self.assertEqual(self.ordem.status, 'concluida')

    def pagar(self, valor):
        self.client.post(
            reverse('ordens_servico:os_pagar', args=[self.ordem.pk]),
            {'valor_pago': valor, 'forma_pagamento': self.pix.pk},
        )

    def test_os_em_andamento_nao_aceita_devolucao(self):
        with self.assertRaises(DevolucaoInvalida):
            self.devolver(self.peca)

    def test_antes_do_pagamento_abate_do_total_e_do_custo(self):
        self.concluir()
        devolucao = self.devolver(self.peca, forma_pagamento=None)
        self.ordem.refresh_from_db()
        self.oleo.refresh_from_db()
        self.assertTrue(devolucao.antes_do_pagamento)
        self.assertIsNone(devolucao.lancamento)
        self.assertEqual(self.ordem.total, Decimal('135.00'))
        self.assertEqual(self.oleo.estoque_atual, Decimal('7'))

        self.pagar('135.00')
        self.assertEqual(self.ordem.resultado().lucro, Decimal('45.00'))
        lucro = self.lucro_do_mes()
        self.assertEqual(lucro.custo_pecas, Decimal('90.00'))
        self.assertEqual(lucro.lucro_liquido, Decimal('45.00'))

    def test_depois_do_pagamento_gera_reembolso(self):
        self.concluir()
        self.pagar('180.00')
        resposta = self.client.post(reverse('devolucoes:os_item', args=[self.peca.pk]), {
            'quantidade': '1', 'condicao': 'boa', 'valor': '45.00',
            'forma_pagamento': self.pix.pk, 'motivo': 'Não serviu',
        }, follow=True)
        self.assertRedirects(resposta, self.url_detalhe)
        self.assertContains(resposta, 'Peças devolvidas')
        self.ordem.refresh_from_db()
        self.assertEqual(self.ordem.total, Decimal('180.00'))
        self.assertEqual(self.ordem.resultado().lucro, Decimal('45.00'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('45.00'))
        self.assertEqual(self.client.get(reverse('relatorios:lucro')).status_code, 200)
        self.assertEqual(self.client.get(reverse('relatorios:lucro_excel')).status_code, 200)

    def test_os_toda_devolvida_sem_pagamento_sai_dos_pendentes(self):
        self.concluir()
        self.devolver(self.peca, '4')
        resposta = self.client.get(reverse('ordens_servico:os_lista'))
        self.assertEqual(resposta.context['pendentes_pagamento'], 0)
        self.assertTrue(resposta.context['ordens'][0].tem_pagamento)
        self.assertEqual(self.lucro_do_mes().qtd_a_receber, 0)

    def test_reembolso_e_recebimento_ficam_travados_no_financeiro(self):
        self.concluir()
        self.pagar('180.00')
        devolucao = self.devolver(self.peca)
        receita = Lancamento.objects.get(ordem_servico=self.ordem, tipo='receita')
        for lancamento in (receita, devolucao.lancamento):
            for rota in ('financeiro:update', 'financeiro:delete'):
                for metodo in (self.client.get, self.client.post):
                    self.assertRedirects(metodo(reverse(rota, args=[lancamento.pk])), self.url_detalhe)
        self.assertEqual(Lancamento.objects.filter(ordem_servico=self.ordem).count(), 2)

    def test_telas_mostram_abatimento(self):
        ItemOSServico.objects.create(
            ordem_servico=self.ordem, tipo_servico=TipoServico.objects.create(nome='Troca'),
            descricao='Troca', quantidade=Decimal('1'), preco_unitario=Decimal('80'),
        )
        self.ordem.recalcular_totais()
        self.concluir()
        self.devolver(self.peca)
        for rota in ('os_detalhe', 'os_imprimir'):
            resposta = self.client.get(reverse(f'ordens_servico:{rota}', args=[self.ordem.pk]))
            self.assertContains(resposta, 'Peças devolvidas')
            self.assertContains(resposta, 'R$ 215,00')
        self.assertEqual(self.client.get(reverse('ordens_servico:os_pdf', args=[self.ordem.pk])).status_code, 200)

    def test_mecanico_nao_devolve_e_recepcao_precisa_de_observacao(self):
        self.concluir()
        self.assertContains(self.client.get(self.url_detalhe), 'data-disponivel="4.000"')
        url = reverse('devolucoes:os_item', args=[self.peca.pk])
        dados = {'quantidade': '1', 'condicao': 'boa', 'motivo': 'Não serviu'}
        self.client.force_login(self.mecanico)
        self.assertNotContains(self.client.get(self.url_detalhe), 'modalDevolver')
        self.assertEqual(self.client.post(url, dados).status_code, 403)
        self.client.force_login(self.recepcao)
        self.assertContains(self.client.get(self.url_detalhe), 'modalDevolver')
        self.client.post(url, {**dados, 'motivo': '   '})
        self.assertFalse(DevolucaoPeca.objects.exists())
        self.client.post(url, dados)
        self.assertEqual(DevolucaoPeca.objects.get().usuario, self.recepcao)


class DevolucaoFornecedorTests(BaseDevolucaoTestCase):
    def setUp(self):
        super().setUp()
        self.alfa = Fornecedor.objects.create(nome='Alfa Peças')
        self.compra = MovimentacaoEstoque.objects.create(
            produto=self.oleo, tipo='entrada', quantidade=Decimal('5'),
            custo_unitario=Decimal('30'), fornecedor=self.alfa,
        )
        self.client.force_login(self.recepcao)

    def enviar(self, quantidade='2'):
        return DevolucaoFornecedor.registrar_da_compra(
            compra=self.compra, fornecedor=self.alfa, quantidade=Decimal(quantidade),
            motivo='Veio errada', usuario=self.recepcao,
        )

    def enviar_garantia(self):
        venda = self.vender([self.item(self.oleo, 1)])
        devolucao = self.devolver(venda.itens.get(), condicao='defeito')
        return venda, DevolucaoFornecedor.registrar_garantia(
            devolucao_cliente=devolucao, fornecedor=self.alfa, motivo='Defeito', usuario=self.recepcao,
        )

    def resolver(self, devolucao, desfecho, **extras):
        return devolucao.resolver(desfecho=desfecho, observacao='Resposta', usuario=self.recepcao, **extras)

    def estoque(self):
        self.oleo.refresh_from_db()
        return self.oleo.estoque_atual

    def test_envio_baixa_estoque_e_respeita_a_compra(self):
        self.enviar('4')
        self.assertEqual(self.estoque(), Decimal('11'))
        with self.assertRaises(DevolucaoInvalida):
            self.enviar('2')
        with self.assertRaises(EstornoInvalido):
            self.compra.estornar(usuario=self.admin, motivo='x')
        with self.assertRaises(EstornoInvalido):
            DevolucaoFornecedor.objects.get().saida.estornar(usuario=self.admin, motivo='x')

    def test_compra_devolvida_em_dinheiro_pelo_custo_nao_vira_lucro_nem_faturamento(self):
        devolucao = self.resolver(self.enviar(), 'dinheiro', valor=Decimal('60'), forma_pagamento=self.pix)
        self.assertEqual(devolucao.lancamento.valor, Decimal('60'))
        lucro = self.lucro_do_mes()
        self.assertEqual(lucro.faturamento, Decimal('0'))
        self.assertEqual(lucro.lucro_liquido, Decimal('0'))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/relatorios/').context['faturamento_mes'], Decimal('0'))
        for rota in ('financeiro:update', 'financeiro:delete'):
            self.assertRedirects(
                self.client.post(reverse(rota, args=[devolucao.lancamento_id])), reverse('devolucoes:fornecedor_lista'),
            )

    def test_ressarcimento_menor_que_o_custo_vira_perda(self):
        self.resolver(self.enviar(), 'credito', valor=Decimal('50'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('-10'))

    def test_recusada_com_e_sem_retorno_ao_estoque(self):
        self.resolver(self.enviar(), 'recusada', voltou_ao_estoque=True)
        self.assertEqual(self.estoque(), Decimal('15'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('0'))
        self.assertEqual(DevolucaoFornecedor.quantidade_devolvivel(self.compra), Decimal('5'))
        self.resolver(self.enviar(), 'recusada')
        self.assertEqual(self.estoque(), Decimal('13'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('-60'))
        self.assertEqual(DevolucaoFornecedor.quantidade_devolvivel(self.compra), Decimal('3'))

    def test_garantia_trocada_compensa_a_perda(self):
        venda, garantia = self.enviar_garantia()
        self.assertEqual(self.estoque(), Decimal('14'))
        self.assertEqual(venda.resultado().lucro, Decimal('-30'))
        self.resolver(garantia, 'troca')
        self.assertEqual(self.estoque(), Decimal('15'))
        self.assertEqual(venda.resultado().lucro, Decimal('0'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('0'))

    def test_garantia_em_dinheiro_compensa_a_perda(self):
        venda, garantia = self.enviar_garantia()
        self.resolver(garantia, 'dinheiro', valor=Decimal('30'), forma_pagamento=self.pix)
        self.assertEqual(self.estoque(), Decimal('14'))
        self.assertEqual(venda.resultado().lucro, Decimal('0'))
        self.assertEqual(self.lucro_do_mes().lucro_liquido, Decimal('0'))

    def test_garantia_recusada_mantem_perda_e_permite_novo_envio(self):
        venda, garantia = self.enviar_garantia()
        with self.assertRaises(DevolucaoInvalida):
            DevolucaoFornecedor.registrar_garantia(
                devolucao_cliente=garantia.devolucao_cliente, fornecedor=self.alfa, motivo='x', usuario=self.admin,
            )
        self.resolver(garantia, 'recusada', voltou_ao_estoque=True)
        self.assertEqual(self.estoque(), Decimal('14'))
        self.assertEqual(venda.resultado().lucro, Decimal('-30'))
        self.assertTrue(DevolucaoPeca.objects.get().pode_ir_ao_fornecedor)

    def test_desfecho_exige_dados_e_so_acontece_uma_vez(self):
        devolucao = self.enviar()
        for dados in ({'desfecho': 'credito'}, {'desfecho': 'dinheiro', 'valor': Decimal('1')}, {'desfecho': 'nada'}):
            with self.assertRaises(DevolucaoInvalida):
                self.resolver(devolucao, **dados)
        self.resolver(devolucao, 'troca')
        with self.assertRaises(DevolucaoInvalida):
            self.resolver(devolucao, 'troca')
        self.assertEqual(self.estoque(), Decimal('15'))

    def test_fluxo_pelas_telas(self):
        lista = reverse('devolucoes:fornecedor_lista')
        url_compra = reverse('devolucoes:fornecedor_da_compra', args=[self.compra.pk])
        self.assertContains(self.client.get(reverse('estoque:movimentacao_list')), url_compra)
        self.assertContains(self.client.get(url_compra), 'Alfa Peças')
        dados = {'fornecedor': self.alfa.pk, 'quantidade': '2', 'motivo': ' '}
        self.assertEqual(self.client.post(url_compra, dados).status_code, 200)
        self.assertEqual(self.client.post(url_compra, {**dados, 'motivo': 'x', 'quantidade': '99'}).status_code, 200)
        self.assertRedirects(self.client.post(url_compra, {**dados, 'motivo': 'Veio errada'}), lista)
        devolucao = DevolucaoFornecedor.objects.get()
        self.client.post(reverse('devolucoes:fornecedor_resolver', args=[devolucao.pk]), {
            'desfecho': 'credito', 'valor': '60.00', 'observacao': 'Vale na próxima',
        })
        resposta = self.client.get(lista, {'situacao': 'credito', 'fornecedor': self.alfa.pk, 'q': '5w30'})
        self.assertContains(resposta, 'Marcar usado')
        self.assertEqual(resposta.context['resumo']['valor_credito'], Decimal('60'))
        url_credito = reverse('devolucoes:fornecedor_usar_credito', args=[devolucao.pk])
        self.client.post(url_credito)
        self.assertEqual(self.client.get(lista).context['resumo']['qtd_credito'], 0)

        venda = self.vender([self.item(self.oleo, 1)])
        garantia = self.devolver(venda.itens.get(), condicao='defeito')
        url_garantia = reverse('devolucoes:fornecedor_garantia', args=[garantia.pk])
        self.assertContains(self.client.get(reverse('vendas:detalhe', args=[venda.pk])), url_garantia)
        self.assertEqual(self.client.get(url_garantia).status_code, 200)
        self.assertRedirects(self.client.post(url_garantia, {'fornecedor': self.alfa.pk, 'motivo': 'Defeito'}), lista)
        self.assertNotContains(self.client.get(reverse('vendas:detalhe', args=[venda.pk])), url_garantia)

    def test_mecanico_nao_acessa(self):
        self.client.force_login(self.mecanico)
        self.assertEqual(self.client.get(reverse('devolucoes:fornecedor_lista')).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('devolucoes:fornecedor_da_compra', args=[self.compra.pk])).status_code, 403,
        )


class LucroPorDiaComDevolucoesTests(BaseDevolucaoTestCase):
    DIA = date(2026, 10, 15)

    def venda_com_devolucao(self):
        venda = self.vender([self.item(self.oleo, 2)])
        devolucao = self.devolver(venda.itens.get())
        Lancamento.objects.filter(venda_balcao=venda).update(data_pagamento=self.DIA, data_competencia=self.DIA)
        DevolucaoPeca.objects.filter(pk=devolucao.pk).update(
            data=datetime(2026, 10, 15, 23, 30, tzinfo=ZoneInfo('America/Sao_Paulo')),
        )
        return venda, devolucao

    def test_reembolso_e_peca_que_voltou_formam_um_item_no_dia_local(self):
        venda, devolucao = self.venda_com_devolucao()
        lucro = calcular_lucro_do_mes(10, 2026)
        [dia] = lucro.por_dia()
        self.assertEqual(dia.data, self.DIA)
        balcao, item_devolucao = dia.itens
        self.assertEqual((balcao.origem, balcao.objeto, balcao.lucro), ('balcao', venda, Decimal('30.00')))
        self.assertEqual(item_devolucao.origem, 'devolucao')
        self.assertEqual(item_devolucao.objeto, devolucao)
        self.assertEqual(item_devolucao.lancamento, devolucao.lancamento)
        self.assertEqual(item_devolucao.recebido, Decimal('-45.00'))
        self.assertEqual(item_devolucao.custo, Decimal('-30.00'))
        self.assertEqual(item_devolucao.lucro, Decimal('-15.00'))
        self.assertEqual(dia.efeito_devolucoes, Decimal('-15.00'))
        self.assertEqual(dia.recebido, Decimal('90.00'))
        self.assertEqual(dia.lucro, lucro.lucro_bruto)

    def test_reembolso_em_outro_dia_fica_separado_e_a_soma_continua_certa(self):
        _, devolucao = self.venda_com_devolucao()
        Lancamento.objects.filter(pk=devolucao.lancamento_id).update(data_pagamento=self.DIA + timedelta(days=1))
        lucro = calcular_lucro_do_mes(10, 2026)
        primeiro, segundo = lucro.por_dia()
        self.assertEqual(primeiro.efeito_devolucoes, Decimal('30.00'))
        self.assertEqual(segundo.efeito_devolucoes, Decimal('-45.00'))
        self.assertEqual(segundo.itens[0].objeto.pk, devolucao.lancamento_id)
        self.assertEqual(primeiro.lucro + segundo.lucro, lucro.lucro_bruto)

    def test_desfecho_do_fornecedor_entra_no_dia(self):
        alfa = Fornecedor.objects.create(nome='Alfa Peças')
        compra = MovimentacaoEstoque.objects.create(
            produto=self.oleo, tipo='entrada', quantidade=Decimal('5'), custo_unitario=Decimal('30'), fornecedor=alfa,
        )
        envio = DevolucaoFornecedor.registrar_da_compra(
            compra=compra, fornecedor=alfa, quantidade=Decimal('2'), motivo='Veio errada', usuario=self.recepcao,
        )
        envio.resolver(desfecho='credito', observacao='Resposta', usuario=self.recepcao, valor=Decimal('50'))
        lucro = self.lucro_do_mes()
        dia = lucro.dia(timezone.localdate())
        [item] = dia.itens
        self.assertEqual((item.origem, item.objeto, item.lucro), ('fornecedor', envio, Decimal('-10.00')))
        self.assertEqual(dia.lucro, lucro.lucro_bruto)
        self.assertEqual(dia.recebido, Decimal('0'))
        self.assertIsNone(dia.margem)
