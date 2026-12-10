from django.views.generic import TemplateView

from .whatsapp import formatar_telefone_exibicao, identidade_oficina


class AvisoPrivacidadeView(TemplateView):
    template_name = 'privacidade.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto['oficina'] = identidade_oficina()
        contexto['whatsapp_exibicao'] = formatar_telefone_exibicao(contexto['oficina']['whatsapp'])
        return contexto
