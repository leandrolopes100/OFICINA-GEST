from django.test import Client
from django.urls import reverse

from accounts.models import CustomUser
from ordens_servico.pdf import gerar_pdf_os
from ordens_servico.tests import BaseOrdemTestCase
from orcamentos.pdf import gerar_pdf_orcamento
from orcamentos.tests import BaseOrcamentoTestCase
from veiculos.pdf import gerar_pdf_historico_veiculo


class SinaisDeTecnologiaTests(BaseOrdemTestCase):
    def test_cookies_sem_nomes_padrao(self):
        CustomUser.objects.create_user(username='ana', password='senha-forte-123', role='admin')
        self.client.get(reverse('accounts:login'))
        self.client.post(reverse('accounts:login'), {'username': 'ana', 'password': 'senha-forte-123'})
        self.client.post(reverse('ordens_servico:os_novo_link', args=[self.criar_ordem().pk]))
        self.assertEqual(set(self.client.cookies), {'sessao', 'formulario'})

    def test_login_funciona_com_a_verificacao_csrf_ligada(self):
        CustomUser.objects.create_user(username='ana', password='senha-forte-123', role='admin')
        navegador = Client(enforce_csrf_checks=True)
        url = reverse('accounts:login')
        navegador.get(url)
        dados = {'username': 'ana', 'password': 'senha-forte-123'}
        self.assertEqual(navegador.post(url, dados).status_code, 403)
        dados['csrfmiddlewaretoken'] = navegador.cookies['formulario'].value
        self.assertEqual(navegador.post(url, dados).status_code, 302)

    def test_erros_nao_citam_o_framework(self):
        respostas = [
            self.client.get('/nao-existe/'),
            Client(enforce_csrf_checks=True).post(reverse('accounts:login'), {}),
        ]
        for resposta, codigo in zip(respostas, (404, 403)):
            self.assertEqual(resposta.status_code, codigo)
            self.assertNotIn(b'django', resposta.content.lower())
            self.assertNotIn('X-Powered-By', resposta)

    def test_metadados_dos_pdfs(self):
        pdfs = [
            gerar_pdf_os(self.criar_ordem()),
            gerar_pdf_orcamento(BaseOrcamentoTestCase.criar_orcamento(self)),
            gerar_pdf_historico_veiculo(self.veiculo),
        ]
        for pdf in pdfs:
            self.assertIn(b'/Producer (Oficina Gest)', pdf)
            for sinal in (b'ReportLab PDF Library', b'anonymous', b'unspecified'):
                self.assertNotIn(sinal, pdf)
