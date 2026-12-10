from django.urls import path

from . import board_views, manage_views, notifications, views

urlpatterns = [
    path('', views.home, name='home'),
    path('dashboard/', board_views.dashboard, name='dashboard'),
    path('notifications/', notifications.notification_list, name='notification_list'),
    path('notifications/poll/', notifications.notification_poll, name='notification_poll'),
    path('notifications/notices/dismiss-all/', notifications.notification_dismiss_all, name='notification_dismiss_all'),
    path('notifications/notices/<int:pk>/dismiss/', notifications.notification_dismiss, name='notification_dismiss'),
    path('notifications/<int:pk>/', notifications.notification_edit, name='notification_edit'),
    path('notifications/<int:pk>/delete/', notifications.notification_delete, name='notification_delete'),

    path('j/<int:pk>/', views.journal_data, name='journal_data'),
    path('j/<int:pk>/pivot/', views.journal_pivot, name='journal_pivot'),
    path('j/<int:pk>/board/', board_views.journal_board, name='journal_board'),
    path('j/<int:pk>/board/widgets/<slug:widget_id>/', board_views.journal_board_widget,
         name='journal_board_widget'),
    path('j/<int:pk>/export/', views.journal_export, name='journal_export'),
    path('j/<int:pk>/import/', views.journal_import, name='journal_import'),
    path('j/<int:pk>/values/', views.journal_values, name='journal_values'),
    path('j/<int:pk>/notifications/new/', notifications.notification_create, name='notification_create'),
    path('j/<int:pk>/records/new/', views.record_create, name='record_create'),
    path('j/<int:pk>/records/new/size/', views.record_dialog_size, name='record_dialog_size'),
    path('j/<int:pk>/records/delete/', views.records_delete, name='records_delete'),
    path('j/<int:pk>/records/<uuid:rid>/', views.record_edit, name='record_edit'),
    path('j/<int:pk>/views/save/', views.view_save, name='view_save'),
    path('j/<int:pk>/views/<int:vid>/default/', views.view_set_default, name='view_set_default'),
    path('j/<int:pk>/views/<int:vid>/delete/', views.view_delete, name='view_delete'),

    path('manage/journals/', manage_views.journal_list, name='manage_journals'),
    path('manage/journals/new/', manage_views.journal_create, name='manage_journal_create'),
    path('manage/journals/<int:pk>/', manage_views.journal_edit, name='manage_journal_edit'),
    path('manage/journals/<int:pk>/delete/', manage_views.journal_delete, name='manage_journal_delete'),
    path('manage/journals/<int:pk>/fields/', manage_views.fields_list, name='manage_fields'),
    path('manage/journals/<int:pk>/fields/new/', manage_views.field_create, name='manage_field_create'),
    path('manage/journals/<int:pk>/fields/<int:fid>/', manage_views.field_edit, name='manage_field_edit'),
    path('manage/journals/<int:pk>/fields/<int:fid>/delete/', manage_views.field_delete,
         name='manage_field_delete'),
]
