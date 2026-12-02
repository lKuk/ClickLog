from django.urls import path

from . import views


urlpatterns = [
    path('manage/integrations/', views.integration_list, name='integration_list'),
    path('manage/integrations/new/<slug:package_id>/', views.integration_create, name='integration_create'),
    path('manage/integrations/<int:pk>/', views.integration_detail, name='integration_detail'),
    path('manage/integrations/<int:pk>/delete/', views.integration_delete, name='integration_delete'),
    path('manage/integrations/<int:pk>/status/', views.integration_status, name='integration_status'),
    path('manage/journals/<int:pk>/integrations/', views.journal_integrations, name='journal_integrations'),
]
