from django.test import TestCase
from django.utils import timezone
from django.urls import reverse

from .models import CustomUser


class TelaDeLoginTests(TestCase):
    def setUp(self):
        self.url = reverse('accounts:login')

    def test_tela_mostra_marca_e_campos(self):
        resposta = self.client.get(self.url)

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'OFICINA<span class="marca-destaque">GEST</span>', html=False)
        self.assertContains(resposta, 'name="username"')
        self.assertContains(resposta, 'name="password"')
        self.assertNotContains(resposta, 'Usuário ou senha incorretos.')

    def test_senha_errada_mostra_aviso_e_mantem_usuario(self):
        CustomUser.objects.create_user(username='mecanico', password='senha-certa-123')

        resposta = self.client.post(self.url, {'username': 'mecanico', 'password': 'errada'})

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'Usuário ou senha incorretos.')
        self.assertContains(resposta, 'value="mecanico"')

    def test_login_valido_entra_no_sistema(self):
        CustomUser.objects.create_user(username='mecanico', password='senha-certa-123')

        resposta = self.client.post(self.url, {'username': 'mecanico', 'password': 'senha-certa-123'})

        self.assertEqual(resposta.status_code, 302)


class ProtecaoDoSuperusuarioTests(TestCase):
    def setUp(self):
        self.superusuario = CustomUser.objects.create_superuser(
            username='dono', password='senha-forte-123', role='admin'
        )
        self.administrador = CustomUser.objects.create_user(
            username='gerente', password='senha-forte-123', role='admin'
        )
        self.mecanico = CustomUser.objects.create_user(
            username='mecanico', password='senha-forte-123', role='mecanico'
        )

    def test_administrador_comum_nao_edita_superusuario(self):
        self.client.force_login(self.administrador)

        resposta = self.client.get(reverse('accounts:user_update', args=[self.superusuario.pk]))
        self.assertEqual(resposta.status_code, 403)

        resposta = self.client.post(
            reverse('accounts:user_update', args=[self.superusuario.pk]),
            {'username': 'invadido', 'role': 'mecanico', 'is_active': ''},
        )
        self.assertEqual(resposta.status_code, 403)
        self.superusuario.refresh_from_db()
        self.assertEqual(self.superusuario.username, 'dono')
        self.assertTrue(self.superusuario.is_active)

    def test_administrador_comum_nao_redefine_senha_do_superusuario(self):
        self.client.force_login(self.administrador)
        url = reverse('accounts:user_password_reset', args=[self.superusuario.pk])

        self.assertEqual(self.client.get(url).status_code, 403)
        resposta = self.client.post(url, {
            'new_password1': 'NovaSenha!2026x', 'new_password2': 'NovaSenha!2026x',
        })
        self.assertEqual(resposta.status_code, 403)
        self.superusuario.refresh_from_db()
        self.assertTrue(self.superusuario.check_password('senha-forte-123'))

    def test_administrador_comum_continua_editando_usuarios_comuns(self):
        self.client.force_login(self.administrador)

        resposta = self.client.get(reverse('accounts:user_update', args=[self.mecanico.pk]))
        self.assertEqual(resposta.status_code, 200)

    def test_superusuario_edita_a_si_mesmo_e_aos_outros(self):
        self.client.force_login(self.superusuario)

        for usuario in (self.superusuario, self.administrador):
            resposta = self.client.get(reverse('accounts:user_update', args=[usuario.pk]))
            self.assertEqual(resposta.status_code, 200)

    def test_lista_esconde_edicao_do_superusuario_para_administrador_comum(self):
        self.client.force_login(self.administrador)

        resposta = self.client.get(reverse('accounts:user_list'))

        self.assertNotContains(resposta, reverse('accounts:user_update', args=[self.superusuario.pk]))
        self.assertContains(resposta, reverse('accounts:user_update', args=[self.mecanico.pk]))
        self.assertContains(resposta, 'bi-lock-fill')

    def test_lista_mostra_edicao_do_superusuario_para_ele_mesmo(self):
        self.client.force_login(self.superusuario)

        resposta = self.client.get(reverse('accounts:user_list'))

        self.assertContains(resposta, reverse('accounts:user_update', args=[self.superusuario.pk]))
        self.assertNotContains(resposta, 'bi-lock-fill')


class UltimoAcessoNaListaTests(TestCase):
    def test_lista_mostra_ultimo_acesso_e_quem_nunca_acessou(self):
        administrador = CustomUser.objects.create_user(
            username='gerente', password='senha-forte-123', role='admin'
        )
        CustomUser.objects.create_user(username='novato', password='senha-forte-123')
        self.client.post(reverse('accounts:login'), {'username': 'gerente', 'password': 'senha-forte-123'})
        administrador.refresh_from_db()

        resposta = self.client.get(reverse('accounts:user_list'))

        self.assertContains(resposta, 'Último acesso')
        esperado = timezone.localtime(administrador.last_login).strftime('%d/%m/%Y %H:%M')
        self.assertContains(resposta, esperado)
        self.assertContains(resposta, 'Nunca acessou')
