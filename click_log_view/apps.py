from django.apps import AppConfig


class ClickLogViewConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'click_log_view'
    # Keep the existing migration history, table names, and permissions.
    label = 'journals'
