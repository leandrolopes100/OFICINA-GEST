from dataclasses import dataclass

from django.urls import reverse

from core.models import AvisoLido


@dataclass(frozen=True)
class Aviso:
    chave: str
    titulo: str
    paragrafos: tuple
    perfis: tuple
    caminho: str
    url_name: str
    rotulo_link: str
    icone: str = 'bi-megaphone'

    @property
    def url(self):
        return reverse(self.url_name)


AVISOS = (
    Aviso(
        chave='relatorio-produtos-2026-12',
        titulo='Novo: Relatório de Produtos',
        paragrafos=(
            'Agora você vê quais peças mais vendem e quais dão mais lucro no período, por categoria, '
            'com o estoque parado e o que pode faltar.',
            'Clique em um produto para ver cada OS e venda em que ele saiu. O relatório exporta para Excel '
            'e imprime em PDF.',
        ),
        perfis=('admin',),
        caminho='Relatórios → Produtos',
        url_name='relatorios:produtos',
        rotulo_link='Ver o relatório',
        icone='bi-box-seam',
    ),
)


def avisos_do_usuario(usuario):
    return [aviso for aviso in AVISOS if usuario.role in aviso.perfis]


def aviso_pendente(usuario):
    avisos = avisos_do_usuario(usuario)
    if not avisos:
        return None
    lidos = set(
        AvisoLido.objects.filter(usuario=usuario, chave__in=[aviso.chave for aviso in avisos])
        .values_list('chave', flat=True)
    )
    return next((aviso for aviso in avisos if aviso.chave not in lidos), None)


def buscar_aviso(usuario, chave):
    return next((aviso for aviso in avisos_do_usuario(usuario) if aviso.chave == chave), None)
