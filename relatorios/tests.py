from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CustomUser
from clientes.models import Cliente
from estoque.models import Produto
from financeiro.models import FormaPagamento, Lancamento
from orcamentos.models import TipoServico
from ordens_servico.models import ItemOSPeca, ItemOSServico, OrdemServico
from veiculos.models import Marca, Modelo, Veiculo

from .lucro import calcular_lucro_do_mes

DIA = date(2026, 10, 15)


class CenarioLucroTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = CustomUser.objects.create_user(username='admin', password='senha-forte-123', role='admin')
        cls.cliente = Cliente.objects.create(nome='João da Silva', cpf_cnpj='529.982.247-25')
        marca = Marca.objects.create(nome='Volkswagen')
        modelo = Modelo.objects.create(marca=marca, nome='Gol')
        cls.veiculo = Veiculo.objects.create(
            cliente=cls.cliente, marca=marca, modelo=modelo,
            ano_fabricacao=2020, ano_modelo=2021, cor='Prata', placa='ABC1D23',
        )
        cls.tipo_servico = TipoServico.objects.create(nome='Troca de óleo', preco_padrao=Decimal('80'))
        cls.produto = Produto.objects.create(
            codigo='OL-01', nome='Óleo 5W30', preco_custo=Decimal('20'), preco_venda=Decimal('45'),
        )

    def criar_os(self, status='entregue', custo_unitario=Decimal('20'), custo_estimado=False, preco_peca='45'):
        ordem = OrdemServico.objects.create(
            cliente=self.cliente, veiculo=self.veiculo, status=status, defeito_relatado='Barulho',
        )
        ItemOSServico.objects.create(
            ordem_servico=ordem, tipo_servico=self.tipo_servico, descricao='Troca de óleo',
            quantidade=Decimal('1'), preco_unitario=Decimal('80'),
        )
        ItemOSPeca.objects.create(
            ordem_servico=ordem, produto=self.produto, descricao='Óleo 5W30',
            quantidade=Decimal('4'), preco_unitario=Decimal(preco_peca),
            custo_unitario=custo_unitario, custo_estimado=custo_estimado,
        )
        ordem.recalcular_totais()
        return ordem

    def lancar(self, tipo, valor, categoria='servico', ordem=None, taxa='0', data=DIA, status='pago'):
        return Lancamento.objects.create(
            tipo=tipo, categoria=categoria, ordem_servico=ordem, descricao='x', valor=Decimal(valor),
            valor_taxa=Decimal(taxa), data_competencia=data,
            data_pagamento=data if status == 'pago' else None, status=status,
        )

    def montar_cenario(self):
        ordem = self.criar_os()
        self.lancar('receita', '260.00', ordem=ordem, taxa='7.80')
        self.lancar('receita', '100.00', categoria='venda_peca')
        self.lancar('despesa', '50.00', categoria='aluguel')
        self.lancar('despesa', '500.00', categoria='fornecedor')
        self.lancar('despesa', '999.00', categoria='aluguel', data=DIA - timedelta(days=40))
        self.lancar('despesa', '999.00', categoria='salario', status='pendente')
        self.criar_os(status='concluida')
        return ordem


class LucroDoMesTests(CenarioLucroTestCase):
    def test_resultado_em_cascata(self):
        self.montar_cenario()
        lucro = calcular_lucro_do_mes(10, 2026)
        self.assertEqual(lucro.receita_os, Decimal('260.00'))
        self.assertEqual(lucro.receita_sem_os, Decimal('100.00'))
        self.assertEqual(lucro.faturamento, Decimal('360.00'))
        self.assertEqual(lucro.custo_pecas, Decimal('80.00'))
        self.assertEqual(lucro.taxas, Decimal('7.80'))
        self.assertEqual(lucro.lucro_bruto, Decimal('272.20'))
        self.assertEqual(lucro.despesas, Decimal('50.00'))
        self.assertEqual(lucro.lucro_liquido, Decimal('222.20'))
        self.assertEqual(lucro.compras_de_pecas, Decimal('500.00'))

    def test_linha_da_os_e_avisos(self):
        ordem = self.montar_cenario()
        lucro = calcular_lucro_do_mes(10, 2026)
        [linha] = lucro.linhas
        self.assertEqual(linha.ordem, ordem)
        self.assertEqual(linha.lucro, Decimal('172.20'))
        self.assertEqual(linha.margem, Decimal('66.2'))
        self.assertEqual(lucro.qtd_receitas_sem_os, 1)
        self.assertEqual(lucro.qtd_a_receber, 1)
        self.assertEqual(lucro.valor_a_receber, Decimal('260.00'))

    def test_linha_bate_com_o_card_da_os(self):
        ordem = self.montar_cenario()
        [linha] = calcular_lucro_do_mes(10, 2026).linhas
        self.assertEqual(linha.lucro, ordem.resultado().lucro)

    def test_custo_estimado_e_abaixo_do_custo_sinalizados(self):
        estimada = self.criar_os(custo_estimado=True)
        prejuizo = self.criar_os(custo_unitario=Decimal('60'))
        self.lancar('receita', '260.00', ordem=estimada)
        self.lancar('receita', '260.00', ordem=prejuizo)
        lucro = calcular_lucro_do_mes(10, 2026)
        self.assertEqual(lucro.qtd_custo_estimado, 1)
        self.assertEqual(lucro.qtd_abaixo_do_custo, 1)

    def test_mes_sem_movimento(self):
        lucro = calcular_lucro_do_mes(1, 2020)
        self.assertEqual(lucro.faturamento, Decimal('0'))
        self.assertIsNone(lucro.margem_bruta)
        self.assertEqual(lucro.linhas, [])

    def test_quantidade_de_consultas_nao_cresce_com_o_numero_de_os(self):
        def consultas():
            with CaptureQueriesContext(connection) as contexto:
                calcular_lucro_do_mes(10, 2026)
            return len(contexto.captured_queries)

        self.lancar('receita', '260.00', ordem=self.criar_os())
        com_uma = consultas()
        for _ in range(4):
            self.lancar('receita', '260.00', ordem=self.criar_os())
        self.assertEqual(consultas(), com_uma)

    def test_tela_so_para_admin(self):
        self.montar_cenario()
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026})
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, '222,20')
        self.assertContains(resposta, 'Investido em estoque')
        for papel in ('recepcionista', 'mecanico'):
            with self.subTest(papel=papel):
                usuario = CustomUser.objects.create_user(username=papel, password='senha-forte-123', role=papel)
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(reverse('relatorios:lucro')).status_code, 403)

    def test_ordenacao_invalida_cai_no_padrao(self):
        self.montar_cenario()
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026, 'ordem': 'x'})
        self.assertEqual(resposta.context['ordem'], 'margem')

    def test_dashboard_mostra_lucro_do_mes_so_para_admin(self):
        from django.utils import timezone
        ordem = self.criar_os()
        self.lancar('receita', '260.00', ordem=ordem, taxa='7.80', data=timezone.localdate())
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:dashboard'))
        self.assertContains(resposta, 'Lucro do Mês')
        self.assertContains(resposta, '172,20')
        for papel in ('recepcionista', 'mecanico'):
            with self.subTest(papel=papel):
                usuario = CustomUser.objects.create_user(username=papel, password='senha-forte-123', role=papel)
                self.client.force_login(usuario)
                resposta = self.client.get(reverse('relatorios:dashboard'))
                self.assertEqual(resposta.status_code, 200)
                self.assertNotContains(resposta, 'Lucro do Mês')

    def test_os_cancelada_com_receita_tem_custo_zero_no_relatorio_e_no_card(self):
        ordem = self.criar_os(status='cancelada')
        self.lancar('receita', '100.00', ordem=ordem)
        [linha] = calcular_lucro_do_mes(10, 2026).linhas
        self.assertEqual(linha.custo_pecas, Decimal('0'))
        self.assertEqual(linha.lucro, ordem.resultado().lucro)

    def test_composicao_soma_100_por_cento_do_faturamento(self):
        self.montar_cenario()
        partes = calcular_lucro_do_mes(10, 2026).composicao()
        self.assertEqual([p['nome'] for p in partes], ['Peças', 'Taxas de cartão', 'Despesas da oficina', 'Lucro líquido'])
        self.assertEqual(sum(p['valor'] for p in partes), Decimal('360.00'))
        self.assertAlmostEqual(float(sum(p['percentual'] for p in partes)), 100.0, delta=0.2)

    def test_composicao_no_prejuizo_mostra_so_custos(self):
        ordem = self.criar_os()
        self.lancar('receita', '260.00', ordem=ordem)
        self.lancar('despesa', '1000.00', categoria='aluguel')
        lucro = calcular_lucro_do_mes(10, 2026)
        self.assertTrue(lucro.prejuizo)
        self.assertEqual(lucro.valor_prejuizo, Decimal('820.00'))
        partes = lucro.composicao()
        self.assertNotIn('Lucro líquido', [p['nome'] for p in partes])
        self.assertEqual(sum(p['valor'] for p in partes), Decimal('1080.00'))
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026})
        self.assertContains(resposta, 'Mês no prejuízo')
        self.assertContains(resposta, '820,00')

    def test_mes_sem_movimento_nao_mostra_barra(self):
        self.assertEqual(calcular_lucro_do_mes(1, 2020).composicao(), [])
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 1, 'ano': 2020})
        self.assertNotContains(resposta, 'Para onde foi o faturamento')
        self.assertContains(resposta, 'Imprimir / PDF')


