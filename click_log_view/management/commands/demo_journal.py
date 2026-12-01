"""Создаёт демонстрационный журнал HTTP-запросов со сгенерированными данными."""
import random
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from click_log_view import ch
from click_log_view.models import Field, FieldType, Journal

FIELDS = [
    # label, name, type, extra
    ('Уровень', 'level', FieldType.CHOICE, {'choices': 'DEBUG\nINFO\nWARNING\nERROR\nCRITICAL'}),
    ('Сервис', 'service', FieldType.CHOICE, {'choices': 'api\nauth\nbilling\nsearch\nfrontend'}),
    ('Метод', 'method', FieldType.CHOICE, {'choices': 'GET\nPOST\nPUT\nDELETE'}),
    ('Путь', 'path', FieldType.STRING, {}),
    ('Код ответа', 'status', FieldType.INT, {}),
    ('Длительность, мс', 'duration_ms', FieldType.FLOAT, {}),
    ('Сумма', 'amount', FieldType.DECIMAL, {'show_in_list': False}),
    ('E-mail клиента', 'client_email', FieldType.EMAIL, {}),
    ('Бот', 'is_bot', FieldType.BOOL, {}),
    ('Дата операции', 'op_date', FieldType.DATE, {'show_in_list': False}),
    ('Реферер', 'referer', FieldType.URL, {'show_in_list': False}),
    ('Сообщение', 'message', FieldType.TEXT, {}),
    ('ID запроса', 'request_id', FieldType.UUID, {'show_in_list': False, 'searchable': False}),
]
PATHS = ['/api/v1/orders', '/api/v1/orders/{id}', '/api/v1/users/{id}', '/login', '/logout', '/search',
         '/api/v1/invoices', '/api/v1/payments', '/static/app.js', '/health']
MESSAGES = {
    'DEBUG': ['cache hit', 'sql: 3 queries', 'payload parsed'],
    'INFO': ['request completed', 'user logged in', 'order created', 'invoice sent'],
    'WARNING': ['slow query', 'retrying upstream', 'rate limit is close', 'deprecated parameter used'],
    'ERROR': ['upstream timeout', 'database connection refused', 'validation failed: amount < 0',
              'payment gateway returned 502'],
    'CRITICAL': ['out of memory', 'disk full on /var/lib/clickhouse'],
}


class Command(BaseCommand):
    help = 'Создаёт демонстрационный журнал HTTP-запросов (таблица demo_http_log) с данными.'

    def add_arguments(self, parser):
        parser.add_argument('--rows', type=int, default=20000)
        parser.add_argument('--days', type=int, default=60)

    def handle(self, rows, days, **opts):
        if Journal.objects.filter(table_name='demo_http_log').exists():
            raise CommandError('Демо-журнал уже существует (таблица demo_http_log).')
        journal = Journal(name='Демо: HTTP-запросы', table_name='demo_http_log', is_public=True,
                          description='Сгенерированные данные для проверки поиска, фильтров и сортировки.')
        fields = [Field(journal=journal, label=label, name=name, type=t, position=i, **extra)
                  for i, (label, name, t, extra) in enumerate(FIELDS)]
        ch.create_table(journal, fields)
        journal.save()
        for f in fields:
            f.journal = journal
            f.save()

        rnd = random.Random(42)
        now = datetime.now().replace(microsecond=0)
        emails = [f'user{i}@example.{rnd.choice(["com", "org", "ru"])}' for i in range(300)]
        data = []
        for _ in range(rows):
            level = rnd.choices(list(MESSAGES), weights=[15, 60, 15, 8, 2])[0]
            status = {'ERROR': rnd.choice([500, 502, 503, 504]), 'CRITICAL': 500,
                      'WARNING': rnd.choice([200, 404, 429])}.get(level, rnd.choice([200, 200, 200, 201, 204, 301]))
            created = now - timedelta(seconds=rnd.randint(0, days * 86400))
            data.append([
                level,
                rnd.choice(['api', 'auth', 'billing', 'search', 'frontend']),
                rnd.choice(['GET', 'GET', 'GET', 'POST', 'PUT', 'DELETE']),
                rnd.choice(PATHS).replace('{id}', str(rnd.randint(1, 5000))),
                status,
                round(rnd.lognormvariate(4, 1), 3),
                Decimal(rnd.randint(0, 5000000)) / 100 if rnd.random() < 0.3 else None,
                rnd.choice(emails) if rnd.random() < 0.8 else None,
                rnd.random() < 0.1,
                created.date() if rnd.random() < 0.5 else None,
                rnd.choice(['https://google.com/', 'https://ya.ru/', 'https://example.com/docs', None]),
                rnd.choice(MESSAGES[level]),
                uuid.UUID(int=rnd.getrandbits(128), version=4),
                created,
                rnd.choice(['system', 'collector', 'import']),
            ])
        names = [f.name for f in fields] + ['_created_at', '_created_by']
        for start in range(0, len(data), 50000):
            ch.insert(journal, data[start:start + 50000], names)
        self.stdout.write(self.style.SUCCESS(f'Журнал «{journal}» создан, записей: {rows}.'))
