from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path('login/', auth_views.LoginView.as_view(template_name='accounts/login.html',
                                                redirect_authenticated_user=True), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('password/', views.password_change, name='password_change'),

    path('manage/users/', views.user_list, name='user_list'),
    path('manage/users/new/', views.user_create, name='user_create'),
    path('manage/users/<int:pk>/', views.user_edit, name='user_edit'),
    path('manage/users/<int:pk>/password/', views.user_password, name='user_password'),
    path('manage/users/<int:pk>/delete/', views.user_delete, name='user_delete'),
]