class LucroPorDiaTests(CenarioLucroTestCase):
    def test_cada_dia_separado_por_origem_com_acumulado(self):
        ordem = self.criar_os()
        self.lancar('receita', '260.00', ordem=ordem, taxa='7.80')
        self.lancar('receita', '100.00', categoria='venda_peca', taxa='2.00', data=DIA + timedelta(days=1))
        primeiro, segundo = calcular_lucro_do_mes(10, 2026).por_dia()

        self.assertEqual(primeiro.data, DIA)
        self.assertEqual(primeiro.lucro_os, Decimal('172.20'))
        self.assertEqual(primeiro.lucro, Decimal('172.20'))
        self.assertEqual(primeiro.recebido, Decimal('260.00'))
        self.assertEqual(primeiro.margem, Decimal('66.2'))
        self.assertEqual(primeiro.itens[0].objeto, ordem)
        self.assertEqual(primeiro.acumulado, Decimal('172.20'))

        self.assertEqual(segundo.data, DIA + timedelta(days=1))
        self.assertEqual(segundo.lucro_avulsas, Decimal('98.00'))
        self.assertEqual(segundo.qtd_sem_custo, 1)
        self.assertEqual(segundo.lucro_os, Decimal('0'))
        self.assertEqual(segundo.acumulado, Decimal('270.20'))
        self.assertEqual(
            [(parte['nome'], parte['quantidade'], parte['lucro']) for parte in segundo.por_origem()],
            [('Receitas avulsas', 1, Decimal('98.00'))],
        )

    def test_despesas_da_oficina_ficam_fora_do_dia(self):
        self.montar_cenario()
        lucro = calcular_lucro_do_mes(10, 2026)
        [dia] = lucro.por_dia()
        self.assertEqual(dia.lucro, lucro.lucro_bruto)
        self.assertNotEqual(dia.lucro, lucro.lucro_liquido)
        self.assertEqual({item.origem for item in dia.itens}, {'os', 'avulsa'})

    def test_soma_dos_dias_bate_com_o_lucro_bruto_do_mes(self):
        self.montar_cenario()
        for dias_depois, valor in ((3, '150.00'), (9, '80.00')):
            self.lancar('receita', valor, ordem=self.criar_os(), taxa='1.50', data=DIA + timedelta(days=dias_depois))
        self.lancar('receita', '40.00', categoria='servico', data=DIA + timedelta(days=9))
        lucro = calcular_lucro_do_mes(10, 2026)
        dias = lucro.por_dia()
        self.assertEqual(len(dias), 3)
        self.assertEqual(sum((dia.lucro for dia in dias), Decimal('0')), lucro.lucro_bruto)
        self.assertEqual(dias[-1].acumulado, lucro.lucro_bruto)
        self.assertEqual(sum(len(dia.itens) for dia in dias), len(lucro.itens_do_dia))

    def test_dia_sem_movimento(self):
        self.montar_cenario()
        lucro = calcular_lucro_do_mes(10, 2026)
        self.assertIsNone(lucro.dia(DIA + timedelta(days=1)))
        self.assertEqual(lucro.dia(DIA).data, DIA)
        self.assertEqual(calcular_lucro_do_mes(1, 2020).por_dia(), [])


class TelaLucroPorDiaTests(CenarioLucroTestCase):
    def abrir(self, **params):
        self.client.force_login(self.admin)
        return self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026, **params})

    def test_secao_mostra_dias_origens_e_detalhe_com_links(self):
        ordem = self.montar_cenario()
        avulsa = Lancamento.objects.get(categoria='venda_peca')
        resposta = self.abrir()
        self.assertContains(resposta, 'Lucro por dia')
        self.assertEqual([dia.data for dia in resposta.context['dias']], [DIA])
        self.assertContains(resposta, 'id="detalhe-2026-10-15"')
        self.assertContains(resposta, reverse('ordens_servico:os_detalhe', args=[ordem.pk]))
        self.assertContains(resposta, reverse('financeiro:update', args=[avulsa.pk]))
        self.assertContains(resposta, 'sem custo de peça')
        self.assertContains(resposta, '<th class="text-end">Avulsas</th>', html=False)
        self.assertNotContains(resposta, '<th class="text-end">Balcão</th>', html=False)
        self.assertContains(resposta, 'class="collapse"')

    def test_parametro_dia_abre_o_detalhe(self):
        self.montar_cenario()
        self.assertContains(self.abrir(dia='2026-10-15'), 'class="collapse show"')
        self.assertNotContains(self.abrir(dia='lixo'), 'class="collapse show"')

    def test_mes_sem_movimento_nao_mostra_a_secao(self):
        resposta = self.abrir(mes=1, ano=2020)
        self.assertNotContains(resposta, 'Lucro por dia')

    def test_excel_tem_abas_por_dia_que_batem_com_o_calculo(self):
        from io import BytesIO
        from openpyxl import load_workbook

        self.montar_cenario()
        self.lancar('receita', '40.00', categoria='servico', data=DIA + timedelta(days=2))
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro_excel'), {'mes': 10, 'ano': 2026})
        livro = load_workbook(BytesIO(resposta.content))
        por_dia = livro['Por dia']
        self.assertEqual(por_dia['A6'].value.date(), DIA)
        self.assertAlmostEqual(por_dia['G6'].value, 272.20, places=2)
        self.assertAlmostEqual(por_dia['I7'].value, 312.20, places=2)
        self.assertEqual(por_dia['A8'].value, 'Total do mês')
        self.assertEqual(por_dia['G8'].value, '=SUM(G6:G7)')
        detalhe = livro['Detalhe por dia']
        origens = [detalhe.cell(row=linha, column=2).value for linha in range(6, 9)]
        self.assertEqual(origens, ['Ordens de serviço', 'Receitas avulsas', 'Receitas avulsas'])
        self.assertEqual(detalhe['I7'].value, 'sem custo de peça')
        self.assertEqual(detalhe['A9'].value, 'Total do mês')


