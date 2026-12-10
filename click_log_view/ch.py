"""Работа с ClickHouse: подключение и DDL для таблиц журналов."""
import re
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import clickhouse_connect
from django.conf import settings
from django.utils.translation import gettext

from .models import CH_TYPES, IDENT_RE, NotificationRule

_local = threading.local()
_db_ready = False
_ident_re = re.compile(IDENT_RE)
_sys_ident_re = re.compile(r'^_[a-z_]+$')


class ClickHouseError(Exception):
    pass


def client():
    global _db_ready
    c = getattr(_local, 'client', None)
    if c is None:
        cfg = settings.CLICKHOUSE
        try:
            c = clickhouse_connect.get_client(
                host=cfg['HOST'], port=cfg['PORT'], username=cfg['USER'], password=cfg['PASSWORD'],
                autogenerate_session_id=False,
                # now()/today() и параметры DateTime — в часовом поясе приложения
                settings={'session_timezone': settings.TIME_ZONE},
            )
        except Exception as e:
            raise ClickHouseError(gettext('Нет подключения к ClickHouse: %(e)s') % {'e': e})
        _local.client = c
    if not _db_ready:
        c.command(f'CREATE DATABASE IF NOT EXISTS {qi(settings.CLICKHOUSE["DATABASE"])}')
        _db_ready = True
    return c


def qi(name):
    """Экранирует идентификатор (имя таблицы/столбца). Допускаются только проверенные имена."""
    if not (_ident_re.match(name) or _sys_ident_re.match(name)):
        raise ClickHouseError(gettext('Недопустимое имя: %(name)s') % {'name': repr(name)})
    return f'`{name}`'


def qs(text):
    return "'" + str(text).replace('\\', '\\\\').replace("'", "\\'") + "'"


def table(journal):
    return f'{qi(settings.CLICKHOUSE["DATABASE"])}.{qi(journal.table_name)}'


def run(sql, params=None, settings_=None):
    try:
        return client().command(sql, parameters=params, settings=settings_)
    except ClickHouseError:
        raise
    except Exception as e:
        raise ClickHouseError(_short_error(e))


def query(sql, params=None):
    try:
        return client().query(sql, parameters=params)
    except ClickHouseError:
        raise
    except Exception as e:
        raise ClickHouseError(_short_error(e))


def insert(journal, rows, column_names):
    """Вставка строк; наивные datetime трактуются в часовом поясе приложения."""
    tz = ZoneInfo(settings.TIME_ZONE)
    data = [[v.replace(tzinfo=tz) if isinstance(v, datetime) and v.tzinfo is None else v for v in row]
            for row in rows]
    if '_created_at' in column_names and NotificationRule.objects.filter(journal=journal).exists():
        # Импорт может сохранять историческую дату. Для уведомлений нужна дата поступления.
        second = query('SELECT toUnixTimestamp(now())').result_rows[0][0]
        column_names = [*column_names, '_received_at']
        for row in data:
            row.append(second)
    try:
        client().insert(journal.table_name, data, column_names=column_names,
                        database=settings.CLICKHOUSE['DATABASE'])
    except ClickHouseError:
        raise
    except Exception as e:
        raise ClickHouseError(_short_error(e))


def update_row(journal, row_id, values):
    """values: [(Column, значение)]. Обновляет одну запись (мутация, синхронно)."""
    params, sets = {'_id': row_id}, []
    for i, (col, value) in enumerate(values):
        ptype = f'Nullable({col.param_type})' if col.nullable else col.param_type
        sets.append(f'{qi(col.name)} = {{p{i}:{ptype}}}')
        params[f'p{i}'] = value
    sets.append('`_updated_at` = now()')
    run(f'ALTER TABLE {table(journal)} UPDATE {", ".join(sets)} WHERE `_id` = {{_id:UUID}}',
        params, settings_={'mutations_sync': 2})


def delete_rows(journal, ids):
    if ids:
        run(f'DELETE FROM {table(journal)} WHERE `_id` IN {{ids:Array(UUID)}}', {'ids': list(ids)})


def _short_error(e):
    msg = str(e)
    m = re.search(r'Code: \d+\. DB::Exception: (.+?)(?:\(version|\. \(|$)', msg, re.S)
    return (m.group(1) if m else msg).strip()[:600]


