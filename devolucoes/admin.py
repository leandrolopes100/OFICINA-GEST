from django.contrib import admin

from .models import DevolucaoFornecedor, DevolucaoPeca


class SomenteLeituraAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DevolucaoPeca)
class DevolucaoPecaAdmin(SomenteLeituraAdmin):
    list_display = ('data', 'item', 'quantidade', 'condicao', 'valor', 'usuario')
    list_filter = ('condicao', 'antes_do_pagamento')
    list_select_related = ('item_os', 'item_venda', 'usuario')


@admin.register(DevolucaoFornecedor)
class DevolucaoFornecedorAdmin(SomenteLeituraAdmin):
    list_display = ('data', 'produto', 'fornecedor', 'quantidade', 'custo_total', 'situacao', 'valor_ressarcido')
    list_filter = ('situacao', 'fornecedor')
    list_select_related = ('produto', 'fornecedor')