class CardLucroDeHojeTests(CenarioLucroTestCase):
    def abrir_dashboard(self, hoje, usuario=None):
        self.client.force_login(usuario or self.admin)
        with patch('relatorios.views.timezone.localdate', return_value=hoje):
            return self.client.get(reverse('relatorios:dashboard'))

    def test_mostra_hoje_ontem_e_acumulado_com_link_para_o_dia(self):
        self.lancar('receita', '260.00', ordem=self.criar_os(), taxa='7.80')
        self.lancar('receita', '100.00', categoria='venda_peca', data=DIA - timedelta(days=1))
        self.lancar('despesa', '50.00', categoria='aluguel')
        resposta = self.abrir_dashboard(DIA)
        self.assertEqual(resposta.context['lucro_hoje'].lucro, Decimal('172.20'))
        self.assertEqual(resposta.context['lucro_ontem'].lucro, Decimal('100.00'))
        self.assertContains(resposta, 'Lucro de Hoje · 15/10')
        self.assertContains(resposta, 'R$ 172,20')
        self.assertContains(resposta, 'Ordens de serviço R$ 172,20')
        self.assertContains(resposta, 'R$ 272,20')
        self.assertContains(resposta, 'R$ 222,20')
        self.assertContains(resposta, 'bruto R$ 272,20 − despesas R$ 50,00')
        self.assertNotContains(resposta, 'Lucro Bruto do Mês')
        self.assertContains(resposta, f'{reverse("relatorios:lucro")}?mes=10&ano=2026&dia=2026-10-15#lucro-por-dia')

    def test_dia_sem_movimento(self):
        resposta = self.abrir_dashboard(DIA)
        self.assertIsNone(resposta.context['lucro_hoje'])
        self.assertContains(resposta, 'Nenhum recebimento nem devolução registrados hoje.')

    def test_no_dia_primeiro_ontem_vem_do_mes_anterior(self):
        self.lancar('receita', '100.00', categoria='servico', data=date(2026, 9, 30))
        resposta = self.abrir_dashboard(date(2026, 10, 1))
        self.assertEqual(resposta.context['lucro_ontem'].lucro, Decimal('100.00'))
        self.assertEqual(resposta.context['lucro_mes'].lucro_bruto, Decimal('0'))

    def test_so_admin_ve_o_card(self):
        self.lancar('receita', '260.00', ordem=self.criar_os())
        recepcao = CustomUser.objects.create_user(username='recepcao', password='senha-forte-123', role='recepcionista')
        resposta = self.abrir_dashboard(DIA, recepcao)
        self.assertNotContains(resposta, 'Lucro de Hoje')
        self.assertNotIn('lucro_hoje', resposta.context)


class KpiAReceberTests(CenarioLucroTestCase):
    def test_recepcao_ve_o_valor_das_os_prontas_sem_pagamento_com_link_para_a_lista(self):
        self.criar_os(status='concluida')
        self.criar_os(status='entregue')
        paga = self.criar_os(status='entregue')
        self.lancar('receita', '260.00', ordem=paga)
        self.criar_os(status='em_andamento')
        recepcao = CustomUser.objects.create_user(username='recepcao', password='senha-forte-123', role='recepcionista')
        self.client.force_login(recepcao)
        resposta = self.client.get(reverse('relatorios:dashboard'))
        self.assertEqual(resposta.context['valor_a_receber'], Decimal('520.00'))
        self.assertEqual(resposta.context['qtd_a_receber'], 2)
        self.assertContains(resposta, 'A Receber')
        self.assertContains(resposta, '2 OS prontas sem pagamento')
        self.assertContains(resposta, f'{reverse("ordens_servico:os_lista")}?sem_pagamento=1')
        self.assertNotContains(resposta, 'Lucro do Mês')

    def test_mesma_regra_no_dashboard_no_lucro_e_na_lista_de_os(self):
        self.criar_os(status='concluida')
        self.client.force_login(self.admin)
        dashboard = self.client.get(reverse('relatorios:dashboard')).context
        lista = self.client.get(reverse('ordens_servico:os_lista')).context
        lucro = calcular_lucro_do_mes(10, 2026)
        self.assertEqual(dashboard['qtd_a_receber'], lista['pendentes_pagamento'])
        self.assertEqual(dashboard['qtd_a_receber'], lucro.qtd_a_receber)
        self.assertEqual(dashboard['valor_a_receber'], lucro.valor_a_receber)


class ExportarLucroExcelTests(CenarioLucroTestCase):
    def baixar(self, usuario=None, **params):
        from io import BytesIO
        from openpyxl import load_workbook
        self.client.force_login(usuario or self.admin)
        resposta = self.client.get(reverse('relatorios:lucro_excel'), {'mes': 10, 'ano': 2026, **params})
        livro = load_workbook(BytesIO(resposta.content)) if resposta.status_code == 200 else None
        return resposta, livro

    def valores(self, aba):
        return {aba.cell(row=r, column=1).value: aba.cell(row=r, column=2).value for r in range(1, aba.max_row + 1)}

    def test_arquivo_e_resumo_batem_com_o_calculo(self):
        self.montar_cenario()
        resposta, livro = self.baixar()
        self.assertEqual(
            resposta['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        self.assertEqual(resposta['Content-Disposition'], 'attachment; filename="lucratividade_2026-10.xlsx"')
        self.assertEqual(livro.sheetnames, ['Resumo', 'Lucro por OS', 'Por dia', 'Detalhe por dia', 'Avisos'])
        resumo = self.valores(livro['Resumo'])
        self.assertEqual(resumo['Faturamento'], 360.0)
        self.assertEqual(resumo['(−) Custo das peças'], -80.0)
        self.assertAlmostEqual(resumo['Lucro bruto'], 272.20, places=2)
        self.assertEqual(resumo['Aluguel'], -50.0)
        self.assertAlmostEqual(resumo['Lucro líquido'], 222.20, places=2)
        self.assertEqual(resumo['Investido em estoque (compras de peças pagas no mês)'], 500.0)

    def test_aba_de_os_tem_valores_numericos_e_total_com_formula(self):
        ordem = self.montar_cenario()
        _, livro = self.baixar()
        aba = livro['Lucro por OS']
        self.assertEqual(aba['A6'].value, f'OS-{ordem.numero}')
        self.assertEqual(aba['B6'].value, 'João da Silva')
        self.assertEqual(aba['D6'].value, 260.0)
        self.assertAlmostEqual(aba['G6'].value, 172.20, places=2)
        self.assertAlmostEqual(aba['H6'].value, 0.662, places=3)
        self.assertEqual(aba['D6'].number_format, '"R$" #,##0.00;[Red]-"R$" #,##0.00')
        self.assertEqual(aba['A7'].value, 'Total das OS')
        self.assertEqual(aba['G7'].value, '=SUM(G6:G6)')
        self.assertEqual(aba.freeze_panes, 'A6')

    def test_respeita_a_ordenacao_da_tela(self):
        primeira = self.criar_os(custo_unitario=Decimal('60'))
        segunda = self.criar_os()
        self.lancar('receita', '260.00', ordem=primeira)
        self.lancar('receita', '260.00', ordem=segunda)
        _, livro = self.baixar(ordem='lucro')
        self.assertEqual(livro['Lucro por OS']['A6'].value, f'OS-{segunda.numero}')
        _, livro = self.baixar(ordem='margem')
        self.assertEqual(livro['Lucro por OS']['A6'].value, f'OS-{primeira.numero}')

    def test_mes_sem_movimento_e_sem_avisos(self):
        _, livro = self.baixar(mes=1, ano=2020)
        self.assertEqual(livro.sheetnames, ['Resumo', 'Lucro por OS'])
        self.assertIn('Nenhuma OS recebida', livro['Lucro por OS']['A6'].value)

    def test_prejuizo_aparece_no_resumo(self):
        ordem = self.criar_os()
        self.lancar('receita', '260.00', ordem=ordem)
        self.lancar('despesa', '1000.00', categoria='aluguel')
        _, livro = self.baixar()
        textos = [c.value for linha in livro['Resumo'].iter_rows() for c in linha if isinstance(c.value, str)]
        self.assertTrue(any('Mês no prejuízo' in t and '820,00' in t for t in textos))

    def test_so_admin_exporta(self):
        for papel in ('recepcionista', 'mecanico'):
            with self.subTest(papel=papel):
                usuario = CustomUser.objects.create_user(username=papel, password='senha-forte-123', role=papel)
                resposta, _ = self.baixar(usuario)
                self.assertEqual(resposta.status_code, 403)

    def test_tela_tem_botao_de_exportar_com_o_mes_e_a_ordem(self):
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026, 'ordem': 'lucro'})
        self.assertContains(resposta, f'{reverse("relatorios:lucro_excel")}?mes=10&ano=2026&ordem=lucro')


