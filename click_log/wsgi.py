"""
WSGI config for click_log project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

from click_log_bind.lifecycle import integration_service

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'click_log.settings')

application = get_wsgi_application()
integration_service.start()
