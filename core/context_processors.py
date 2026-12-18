from core.avisos import aviso_pendente
from core.versao import versao_sistema


def versao(request):
    usuario = getattr(request, 'user', None)
    if not (usuario and usuario.is_authenticated):
        return {}
    return {'versao_sistema': versao_sistema()}


def aviso_novidade(request):
    usuario = getattr(request, 'user', None)
    if not (usuario and usuario.is_authenticated) or request.method != 'GET':
        return {}
    return {'aviso_novidade': aviso_pendente(usuario)}
