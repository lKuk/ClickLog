"""
ASGI config for click_log project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import asyncio
import os

from django.core.asgi import get_asgi_application

from click_log_bind.lifecycle import integration_service

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'click_log.settings')

django_application = get_asgi_application()
integration_service.start()


async def application(scope, receive, send):
    if scope['type'] != 'lifespan':
        await django_application(scope, receive, send)
        return

    while True:
        message = await receive()
        if message['type'] == 'lifespan.startup':
            integration_service.start()
            await send({'type': 'lifespan.startup.complete'})
        elif message['type'] == 'lifespan.shutdown':
            await asyncio.to_thread(integration_service.stop)
            await send({'type': 'lifespan.shutdown.complete'})
            return
