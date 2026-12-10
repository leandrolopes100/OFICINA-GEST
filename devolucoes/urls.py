from django.urls import path

from . import views, views_fornecedor

app_name = 'devolucoes'

urlpatterns = [
    path('os/item/<int:pk>/', views.DevolverItemOSView.as_view(), name='os_item'),
    path('venda/item/<int:pk>/', views.DevolverItemVendaView.as_view(), name='venda_item'),
    path('fornecedor/', views_fornecedor.DevolucaoFornecedorListView.as_view(), name='fornecedor_lista'),
    path('fornecedor/compra/<int:pk>/', views_fornecedor.DevolverCompraView.as_view(), name='fornecedor_da_compra'),
    path('fornecedor/garantia/<int:pk>/', views_fornecedor.EnviarGarantiaView.as_view(), name='fornecedor_garantia'),
    path('fornecedor/<int:pk>/resolver/', views_fornecedor.ResolverDevolucaoView.as_view(), name='fornecedor_resolver'),
    path('fornecedor/<int:pk>/usar-credito/', views_fornecedor.UsarCreditoView.as_view(), name='fornecedor_usar_credito'),
]
