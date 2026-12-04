from django.contrib import admin
from django.urls import include, path
from django.views.i18n import JavaScriptCatalog, set_language

urlpatterns = [
    path('language/', set_language, name='set_language'),
    path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript_catalog'),
    path('django-admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('', include('click_log_view.urls')),
    path('', include('click_log_bind.urls')),
]