# ---------------------------------------------------------------- DDL

def _column_def(field):
    return f'{qi(field.name)} {field.ch_type} COMMENT {qs(field.label)}'


def create_table(journal, fields=()):
    cols = [
        "`_id` UUID DEFAULT generateUUIDv4()",
        "`_created_at` DateTime DEFAULT now()",
        "`_created_by` LowCardinality(String) DEFAULT ''",
        "`_updated_at` Nullable(DateTime)",
    ] + [_column_def(f) for f in fields]
    run(f'CREATE TABLE IF NOT EXISTS {table(journal)} ({", ".join(cols)}) '
        f'ENGINE = MergeTree ORDER BY (`_created_at`, `_id`) COMMENT {qs(journal.name)}')


def drop_table(journal):
    run(f'DROP TABLE IF EXISTS {table(journal)}')


def rename_table(old_name, journal):
    db = qi(settings.CLICKHOUSE['DATABASE'])
    run(f'RENAME TABLE {db}.{qi(old_name)} TO {table(journal)}')


def add_column(journal, field):
    run(f'ALTER TABLE {table(journal)} ADD COLUMN {_column_def(field)}', settings_={'mutations_sync': 2})


def enable_notification_tracking(journal):
    run(f'ALTER TABLE {table(journal)} ADD COLUMN IF NOT EXISTS `_received_at` Nullable(DateTime), '
        'ADD INDEX IF NOT EXISTS notification_received_idx `_received_at` TYPE minmax GRANULARITY 1, '
        'ADD INDEX IF NOT EXISTS notification_updated_idx `_updated_at` TYPE minmax GRANULARITY 1')


def drop_column(journal, field):
    run(f'ALTER TABLE {table(journal)} DROP COLUMN IF EXISTS {qi(field.name)}', settings_={'mutations_sync': 2})


def check_conversion(journal, old, new):
    """Проверяет, что существующие данные переживут смену типа.

    ClickHouse при MODIFY COLUMN в Nullable-тип молча превращает непреобразуемые значения в NULL,
    поэтому проверяем заранее и отказываем, если что-то потеряется.
    """
    t, c = table(journal), qi(old.name)
    base = CH_TYPES[new.type]
    if CH_TYPES[old.type] != base and base != 'String':
        n, examples = query(
            f'SELECT count(), groupUniqArray(5)(toString({c})) FROM {t} '
            f'WHERE {c} IS NOT NULL AND accurateCastOrNull({c}, {qs(base)}) IS NULL').result_rows[0]
        if n:
            raise ClickHouseError(
                gettext(
                    '%(count)s знач. нельзя без потерь преобразовать в тип «%(type)s», например: %(examples)s'
                ) % {'count': n, 'type': new.get_type_display(),
                     'examples': ', '.join(repr(value) for value in examples)}
            )
    if old.nullable and not new.nullable:
        n = query(f'SELECT count() FROM {t} WHERE {c} IS NULL').result_rows[0][0]
        if n:
            raise ClickHouseError(
                gettext('в столбце %(n)s пустых (NULL) значений — заполните их или разрешите NULL') % {'n': n}
            )


def alter_column(journal, old, new):
    """Применяет изменения поля: тип/nullable, заголовок (комментарий), имя."""
    t = table(journal)
    if old.ch_type != new.ch_type:
        check_conversion(journal, old, new)
        run(f'ALTER TABLE {t} MODIFY COLUMN {qi(old.name)} {new.ch_type}', settings_={'mutations_sync': 2})
    if old.label != new.label:
        run(f'ALTER TABLE {t} COMMENT COLUMN {qi(old.name)} {qs(new.label)}')
    if old.name != new.name:
        run(f'ALTER TABLE {t} RENAME COLUMN {qi(old.name)} TO {qi(new.name)}', settings_={'mutations_sync': 2})


def table_stats():
    """Кол-во строк и объём по таблицам базы."""
    try:
        res = query('SELECT name, total_rows, total_bytes FROM system.tables WHERE database = {db:String}',
                    {'db': settings.CLICKHOUSE['DATABASE']})
        return {r[0]: (r[1] or 0, r[2] or 0) for r in res.result_rows}
    except ClickHouseError:
        return {}
