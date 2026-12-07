from django.urls import path

from . import views

app_name = 'vendas'

urlpatterns = [
    path('', views.VendaListView.as_view(), name='lista'),
    path('nova/', views.VendaCreateView.as_view(), name='criar'),
    path('<int:pk>/', views.VendaDetailView.as_view(), name='detalhe'),
    path('<int:pk>/cancelar/', views.VendaCancelarView.as_view(), name='cancelar'),
    path('<int:pk>/comprovante/', views.VendaComprovanteView.as_view(), name='comprovante'),
]
