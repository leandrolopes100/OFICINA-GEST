from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser
from core.models import Historico
from orcamentos.tests import BaseOrcamentoTestCase
from ordens_servico.tests import BaseOrdemTestCase

from .models import Cliente

PESSOAIS = {
    'cpf_cnpj': '529.982.247-25', 'rg_ie': '7788990011', 'telefone': '(53) 99111-2233',
    'celular': '(53) 99444-5566', 'email': 'titular@exemplo.com', 'whatsapp': True,
    'logradouro': 'Rua das Acácias', 'cidade': 'Pelotas', 'estado': 'RS',
}
VISIVEIS = ('529.982.247-25', '7788990011', '99111-2233', '99444-5566', 'titular@exemplo.com', 'Rua das Acácias')


class DadosPessoaisPorPerfilTests(BaseOrdemTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.ordem = self.criar_ordem()
        self.orcamento = BaseOrcamentoTestCase.criar_orcamento(self)
        self.titular = self.ordem.cliente
        Cliente.objects.filter(pk__in=[self.titular.pk, self.orcamento.cliente_id]).update(**PESSOAIS)
        for alvo in ({'ordem_servico': self.ordem}, {'orcamento': self.orcamento}):
            Historico.objects.create(tipo='outro', descricao='Enviado pelo WhatsApp para (53) 99444-5566.', **alvo)
        self.entrar('mecanico')

    def entrar(self, papel):
        usuario, _ = CustomUser.objects.get_or_create(username=f'perfil_{papel}', defaults={'role': papel})
        self.client.force_login(usuario)

    def telas(self):
        return [
            reverse('clientes:list'),
            reverse('clientes:detail', args=[self.titular.pk]),
            reverse('orcamentos:detail', args=[self.orcamento.pk]),
            reverse('orcamentos:imprimir', args=[self.orcamento.pk]),
            reverse('ordens_servico:os_detalhe', args=[self.ordem.pk]),
            reverse('ordens_servico:os_imprimir', args=[self.ordem.pk]),
            reverse('ordens_servico:os_lista'),
            reverse('veiculos:detail', args=[self.ordem.veiculo_id]),
        ]

    def test_mecanico_nao_ve_dados_pessoais_em_nenhuma_tela(self):
        for url in self.telas():
            with self.subTest(url=url):
                resposta = self.client.get(url)
                self.assertEqual(resposta.status_code, 200)
                for dado in VISIVEIS:
                    self.assertNotContains(resposta, dado)

    def test_recepcao_continua_vendo(self):
        self.entrar('recepcionista')
        resposta = self.client.get(reverse('clientes:detail', args=[self.titular.pk]))
        for dado in VISIVEIS:
            self.assertContains(resposta, dado)
        for url in (reverse('ordens_servico:os_imprimir', args=[self.ordem.pk]),
                    reverse('ordens_servico:os_detalhe', args=[self.ordem.pk])):
            self.assertContains(self.client.get(url), '99444-5566')

    def test_mecanico_nao_edita_cliente(self):
        url = reverse('clientes:update', args=[self.titular.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'nome': 'X'}).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_mecanico_so_busca_por_nome(self):
        lista, ajax = reverse('clientes:list'), reverse('clientes:search_ajax')
        for termo in ('529.982', '99111'):
            self.assertEqual(len(self.client.get(lista, {'q': termo}).context['clientes']), 0)
            self.assertEqual(self.client.get(ajax, {'q': termo}).json()['results'], [])
        resultados = self.client.get(ajax, {'q': self.titular.nome[-4:]}).json()['results']
        self.assertEqual(resultados[0]['text'], self.titular.nome)

    def test_mecanico_nao_chega_ao_telefone_pelo_whatsapp(self):
        for url in (reverse('ordens_servico:os_enviar_whatsapp', args=[self.ordem.pk, 'acompanhamento']),
                    reverse('orcamentos:enviar_whatsapp', args=[self.orcamento.pk])):
            resposta = self.client.post(url)
            self.assertEqual(resposta.status_code, 302)
            self.assertNotIn('wa.me', resposta['Location'])

    @patch('reportlab.rl_config.pageCompression', 0)
    def test_telefone_nos_pdfs(self):
        internos = [reverse('ordens_servico:os_pdf', args=[self.ordem.pk]),
                    reverse('orcamentos:pdf', args=[self.orcamento.pk])]
        publico = reverse('acompanhamento_publico:pdf', args=[self.ordem.token_publico])
        for url in [*internos, publico]:
            conteudo = self.client.get(url).content
            self.assertNotIn(b'99111-2233', conteudo)
            self.assertIn(b'*****-**33', conteudo)
            self.assertIn(b'http://testserver/privacidade/', conteudo)
        self.entrar('admin')
        for url in internos:
            self.assertIn(b'99111-2233', self.client.get(url).content)


class AvisoPrivacidadeTests(TestCase):
    @override_settings(
        OFICINA_NOME='Oficina Teste', OFICINA_RAZAO_SOCIAL='Teste Ltda', OFICINA_CNPJ='11.222.333/0001-81',
        OFICINA_EMAIL_PRIVACIDADE='privacidade@exemplo.com', OFICINA_WHATSAPP='53991112233',
    )
    def test_publico_com_os_dados_da_oficina(self):
        resposta = self.client.get(reverse('privacidade'))
        for trecho in ('Teste Ltda', '11.222.333/0001-81', 'privacidade@exemplo.com', '(53) 99111-2233', 'endereço IP'):
            self.assertContains(resposta, trecho)

    @override_settings(OFICINA_EMAIL_PRIVACIDADE='', OFICINA_WHATSAPP='', OFICINA_CNPJ='')
    def test_sem_contato_configurado(self):
        resposta = self.client.get(reverse('privacidade'))
        self.assertContains(resposta, 'Procure a recepção da oficina.')
        self.assertNotContains(resposta, 'CNPJ ,')

    def test_login_tem_link(self):
        self.assertContains(self.client.get(reverse('accounts:login')), 'href="/privacidade/"')