class PaginacaoLucroPorOSTests(CenarioLucroTestCase):
    def setUp(self):
        self.ordens = []
        for _ in range(25):
            ordem = self.criar_os()
            self.lancar('receita', '260.00', ordem=ordem)
            self.ordens.append(ordem)
        self.client.force_login(self.admin)

    def pagina(self, **params):
        return self.client.get(reverse('relatorios:lucro'), {'mes': 10, 'ano': 2026, 'ordem': 'data', **params})

    def test_vinte_por_pagina_e_total_de_todas_as_paginas(self):
        primeira = self.pagina()
        self.assertEqual(len(primeira.context['page_obj']), 20)
        self.assertContains(primeira, 'Mostrando 1–20 de 25 OS')
        self.assertContains(primeira, '(todas as páginas)')
        self.assertContains(primeira, '6.500,00')
        segunda = self.pagina(page=2)
        self.assertEqual(len(segunda.context['page_obj']), 5)
        tabela_os = segunda.content.decode().split('Lucro por OS', 1)[1]
        self.assertIn(f'OS-{self.ordens[-1].numero}', tabela_os)
        self.assertNotIn(f'>OS-{self.ordens[0].numero}<', tabela_os)

    def test_links_de_pagina_mantem_mes_ano_e_ordem(self):
        self.assertContains(self.pagina(), 'href="?mes=10&amp;ano=2026&amp;ordem=data&amp;page=2"')

    def test_pagina_invalida_nao_quebra(self):
        self.assertEqual(self.pagina(page='abc').context['page_obj'].number, 1)
        self.assertEqual(self.pagina(page=99).context['page_obj'].number, 2)

    def test_poucas_os_nao_mostram_paginacao(self):
        resposta = self.client.get(reverse('relatorios:lucro'), {'mes': 1, 'ano': 2020})
        self.assertNotContains(resposta, 'aria-label="Paginação"')

    def test_excel_continua_com_todas_as_os(self):
        from io import BytesIO
        from openpyxl import load_workbook
        resposta = self.client.get(reverse('relatorios:lucro_excel'), {'mes': 10, 'ano': 2026, 'page': 2})
        aba = load_workbook(BytesIO(resposta.content))['Lucro por OS']
        self.assertEqual(aba['A31'].value, 'Total das OS')
        self.assertEqual(aba['D31'].value, '=SUM(D6:D30)')


class PaginacaoFaturamentoTests(CenarioLucroTestCase):
    def setUp(self):
        for _ in range(25):
            self.lancar('receita', '100.00')
        self.client.force_login(self.admin)

    def pagina(self, **params):
        return self.client.get(reverse('relatorios:faturamento'), {'mes': 10, 'ano': 2026, 'tipo': 'receita', **params})

    def test_vinte_por_pagina_e_kpis_de_todos_os_lancamentos(self):
        primeira = self.pagina()
        self.assertEqual(len(primeira.context['lancamentos']), 20)
        self.assertEqual(primeira.context['count_lancamentos'], 25)
        self.assertEqual(primeira.context['rec_pagas'], Decimal('2500.00'))
        self.assertContains(primeira, 'Mostrando 1–20 de 25 lançamentos')
        self.assertEqual(len(self.pagina(page=2).context['lancamentos']), 5)

    def test_links_de_pagina_mantem_os_filtros(self):
        self.assertContains(self.pagina(), 'href="?mes=10&amp;ano=2026&amp;tipo=receita&amp;page=2"')

    def test_pagina_invalida_nao_quebra(self):
        self.assertEqual(self.pagina(page='abc').context['page_obj'].number, 1)
        self.assertEqual(self.pagina(page=99).context['page_obj'].number, 2)

    def test_poucos_lancamentos_nao_mostram_paginacao(self):
        resposta = self.client.get(reverse('relatorios:faturamento'), {'mes': 1, 'ano': 2020})
        self.assertNotContains(resposta, 'aria-label="Paginação"')


