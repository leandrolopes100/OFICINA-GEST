import logging

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import cache
from django.dispatch import receiver
from django.urls import reverse

from .publico import excedeu_limite, ip_do_cliente, muitas_requisicoes

logger = logging.getLogger('oficina.seguranca')

JANELA_SEGUNDOS = 15 * 60
MAX_FALHAS_POR_USUARIO = 5
MAX_FALHAS_POR_IP = 20
MAX_PEDIDOS_REDEFINICAO_POR_HORA = 5


def _ip(request):
    return ip_do_cliente(request) or 'desconhecido'


def _chave_usuario(request, usuario):
    return f'login-falhas:usuario:{_ip(request)}:{(usuario or "").strip().lower()}'


def _chave_ip(request):
    return f'login-falhas:ip:{_ip(request)}'


def _somar(chave):
    cache.add(chave, 0, JANELA_SEGUNDOS)
    try:
        cache.incr(chave)
    except ValueError:
        cache.set(chave, 1, JANELA_SEGUNDOS)


def login_bloqueado(request, usuario):
    return (
        cache.get(_chave_usuario(request, usuario), 0) >= MAX_FALHAS_POR_USUARIO
        or cache.get(_chave_ip(request), 0) >= MAX_FALHAS_POR_IP
    )


@receiver(user_login_failed)
def registrar_falha(sender, credentials, request=None, **kwargs):
    if request is None:
        return
    _somar(_chave_usuario(request, credentials.get('username')))
    _somar(_chave_ip(request))


@receiver(user_logged_in)
def limpar_falhas(sender, request, user, **kwargs):
    if request is None:
        return
    cache.delete(_chave_usuario(request, user.get_username()))


class LimiteDeLoginMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self._rotas_login = None

    def _rotas(self):
        if self._rotas_login is None:
            self._rotas_login = (
                {reverse('accounts:login'), reverse('admin:login')},
                reverse('accounts:password_reset'),
            )
        return self._rotas_login

    def __call__(self, request):
        if request.method == 'POST':
            rotas_login, rota_redefinicao = self._rotas()
            if request.path in rotas_login:
                usuario = request.POST.get('username', '')
                if login_bloqueado(request, usuario):
                    logger.warning('Login bloqueado por excesso de tentativas: ip=%s usuario=%r', _ip(request), usuario)
                    return muitas_requisicoes(request)
            elif request.path == rota_redefinicao:
                if excedeu_limite(request, 'redefinir-senha', MAX_PEDIDOS_REDEFINICAO_POR_HORA, 60 * 60):
                    logger.warning('Redefinição de senha bloqueada por excesso de pedidos: ip=%s', _ip(request))
                    return muitas_requisicoes(request)
        return self.get_response(request)
