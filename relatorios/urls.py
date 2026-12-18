from django.urls import path
from . import views

app_name = 'relatorios'

urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('faturamento/', views.RelatorioFaturamentoView.as_view(), name='faturamento'),
    path('lucro/', views.RelatorioLucroView.as_view(), name='lucro'),
    path('lucro/excel/', views.RelatorioLucroExcelView.as_view(), name='lucro_excel'),
    path('orcamentos/', views.RelatorioOrcamentosView.as_view(), name='orcamentos_rel'),
    path('servicos/', views.RelatorioServicosView.as_view(), name='servicos'),
    path('produtos/', views.RelatorioProdutosView.as_view(), name='produtos'),
    path('produtos/excel/', views.RelatorioProdutosExcelView.as_view(), name='produtos_excel'),
    path('produtos/<int:pk>/', views.RelatorioProdutoDetalheView.as_view(), name='produto_detalhe'),
    path('api/dashboard/', views.dashboard_data_api, name='dashboard_api'),
]
