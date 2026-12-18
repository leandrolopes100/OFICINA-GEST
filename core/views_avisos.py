from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from core.avisos import buscar_aviso
from core.models import AvisoLido


class MarcarAvisoLidoView(LoginRequiredMixin, View):
    http_method_names = ['post']

    def post(self, request):
        aviso = buscar_aviso(request.user, request.POST.get('chave', ''))
        if aviso is None:
            raise Http404
        AvisoLido.objects.get_or_create(usuario=request.user, chave=aviso.chave)
        if request.POST.get('abrir') == '1':
            return redirect(aviso.url)
        voltar = request.POST.get('voltar', '')
        if url_has_allowed_host_and_scheme(voltar, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(voltar)
        return redirect('/')
