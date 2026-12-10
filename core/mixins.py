from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied


class DadosPessoaisRequiredMixin(LoginRequiredMixin):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.ve_dados_pessoais:
            negado = PermissionDenied()
            negado.perfis_permitidos = ['admin', 'recepcionista']
            raise negado
        return super().dispatch(request, *args, **kwargs)


class RoleRequiredMixin(LoginRequiredMixin):
    allowed_roles = []

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()
        if self.allowed_roles and request.user.role not in self.allowed_roles:
            negado = PermissionDenied()
            negado.perfis_permitidos = list(self.allowed_roles)
            raise negado
        return super().dispatch(request, *args, **kwargs)