class RecebimentosPorFormaTests(CenarioLucroTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.pix = FormaPagamento.objects.create(nome='PIX', taxa=Decimal('0.30'))
        cls.credito = FormaPagamento.objects.create(nome='Crédito', taxa=Decimal('2.20'))

    def setUp(self):
        self.client.force_login(self.admin)

    def receber(self, valor, forma, taxa='0', data=DIA, status='pago', tipo='receita'):
        lancamento = self.lancar(tipo, valor, taxa=taxa, data=data, status=status)
        lancamento.forma_pagamento = forma
        lancamento.save()
        return lancamento

    def abrir(self, **params):
        return self.client.get(reverse('relatorios:faturamento'), {'mes': 10, 'ano': 2026, **params})

    def test_valores_percentuais_e_total_igual_ao_kpi(self):
        self.receber('600.00', self.pix, taxa='1.80')
        self.receber('300.00', self.pix, taxa='0.90')
        self.receber('100.00', self.credito, taxa='2.20')
        resposta = self.abrir()
        linhas = resposta.context['recebimentos_por_forma']
        self.assertEqual([l['forma'] for l in linhas], ['PIX', 'Crédito'])
        pix, credito = linhas
        self.assertEqual((pix['quantidade'], pix['valor'], pix['taxa'], pix['liquido']),
                         (2, Decimal('900.00'), Decimal('2.70'), Decimal('897.30')))
        self.assertEqual((pix['percentual'], credito['percentual']), (Decimal('90.0'), Decimal('10.0')))
        self.assertEqual(sum(l['valor'] for l in linhas), resposta.context['rec_pagas'])
        self.assertEqual(resposta.context['qtd_recebimentos'], 3)
        self.assertEqual(resposta.context['liquido_recebido'], Decimal('995.10'))
        self.assertContains(resposta, '--peso: 90.0;')
        self.assertContains(resposta, '90,0%')

    def test_sem_forma_aparece_como_nao_informada_por_ultimo(self):
        self.receber('900.00', None)
        self.receber('100.00', self.pix)
        resposta = self.abrir()
        linhas = resposta.context['recebimentos_por_forma']
        self.assertEqual([l['forma'] for l in linhas], ['PIX', None])
        self.assertEqual(linhas[1]['percentual'], Decimal('90.0'))
        self.assertContains(resposta, 'Não informada')

    def test_cada_forma_tem_cor_fixa_e_icone_pelo_nome(self):
        self.receber('900.00', self.pix)
        self.receber('100.00', self.credito)
        self.receber('50.00', None)
        resposta = self.abrir()
        pix, credito, sem_forma = resposta.context['recebimentos_por_forma']
        self.assertEqual(pix['cor'], self.pix.aparencia['cor'])
        self.assertNotEqual(pix['cor'], credito['cor'])
        self.assertEqual((pix['icone'], credito['icone']), ('bi-qr-code', 'bi-credit-card'))
        self.assertEqual((sem_forma['cor'], sem_forma['icone']), ('#adb5bd', 'bi-question-circle'))
        self.assertContains(resposta, f'--cor: {self.pix.aparencia["cor"]}')

    def test_ignora_pendentes_despesas_e_outros_meses(self):
        self.receber('100.00', self.pix)
        self.receber('500.00', self.pix, status='pendente')
        self.receber('700.00', self.credito, tipo='despesa')
        self.receber('800.00', self.credito, data=DIA - timedelta(days=40))
        linhas = self.abrir().context['recebimentos_por_forma']
        self.assertEqual([(l['forma'], l['valor']) for l in linhas], [('PIX', Decimal('100.00'))])

    def test_filtros_da_tabela_nao_mudam_o_card(self):
        self.receber('100.00', self.pix)
        resposta = self.abrir(tipo='despesa', status='pendente')
        self.assertEqual(len(resposta.context['recebimentos_por_forma']), 1)

    def test_mes_sem_recebimentos(self):
        resposta = self.client.get(reverse('relatorios:faturamento'), {'mes': 1, 'ano': 2020})
        self.assertEqual(resposta.context['recebimentos_por_forma'], [])
        self.assertContains(resposta, 'Nenhum recebimento neste mês.')


class CenarioProdutosTestCase(CenarioLucroTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from estoque.models import Categoria
        from financeiro.models import FormaPagamento
        cls.lubrificantes = Categoria.objects.create(nome='Lubrificantes')
        cls.filtros = Categoria.objects.create(nome='Filtros')
        cls.produto.categoria = cls.lubrificantes
        cls.produto.save()
        cls.filtro = Produto.objects.create(
            codigo='FI-01', nome='Filtro de óleo', categoria=cls.filtros,
            preco_custo=Decimal('15'), preco_venda=Decimal('35'), estoque_atual=Decimal('20'),
        )
        cls.pix = FormaPagamento.objects.create(nome='Pix')

    def setUp(self):
        from django.utils import timezone
        self.hoje = timezone.localdate()
        self.inicio_mes = self.hoje.replace(day=1)
        Produto.objects.filter(pk=self.produto.pk).update(estoque_atual=Decimal('50'))
        self.produto.refresh_from_db()

    def os_com(self, pecas, servico='80', desconto='0', status='entregue'):
        ordem = OrdemServico.objects.create(
            cliente=self.cliente, veiculo=self.veiculo, status=status, defeito_relatado='Revisão',
            desconto_valor=Decimal(desconto),
        )
        if Decimal(servico):
            ItemOSServico.objects.create(
                ordem_servico=ordem, tipo_servico=self.tipo_servico, descricao='Serviço',
                quantidade=Decimal('1'), preco_unitario=Decimal(servico),
            )
        for produto, quantidade, preco, custo in pecas:
            ItemOSPeca.objects.create(
                ordem_servico=ordem, produto=produto, descricao=produto.nome,
                quantidade=Decimal(quantidade), preco_unitario=Decimal(preco),
                custo_unitario=None if custo is None else Decimal(custo),
                custo_estimado=custo is None,
            )
        ordem.recalcular_totais()
        ordem.refresh_from_db()
        return ordem

    def pagar(self, ordem, data=None):
        return self.lancar('receita', str(ordem.total), ordem=ordem, data=data or self.hoje)

    def vender(self, itens, **extras):
        from vendas.models import ItemDaVenda, VendaBalcao
        return VendaBalcao.registrar(
            itens=[
                ItemDaVenda(produto=produto, descricao='', quantidade=Decimal(qtd), preco_unitario=Decimal(preco))
                for produto, qtd, preco in itens
            ],
            forma_pagamento=self.pix, usuario=self.admin, **extras,
        )

    def devolver(self, item, quantidade, condicao='boa', **extras):
        from devolucoes.models import DevolucaoPeca
        return DevolucaoPeca.registrar(
            item=item, quantidade=Decimal(quantidade), condicao=condicao, motivo='Cliente desistiu',
            usuario=self.admin, **extras,
        )

    def calcular(self, **filtros):
        from .produtos import calcular_produtos
        return calcular_produtos(self.inicio_mes, self.hoje, **filtros)


class RelatorioProdutosTests(CenarioProdutosTestCase):
    def test_ratear_fecha_os_centavos_no_maior_item(self):
        from .produtos import ratear
        self.assertEqual(ratear(Decimal('10'), [Decimal('1')] * 3), [Decimal('3.34'), Decimal('3.33'), Decimal('3.33')])
        self.assertEqual(sum(ratear(Decimal('7.77'), [Decimal('33.33'), Decimal('10'), Decimal('0.01')])), Decimal('7.77'))
        self.assertEqual(ratear(Decimal('5'), [ZERO_DECIMAL, ZERO_DECIMAL]), [ZERO_DECIMAL, ZERO_DECIMAL])

    def test_desconto_da_os_e_rateado_entre_servico_e_pecas(self):
        ordem = self.os_com([(self.produto, '4', '45', '20')], servico='80', desconto='26')
        self.pagar(ordem)
        [linha] = self.calcular().linhas()
        self.assertEqual((linha.receita_bruta, linha.desconto, linha.receita_liquida), (Decimal('180'), Decimal('18.00'), Decimal('162.00')))
        self.assertEqual((linha.quantidade_liquida, linha.custo_liquido, linha.lucro), (Decimal('4'), Decimal('80.00'), Decimal('82.00')))
        self.assertEqual(linha.margem, Decimal('50.6'))
        self.assertEqual(linha.qtd_vendas, 1)

    def test_so_entra_os_paga_no_periodo_e_nao_cancelada(self):
        self.os_com([(self.produto, '1', '45', '20')])
        self.pagar(self.os_com([(self.produto, '1', '45', '20')]), data=self.inicio_mes - timedelta(days=1))
        self.pagar(self.os_com([(self.produto, '1', '45', '20')], status='cancelada'))
        pendente = self.os_com([(self.produto, '1', '45', '20')])
        self.lancar('receita', str(pendente.total), ordem=pendente, status='pendente')
        self.assertEqual(self.calcular().qtd_produtos, 0)

    def test_desconto_percentual_do_balcao_fecha_com_o_total_da_venda(self):
        venda = self.vender(
            [(self.produto, '1', '33.33'), (self.filtro, '3', '35')], desconto_percentual=Decimal('12.5'),
        )
        relatorio = self.calcular()
        self.assertEqual(relatorio.receita_liquida, venda.total)
        self.assertEqual(relatorio.desconto, venda.desconto_valor)
        self.assertEqual(relatorio.receita_balcao, venda.total)
        self.assertEqual(relatorio.qtd_produtos, 2)

    def test_devolucao_antes_do_pagamento_abate_quantidade_receita_e_custo(self):
        ordem = self.os_com([(self.produto, '4', '45', '20')], status='concluida')
        self.devolver(ordem.itens_peca.get(), '1')
        ordem.refresh_from_db()
        self.pagar(ordem)
        [linha] = self.calcular().linhas()
        self.assertEqual((linha.quantidade_liquida, linha.abatido, linha.receita_liquida), (Decimal('3'), Decimal('45.00'), Decimal('135.00')))
        self.assertEqual((linha.custo_liquido, linha.lucro), (Decimal('60.00'), Decimal('75.00')))

    def test_peca_com_defeito_antes_do_pagamento_continua_como_custo(self):
        ordem = self.os_com([(self.produto, '4', '45', '20')], status='concluida')
        self.devolver(ordem.itens_peca.get(), '1', condicao='defeito')
        ordem.refresh_from_db()
        self.pagar(ordem)
        [linha] = self.calcular().linhas()
        self.assertEqual((linha.quantidade_liquida, linha.receita_liquida, linha.custo_liquido), (Decimal('3'), Decimal('135.00'), Decimal('80.00')))

    def test_devolucao_depois_do_pagamento_reembolsa_e_so_recupera_custo_se_boa(self):
        venda = self.vender([(self.produto, '3', '45')])
        item = venda.itens.get()
        self.devolver(item, '1', forma_pagamento=self.pix)
        self.devolver(item, '1', condicao='defeito', forma_pagamento=self.pix)
        [linha] = self.calcular().linhas()
        self.assertEqual((linha.quantidade, linha.quantidade_devolvida, linha.quantidade_liquida), (Decimal('3'), Decimal('2'), Decimal('1')))
        self.assertEqual((linha.devolvido, linha.receita_liquida), (Decimal('90.00'), Decimal('45.00')))
        self.assertEqual((linha.custo, linha.custo_recuperado, linha.custo_liquido), (Decimal('60.00'), Decimal('20.00'), Decimal('40.00')))

    def test_bate_com_o_relatorio_de_lucro_do_mes(self):
        from devolucoes.models import DevolucaoPeca
        com_desconto = self.os_com([(self.produto, '4', '45', '20'), (self.filtro, '1', '35', '15')], desconto='31.17')
        self.pagar(com_desconto)
        abatida = self.os_com([(self.produto, '2', '45', '20'), (self.filtro, '2', '35', '15')], status='concluida')
        self.devolver(abatida.itens_peca.get(produto=self.filtro), '1', condicao='defeito')
        abatida.refresh_from_db()
        self.pagar(abatida)
        self.pagar(self.os_com([(self.produto, '9', '45', '20')], status='cancelada'))
        self.pagar(self.os_com([(self.filtro, '1', '35', None)]))
        venda = self.vender([(self.produto, '2', '45'), (self.filtro, '1', '30')], desconto_percentual=Decimal('7'))
        self.devolver(venda.itens.get(produto=self.produto), '1', forma_pagamento=self.pix)
        self.devolver(com_desconto.itens_peca.get(produto=self.filtro), '1', condicao='defeito', forma_pagamento=self.pix)
        cancelada = self.vender([(self.filtro, '1', '35')])
        cancelada.cancelar(usuario=self.admin, motivo='Engano')
        self.assertEqual(DevolucaoPeca.objects.count(), 3)

        produtos = self.calcular()
        lucro = calcular_lucro_do_mes(self.hoje.month, self.hoje.year)
        self.assertEqual(produtos.custo_liquido, lucro.custo_pecas - lucro.custo_devolvido)
        self.assertEqual(produtos.devolvido, lucro.devolucoes)
        self.assertEqual(produtos.receita_balcao, lucro.receita_balcao)
        self.assertEqual(produtos.qtd_custo_estimado, 1)

    def test_filtros_de_origem_categoria_e_busca(self):
        self.pagar(self.os_com([(self.produto, '1', '45', '20')]))
        self.vender([(self.filtro, '1', '35')])
        nomes = lambda relatorio: [linha.produto.nome for linha in relatorio.linhas()]
        self.assertEqual(nomes(self.calcular(origem='os')), ['Óleo 5W30'])
        self.assertEqual(nomes(self.calcular(origem='balcao')), ['Filtro de óleo'])
        self.assertEqual(nomes(self.calcular(categoria=str(self.filtros.pk))), ['Filtro de óleo'])
        self.assertEqual(nomes(self.calcular(busca='ol-01')), ['Óleo 5W30'])
        self.assertEqual(nomes(self.calcular(busca='nada')), [])

    def test_ordenacao_e_resumo_por_categoria(self):
        self.pagar(self.os_com([(self.produto, '1', '45', '20'), (self.filtro, '5', '22', '15')]))
        relatorio = self.calcular()
        self.assertEqual([l.produto.nome for l in relatorio.linhas('lucro')], ['Filtro de óleo', 'Óleo 5W30'])
        self.assertEqual([l.produto.nome for l in relatorio.linhas('margem')], ['Óleo 5W30', 'Filtro de óleo'])
        self.assertEqual([l.produto.nome for l in relatorio.linhas('inexistente')], ['Filtro de óleo', 'Óleo 5W30'])
        filtros, lubrificantes = relatorio.por_categoria()
        self.assertEqual((filtros['nome'], filtros['lucro'], filtros['quantidade']), ('Filtros', Decimal('35'), Decimal('5')))
        self.assertEqual((lubrificantes['nome'], lubrificantes['lucro']), ('Lubrificantes', Decimal('25')))

    def test_sinaliza_custo_estimado_e_venda_abaixo_do_custo(self):
        self.pagar(self.os_com([(self.produto, '1', '45', None), (self.filtro, '1', '10', '15')]))
        relatorio = self.calcular()
        self.assertEqual((relatorio.qtd_custo_estimado, relatorio.qtd_abaixo_do_custo), (1, 1))
        self.assertTrue(relatorio.linhas_por_produto[self.produto.pk].custo_estimado)

    def test_periodo_sem_vendas(self):
        relatorio = self.calcular()
        self.assertEqual((relatorio.qtd_produtos, relatorio.lucro), (0, ZERO_DECIMAL))
        self.assertIsNone(relatorio.margem)
        self.assertEqual(relatorio.por_categoria(), [])

    def test_quantidade_de_consultas_nao_cresce_com_o_volume(self):
        def consultas():
            with CaptureQueriesContext(connection) as contexto:
                relatorio = self.calcular()
                [linha.produto.categoria for linha in relatorio.linhas()]
                relatorio.por_categoria()
            return len(contexto.captured_queries)

        self.pagar(self.os_com([(self.produto, '1', '45', '20')]))
        self.vender([(self.filtro, '1', '35')])
        com_poucos = consultas()
        for _ in range(4):
            self.pagar(self.os_com([(self.produto, '1', '45', '20'), (self.filtro, '1', '35', '15')]))
            self.vender([(self.produto, '1', '45'), (self.filtro, '1', '35')])
        self.assertEqual(consultas(), com_poucos)


ZERO_DECIMAL = Decimal('0')


class PeriodoDoRelatorioProdutosTests(TestCase):
    def test_periodos(self):
        from .produtos import periodo_do_relatorio
        self.assertEqual(periodo_do_relatorio('mes', 2, 2028), (date(2028, 2, 1), date(2028, 2, 29), 'Fev/2028'))
        self.assertEqual(periodo_do_relatorio('3m', 1, 2027), (date(2026, 11, 1), date(2027, 1, 31), 'Nov/2026 a Jan/2027'))
        self.assertEqual(periodo_do_relatorio('12m', 12, 2026)[:2], (date(2026, 1, 1), date(2026, 12, 31)))
        self.assertEqual(periodo_do_relatorio('ano', 5, 2026), (date(2026, 1, 1), date(2026, 12, 31), '2026'))
        self.assertEqual(periodo_do_relatorio('x', 5, 2026)[2], 'Mai/2026')

    def test_navegacao(self):
        from .produtos import navegar_periodo
        self.assertEqual(navegar_periodo('mes', 1, 2027, -1), (12, 2026))
        self.assertEqual(navegar_periodo('6m', 12, 2026, 1), (1, 2027))
        self.assertEqual(navegar_periodo('ano', 5, 2026, -1), (5, 2025))


class TelaRelatorioProdutosTests(CenarioProdutosTestCase):
    def abrir(self, usuario=None, **params):
        self.client.force_login(usuario or self.admin)
        return self.client.get(reverse('relatorios:produtos'), {'mes': self.hoje.month, 'ano': self.hoje.year, **params})

    def test_so_admin_acessa_e_ve_o_menu(self):
        resposta = self.abrir()
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, reverse('relatorios:produtos'))
        for papel in ('recepcionista', 'mecanico'):
            with self.subTest(papel=papel):
                usuario = CustomUser.objects.create_user(username=papel, password='senha-forte-123', role=papel)
                self.assertEqual(self.abrir(usuario).status_code, 403)

    def test_mostra_ranking_totais_e_categorias(self):
        self.pagar(self.os_com([(self.produto, '4', '45', '20')], desconto='26'))
        self.vender([(self.filtro, '2', '35')])
        resposta = self.abrir()
        relatorio = resposta.context['relatorio']
        self.assertEqual((relatorio.qtd_vendas, relatorio.qtd_produtos), (2, 2))
        self.assertEqual([linha.produto.nome for linha in resposta.context['page_obj']], ['Óleo 5W30', 'Filtro de óleo'])
        self.assertContains(resposta, '162,00')
        self.assertContains(resposta, '− R$ 18,00 desc.', html=False)
        self.assertContains(resposta, 'Lubrificantes')
        self.assertContains(resposta, f'href="{reverse("relatorios:produto_detalhe", args=[self.produto.pk])}?')
        self.assertNotContains(resposta, 'Atenção ao ler os números')

    def test_ordenacao_pelo_cabecalho_mantem_os_filtros(self):
        self.pagar(self.os_com([(self.produto, '1', '45', '20'), (self.filtro, '5', '22', '15')]))
        resposta = self.abrir(ordem='margem', origem='os')
        self.assertEqual([l.produto.nome for l in resposta.context['page_obj']], ['Óleo 5W30', 'Filtro de óleo'])
        self.assertContains(resposta, 'ordem=lucro')
        self.assertContains(resposta, 'ordem=lucro&amp;origem=os')

    def test_parametros_invalidos_caem_no_padrao(self):
        resposta = self.abrir(periodo='x', ordem='x', origem='x', categoria='999', mes='13', ano='abc')
        self.assertEqual(resposta.status_code, 200)
        contexto = resposta.context
        self.assertEqual((contexto['periodo'], contexto['ordem'], contexto['origem'], contexto['categoria']), ('mes', 'lucro', '', ''))
        self.assertFalse(contexto['filtrando'])

    def test_filtros_e_mensagem_quando_nao_ha_resultado(self):
        self.vender([(self.filtro, '1', '35')])
        resposta = self.abrir(categoria=str(self.lubrificantes.pk))
        self.assertEqual(resposta.context['relatorio'].qtd_produtos, 0)
        self.assertContains(resposta, 'com esses filtros')
        resposta = self.abrir(q='filtro', origem='balcao')
        self.assertEqual(resposta.context['relatorio'].qtd_produtos, 1)

    def test_periodo_de_varios_meses_inclui_meses_anteriores(self):
        antes = self.inicio_mes - timedelta(days=1)
        self.pagar(self.os_com([(self.produto, '1', '45', '20')]), data=antes)
        self.assertEqual(self.abrir().context['relatorio'].qtd_produtos, 0)
        self.assertEqual(self.abrir(periodo='3m').context['relatorio'].qtd_produtos, 1)

    def test_avisos_de_custo(self):
        self.pagar(self.os_com([(self.produto, '1', '45', None), (self.filtro, '1', '10', '15')]))
        resposta = self.abrir()
        self.assertContains(resposta, 'Atenção ao ler os números')
        self.assertContains(resposta, 'abaixo do custo')
        self.assertContains(resposta, 'custo estimado')

    def test_paginacao(self):
        produtos = [
            Produto.objects.create(codigo=f'P-{i:02d}', nome=f'Peça {i:02d}', preco_custo=Decimal('1'), preco_venda=Decimal('2'), estoque_atual=Decimal('5'))
            for i in range(27)
        ]
        self.pagar(self.os_com([(produto, '1', '2', '1') for produto in produtos]))
        resposta = self.abrir(page=2)
        self.assertEqual(len(resposta.context['page_obj']), 2)
        self.assertEqual(resposta.context['relatorio'].qtd_produtos, 27)
        self.assertContains(resposta, '(todas as páginas)')


class SituacaoEstoqueTests(CenarioProdutosTestCase):
    def mover(self, produto, tipo, quantidade, dias_atras, documento=True):
        from estoque.models import MovimentacaoEstoque
        from django.utils import timezone
        vinculo = {}
        if documento:
            vinculo['ordem_servico'] = self.os_com([], servico='0')
        [movimento] = MovimentacaoEstoque.objects.bulk_create([MovimentacaoEstoque(
            produto=produto, tipo=tipo, quantidade=Decimal(quantidade), custo_unitario=produto.preco_custo, **vinculo,
        )])
        MovimentacaoEstoque.objects.filter(pk=movimento.pk).update(data=timezone.now() - timedelta(days=dias_atras))

    def envelhecer(self, produto, dias):
        from django.utils import timezone
        Produto.objects.filter(pk=produto.pk).update(criado_em=timezone.now() - timedelta(days=dias))

    def novo_produto(self, codigo, estoque, minimo='0', custo='10', dias_de_cadastro=400, **extras):
        produto = Produto.objects.create(
            codigo=codigo, nome=f'Produto {codigo}', preco_custo=Decimal(custo), preco_venda=Decimal('20'),
            estoque_atual=Decimal(estoque), estoque_minimo=Decimal(minimo), **extras,
        )
        self.envelhecer(produto, dias_de_cadastro)
        return produto

    def calcular_estoque(self, **filtros):
        from .produtos import calcular_situacao_estoque
        return calcular_situacao_estoque(**filtros)

    def nomes(self, linhas):
        return [linha.produto.codigo for linha in linhas]

    def test_parado_quando_nao_vende_ha_90_dias_ou_nunca_vendeu(self):
        Produto.objects.exclude(codigo__startswith='T-').update(ativo=False)
        antigo = self.novo_produto('T-ANTIGO', '4', custo='50')
        self.mover(antigo, 'saida', '1', 120)
        nunca = self.novo_produto('T-NUNCA', '2', custo='10')
        self.novo_produto('T-NOVO', '5', dias_de_cadastro=10)
        recente = self.novo_produto('T-RECENTE', '5')
        self.mover(recente, 'saida', '1', 5)
        self.novo_produto('T-ZERADO', '0')
        estoque = self.calcular_estoque()
        self.assertEqual(self.nomes(estoque.parados), ['T-ANTIGO', 'T-NUNCA'])
        self.assertEqual(estoque.valor_parado, Decimal('220'))
        self.assertEqual(estoque.parados[0].dias_sem_vender, 120)
        self.assertIsNone(estoque.parados[1].ultima_venda)

    def test_saida_sem_documento_nao_conta_como_venda(self):
        Produto.objects.exclude(codigo__startswith='T-').update(ativo=False)
        produto = self.novo_produto('T-FORN', '3')
        self.mover(produto, 'saida', '1', 2, documento=False)
        estoque = self.calcular_estoque()
        self.assertEqual(self.nomes(estoque.parados), ['T-FORN'])
        self.assertFalse(estoque.linhas[0].vende)

    def test_pode_faltar_usa_a_regra_do_alerta_de_estoque_e_o_ritmo_de_90_dias(self):
        Produto.objects.exclude(codigo__startswith='T-').update(ativo=False)
        curto = self.novo_produto('T-CURTO', '3', minimo='5')
        self.mover(curto, 'saida', '12', 30)
        self.mover(curto, 'devolucao', '3', 20)
        self.mover(curto, 'saida', '50', 200)
        zerado = self.novo_produto('T-ZERO', '0', minimo='0')
        self.mover(zerado, 'saida', '1', 10)
        folgado = self.novo_produto('T-FOLGA', '30', minimo='5')
        self.mover(folgado, 'saida', '9', 10)
        self.novo_produto('T-PARADO-MIN', '1', minimo='5')
        estoque = self.calcular_estoque()
        self.assertEqual(self.nomes(estoque.pode_faltar), ['T-ZERO', 'T-CURTO'])
        curto_linha = estoque.pode_faltar[1]
        self.assertEqual((curto_linha.saida_no_ritmo, curto_linha.dias_de_cobertura), (Decimal('9'), 30))
        self.assertEqual(estoque.pode_faltar[0].dias_de_cobertura, 0)

    def test_valor_total_ignora_inativos_e_respeita_filtros(self):
        Produto.objects.exclude(codigo__startswith='T-').update(ativo=False)
        self.novo_produto('T-A', '2', custo='10', categoria=self.filtros)
        self.novo_produto('T-B', '1', custo='100')
        self.novo_produto('T-INATIVO', '9', custo='100', ativo=False)
        self.assertEqual(self.calcular_estoque().valor_total, Decimal('120'))
        self.assertEqual(self.calcular_estoque(categoria=str(self.filtros.pk)).valor_total, Decimal('20'))
        self.assertEqual(self.nomes(self.calcular_estoque(busca='t-b').linhas), ['T-B'])

    def test_consultas_fixas(self):
        def consultas():
            with CaptureQueriesContext(connection) as contexto:
                estoque = self.calcular_estoque()
                estoque.parados, estoque.pode_faltar, estoque.valor_total
                [linha.produto.categoria for linha in estoque.linhas]
            return len(contexto.captured_queries)
        primeira = consultas()
        for indice in range(5):
            produto = self.novo_produto(f'T-{indice}', '3', minimo='5')
            self.mover(produto, 'saida', '1', 3)
        self.assertEqual(consultas(), primeira)


class TelaEstoqueDeHojeTests(CenarioProdutosTestCase):
    def test_tela_mostra_o_estoque_de_hoje(self):
        self.pagar(self.os_com([(self.produto, '4', '45', '20'), (self.filtro, '1', '35', '15')]))
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:produtos'), {'mes': self.hoje.month, 'ano': self.hoje.year})
        self.assertContains(resposta, 'Estoque hoje')
        self.assertContains(resposta, 'Valor em estoque')
        self.assertEqual(resposta.context['estoque'].valor_total, Decimal('50') * Decimal('20') + Decimal('20') * Decimal('15'))

    def test_estoque_aparece_mesmo_sem_vendas_no_periodo(self):
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:produtos'))
        self.assertContains(resposta, 'Estoque hoje')


class DetalheDoProdutoCalculoTests(CenarioProdutosTestCase):
    def test_ocorrencias_somam_o_mesmo_que_a_linha_do_produto(self):
        com_desconto = self.os_com([(self.produto, '4', '45', '20'), (self.filtro, '1', '35', '15')], desconto='31.17')
        self.pagar(com_desconto)
        venda = self.vender([(self.produto, '2', '45')], desconto_percentual=Decimal('7'))
        self.devolver(venda.itens.get(), '1', forma_pagamento=self.pix)
        linha = self.calcular().linhas_por_produto[self.produto.pk]
        self.assertEqual([(o.origem, o.devolucao) for o in linha.ocorrencias], [('os', False), ('balcao', False), ('balcao', True)])
        self.assertEqual(sum(o.receita for o in linha.ocorrencias), linha.receita_liquida)
        self.assertEqual(sum(o.custo for o in linha.ocorrencias), linha.custo_liquido)
        self.assertEqual(sum(o.quantidade for o in linha.ocorrencias), linha.quantidade_liquida)
        self.assertEqual(sum(o.desconto for o in linha.ocorrencias), linha.desconto_total)
        self.assertEqual(linha.ocorrencias[0].rotulo_documento, f'OS-{com_desconto.numero}')
        self.assertEqual(linha.ocorrencias[2].rotulo_documento, f'V-{venda.numero}')

    def test_filtro_por_um_produto(self):
        self.pagar(self.os_com([(self.produto, '1', '45', '20'), (self.filtro, '1', '35', '15')]))
        relatorio = self.calcular(produto_id=self.filtro.pk)
        self.assertEqual(list(relatorio.linhas_por_produto), [self.filtro.pk])

    def test_preco_medio_e_desconto_sobre_a_tabela_mantem_centavos(self):
        self.pagar(self.os_com([(self.produto, '3', '45', '20')], servico='0', desconto='0.55'))
        linha = self.calcular().linhas_por_produto[self.produto.pk]
        self.assertEqual(linha.desconto_total, Decimal('0.55'))
        self.assertEqual(linha.preco_medio, Decimal('44.82'))
        self.assertEqual(linha.abaixo_da_tabela, Decimal('0.4'))
        self.pagar(self.os_com([(self.filtro, '1', '40', '15')], servico='0'))
        self.assertIsNone(self.calcular().linhas_por_produto[self.filtro.pk].abaixo_da_tabela)


class TelaDetalheDoProdutoTests(CenarioProdutosTestCase):
    def abrir(self, produto=None, usuario=None, **params):
        self.client.force_login(usuario or self.admin)
        return self.client.get(
            reverse('relatorios:produto_detalhe', args=[(produto or self.produto).pk]),
            {'mes': self.hoje.month, 'ano': self.hoje.year, **params},
        )

    def test_mostra_cada_venda_com_link_e_desconto_com_centavos(self):
        ordem = self.os_com([(self.produto, '2', '45', '20')], servico='0', desconto='0.55')
        self.pagar(ordem)
        venda = self.vender([(self.produto, '1', '45')])
        resposta = self.abrir()
        self.assertContains(resposta, reverse('ordens_servico:os_detalhe', args=[ordem.pk]))
        self.assertContains(resposta, reverse('vendas:detalhe', args=[venda.pk]))
        self.assertContains(resposta, '0,55')
        self.assertContains(resposta, 'Preço médio praticado')
        self.assertEqual(resposta.context['linha'].qtd_vendas, 2)

    def test_produto_sem_venda_no_periodo(self):
        resposta = self.abrir(self.filtro)
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'não teve venda paga nem devolução')
        self.assertEqual(resposta.context['estoque_linha'].produto, self.filtro)

    def test_respeita_origem_e_acesso(self):
        self.pagar(self.os_com([(self.produto, '2', '45', '20')]))
        self.assertEqual(self.abrir(origem='balcao').context['linha'].qtd_vendas, 0)
        self.assertEqual(self.client.get(reverse('relatorios:produto_detalhe', args=[999999])).status_code, 404)
        recepcao = CustomUser.objects.create_user(username='recepcao', password='senha-forte-123', role='recepcionista')
        self.assertEqual(self.abrir(usuario=recepcao).status_code, 403)

    def test_ranking_leva_ao_detalhe_mantendo_o_periodo(self):
        self.pagar(self.os_com([(self.produto, '2', '45', '20')]))
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:produtos'), {'mes': self.hoje.month, 'ano': self.hoje.year, 'periodo': '3m'})
        destino = reverse('relatorios:produto_detalhe', args=[self.produto.pk])
        self.assertContains(resposta, f'href="{destino}?mes={self.hoje.month}&amp;ano={self.hoje.year}&amp;periodo=3m"')


