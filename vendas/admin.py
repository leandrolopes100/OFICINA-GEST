from django.contrib import admin

from .models import ItemVenda, VendaBalcao


class ItemVendaInline(admin.TabularInline):
    model = ItemVenda
    extra = 0
    can_delete = False
    fields = ('produto', 'descricao', 'quantidade', 'preco_unitario', 'total', 'custo_unitario')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(VendaBalcao)
class VendaBalcaoAdmin(admin.ModelAdmin):
    list_display = ('numero', 'data_venda', 'comprador', 'forma_pagamento', 'total', 'status', 'vendedor')
    list_filter = ('status', 'forma_pagamento')
    search_fields = ('numero', 'cliente__nome', 'nome_cliente')
    inlines = [ItemVendaInline]

    def get_readonly_fields(self, request, obj=None):
        return [campo.name for campo in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
