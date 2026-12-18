from django.contrib import admin

from core.models import AvisoLido


@admin.register(AvisoLido)
class AvisoLidoAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'chave', 'lido_em')
    list_filter = ('chave',)
    readonly_fields = ('usuario', 'chave', 'lido_em')

    def has_add_permission(self, request):
        return False
