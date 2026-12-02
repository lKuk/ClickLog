import signal
from threading import Event

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from ...models import IntegrationInstance
from ...runner import WorkerBusy, supervise


class Command(BaseCommand):
    help = 'Запускает диспетчер процессов интеграций ClickLog.'
    requires_migrations_checks = True

    def handle(self, *args, **options):
        try:
            IntegrationInstance.objects.exists()
        except DatabaseError as exc:
            raise CommandError('Хранилище интеграций недоступно. Проверьте базу и выполните migrate.') from exc
        shutdown = Event()
        previous = signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
        try:
            supervise(shutdown)
        except KeyboardInterrupt:
            pass
        except WorkerBusy as exc:
            raise CommandError('Диспетчер интеграций уже запущен.') from exc
        finally:
            signal.signal(signal.SIGTERM, previous)