class ImpressaoEExcelProdutosTests(CenarioProdutosTestCase):
    def test_impressao_traz_todos_os_produtos_e_abre_a_janela_de_impressao(self):
        produtos = [
            Produto.objects.create(codigo=f'P-{i:02d}', nome=f'Peça {i:02d}', preco_custo=Decimal('1'), preco_venda=Decimal('2'))
            for i in range(30)
        ]
        self.pagar(self.os_com([(produto, '1', '2', '1') for produto in produtos]))
        self.client.force_login(self.admin)
        resposta = self.client.get(reverse('relatorios:produtos'), {'imprimir': '1'})
        self.assertEqual(len(resposta.context['page_obj']), 30)
        self.assertFalse(resposta.context['is_paginated'])
        self.assertContains(resposta, 'window.print()')
        self.assertNotContains(self.client.get(reverse('relatorios:produtos')), 'window.print()')

    def baixar(self, usuario=None, **params):
        self.client.force_login(usuario or self.admin)
        return self.client.get(reverse('relatorios:produtos_excel'), {'mes': self.hoje.month, 'ano': self.hoje.year, **params})

    def planilha(self, resposta):
        from io import BytesIO
        from openpyxl import load_workbook
        return load_workbook(BytesIO(resposta.content))

    def test_planilha_com_todas_as_abas_e_valores(self):
        self.pagar(self.os_com([(self.produto, '4', '45', '20'), (self.filtro, '1', '35', '15')], desconto='26'))
        self.vender([(self.produto, '1', '45')])
        resposta = self.baixar()
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        inicio = self.inicio_mes
        self.assertEqual(resposta['Content-Disposition'], f'attachment; filename="produtos_{inicio:%Y-%m}_a_{inicio:%Y-%m}.xlsx"')
        livro = self.planilha(resposta)
        self.assertEqual(livro.sheetnames, ['Resumo', 'Produtos', 'Categorias', 'Vendas por item', 'Pode faltar', 'Parados'])
        produtos = livro['Produtos']
        self.assertEqual(produtos['B6'].value, 'Óleo 5W30')
        relatorio = self.calcular()
        oleo = relatorio.linhas_por_produto[self.produto.pk]
        self.assertAlmostEqual(produtos['M6'].value, float(oleo.lucro))
        self.assertEqual(produtos['K8'].value, '=SUM(K6:K7)')
        vendas = livro['Vendas por item']
        self.assertEqual([vendas.cell(row=linha, column=3).value for linha in (6, 7, 8)], ['OS', 'OS', 'Balcão'])

    def test_planilha_respeita_filtros_e_acesso(self):
        self.pagar(self.os_com([(self.produto, '1', '45', '20')]))
        self.vender([(self.filtro, '1', '35')])
        livro = self.planilha(self.baixar(origem='balcao'))
        self.assertEqual(livro['Produtos']['B6'].value, 'Filtro de óleo')
        self.assertEqual(livro['Produtos']['A7'].value, 'Total')
        self.assertIn('Só venda balcão', livro['Resumo']['A3'].value)
        recepcao = CustomUser.objects.create_user(username='recepcao', password='senha-forte-123', role='recepcionista')
        self.assertEqual(self.baixar(usuario=recepcao).status_code, 403)

    def test_planilha_sem_vendas(self):
        livro = self.planilha(self.baixar())
        self.assertEqual(livro['Produtos']['A6'].value, 'Nada encontrado com esses filtros.')
