import argparse
import os
import signal
import sys
from threading import Event, Thread

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from ...models import IntegrationInstance
from ...runner import TICK, WorkerBusy, supervise


def watch_parent(shutdown):
    try:
        os.read(sys.stdin.fileno(), 1)
    finally:
        shutdown.set()


class Command(BaseCommand):
    help = 'Запускает диспетчер процессов интеграций ClickLog.'
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument('--attached', action='store_true', help=argparse.SUPPRESS)

    def handle(self, *args, **options):
        try:
            IntegrationInstance.objects.exists()
        except DatabaseError as exc:
            raise CommandError('Хранилище интеграций недоступно. Проверьте базу и выполните migrate.') from exc
        shutdown = Event()
        attached = options['attached']
        if attached:
            Thread(target=watch_parent, args=(shutdown,), daemon=True).start()
        previous = signal.signal(signal.SIGTERM, lambda *_: shutdown.set())
        try:
            while not shutdown.is_set():
                try:
                    supervise(shutdown)
                    return
                except WorkerBusy as exc:
                    if not attached:
                        raise CommandError('Диспетчер интеграций уже запущен.') from exc
                    shutdown.wait(TICK)
        except KeyboardInterrupt:
            pass
        finally:
            signal.signal(signal.SIGTERM, previous)
