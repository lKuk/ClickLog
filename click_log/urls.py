from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('', include('click_log_view.urls')),
    path('', include('click_log_bind.urls')),
]
