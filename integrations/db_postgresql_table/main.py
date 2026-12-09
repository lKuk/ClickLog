import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from math import isfinite
from pathlib import Path
from threading import Event, Thread

import psycopg
from psycopg import sql


PROTOCOL = 1
MAX_MESSAGE = 1024 * 1024
NETWORK_TIMEOUT = 4
PAGE_SIZE = 100
FIELD_KEY = re.compile(r'[a-z][a-z0-9_]*')
FIELD_TYPES = {
    'bool': 'boolean', 'date': 'date', 'numeric': 'decimal',
    **dict.fromkeys(('int2', 'int4', 'int8'), 'integer'),
    **dict.fromkeys(('float4', 'float8'), 'number'),
    **dict.fromkeys(('timestamp', 'timestamptz'), 'datetime'),
    **dict.fromkeys((
        'bpchar', 'varchar', 'text', 'name', 'uuid', 'time', 'timetz', 'interval',
        'bytea', 'json', 'jsonb', 'xml', 'inet', 'cidr', 'macaddr', 'macaddr8', 'bit', 'varbit',
    ), 'string'),
}
CURSOR_TYPES = {
    'int2', 'int4', 'int8', 'numeric', 'date', 'timestamp', 'timestamptz',
    'time', 'timetz', 'uuid', 'bytea',
}


class CommandError(ValueError):
    pass


class SourceError(ValueError):
    pass


def emit(kind, **payload):
    data = json.dumps({'type': kind, **payload}, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if len(data) > MAX_MESSAGE:
        raise ValueError('Размер сообщения превышает 1 МиБ.')
    sys.stdout.buffer.write(data + b'\n')
    sys.stdout.buffer.flush()


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Повторяющийся ключ JSON.')
        result[key] = value
    return result


def reject_nonfinite(value):
    raise ValueError('Неконечное число JSON.')


def read_command(stream):
    line = stream.readline(MAX_MESSAGE + 2)
    if not line:
        return None
    try:
        if len(line) > MAX_MESSAGE + 1 or not line.endswith(b'\n'):
            raise ValueError
        command = json.loads(line.decode('utf-8'), object_pairs_hook=unique_keys,
                             parse_constant=reject_nonfinite)
        if not isinstance(command, dict):
            raise ValueError
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise CommandError('Ожидается объект JSON в UTF-8 длиной до 1 МиБ с разделителем LF.') from exc
    return command


def parse_start(command):
    version = command.get('protocol')
    if command.get('type') != 'start' or type(version) is not int or version != PROTOCOL:
        raise CommandError('Ожидается команда start версии 1.')
    instance = command.get('instance_id')
    directory = command.get('state_dir')
    settings = command.get('settings')
    if (not isinstance(instance, str) or not instance or not isinstance(directory, str)
            or '\x00' in directory or not Path(directory).is_absolute() or not isinstance(settings, dict)):
        raise CommandError('Проверьте instance_id, state_dir и settings.')
    settings = {'port': 5432, 'schema': 'public', 'sslmode': 'verify-full',
                'interval_seconds': 60, **settings}
    for key in ('host', 'database', 'schema', 'table', 'cursor_column', 'username', 'password'):
        value = settings.get(key)
        if not isinstance(value, str) or not value.strip() or '\x00' in value:
            raise CommandError(f'Проверьте строковую настройку {key}.')
        try:
            value.encode('utf-8')
        except UnicodeError as exc:
            raise CommandError(f'Проверьте кодировку настройки {key}.') from exc
    for key, maximum in (('port', 65535), ('interval_seconds', 2147483647)):
        value = settings[key]
        if type(value) is not int or not 1 <= value <= maximum:
            raise CommandError(f'Настройка {key} должна быть целым числом от 1 до {maximum}.')
    if settings['sslmode'] not in ('disable', 'require', 'verify-ca', 'verify-full'):
        raise CommandError('Проверьте режим TLS (sslmode).')
    source = [settings[key] for key in ('host', 'port', 'database', 'schema', 'table', 'cursor_column')]
    digest = hashlib.sha256(json.dumps(source).encode('ascii')).hexdigest()
    return settings, Path(directory) / f'checkpoint_{digest}.json'


def load_checkpoint(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or 'position' not in data
            or (data['position'] is not None and not isinstance(data['position'], str))
            or not isinstance(data.get('source'), list)):
        raise ValueError('Повреждён файл позиции.')
    return data


def save_checkpoint(path, source, position):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump({'source': source, 'position': position}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def connect(settings):
    return psycopg.connect(
        host=settings['host'], port=settings['port'], dbname=settings['database'],
        user=settings['username'], password=settings['password'], sslmode=settings['sslmode'],
        connect_timeout=NETWORK_TIMEOUT, client_encoding='UTF8', gssencmode='disable',
        keepalives_idle=5, keepalives_interval=2, keepalives_count=2,
        options=f'-c statement_timeout={NETWORK_TIMEOUT * 1000} -c default_transaction_read_only=on '
                '-c search_path=pg_catalog -c datestyle=ISO,YMD -c timezone=UTC -c bytea_output=hex',
    )


def describe_table(cursor, settings):
    table = sql.Identifier(settings['schema'], settings['table'])
    # Удерживаем имя таблицы за тем же объектом до конца опроса.
    try:
        cursor.execute(sql.SQL('LOCK TABLE ONLY {} IN ACCESS SHARE MODE').format(table))
    except psycopg.errors.UndefinedTable as exc:
        raise SourceError('Таблица не найдена. Проверьте имя базы, схемы и таблицы.') from exc
    metadata = cursor.execute(
        """SELECT c.oid, c.relkind
           FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p')""",
        (settings['schema'], settings['table']),
    ).fetchone()
    if metadata is None:
        raise SourceError('Укажите обычную или секционированную таблицу PostgreSQL.')
    table_oid, relation_kind = metadata
    columns = cursor.execute(
        """SELECT a.attname, CASE WHEN n.nspname = 'pg_catalog' THEN t.typname END,
                  a.attnum, a.attnotnull, a.atttypmod
           FROM pg_attribute a
           JOIN pg_type t ON t.oid = a.atttypid
           JOIN pg_namespace n ON n.oid = t.typnamespace
           WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
           ORDER BY a.attnum""",
        (table_oid,),
    ).fetchall()
    selected = next((column for column in columns if column[0] == settings['cursor_column']), None)
    if selected is None:
        raise SourceError('Указанный столбец для опроса не найден в таблице.')
    name, pg_type, number, not_null, type_modifier = selected
    if not not_null:
        raise SourceError('Для опроса нужен столбец с ограничением NOT NULL.')
    if pg_type not in CURSOR_TYPES:
        raise SourceError('Тип выбранного столбца не поддерживается для хранения позиции опроса.')
    unique_index = cursor.execute(
        """SELECT 1 FROM pg_index
           WHERE indrelid = %s AND indisunique AND indisvalid AND indislive
             AND indpred IS NULL AND indnkeyatts = 1 AND indkey[0] = %s
           LIMIT 1""",
        (table_oid, number),
    ).fetchone()
    if not unique_index:
        raise SourceError('Для столбца опроса нужен уникальный индекс с одним ключевым столбцом без условия.')
    source = [table_oid, number, name, pg_type, type_modifier]
    source_table = sql.SQL('ONLY {}').format(table) if relation_kind == 'r' else table
    return source_table, source, pg_type, columns


def column_field(name, pg_type):
    kind = FIELD_TYPES[pg_type]
    if FIELD_KEY.fullmatch(name):
        key = f'{kind}_{name}'
    else:
        digest = hashlib.sha256(name.encode('utf-8')).hexdigest()
        key = f'postgresql_{kind}_{digest}'
    return {'key': key, 'label': name, 'type': kind, 'nullable': True}


def column_expression(name, pg_type):
    column = sql.Identifier(name)
    if FIELD_TYPES[pg_type] in ('string', 'date', 'datetime'):
        # Приведение к text сохраняет исходный JSON и позволяет обработать
        # даты вне диапазона Python отдельно для каждой строки.
        return sql.SQL('{}::text').format(column)
    return column


def record_value(value, kind):
    if value is None:
        return None
    if kind == 'datetime':
        value = datetime.fromisoformat(value)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    if kind == 'date':
        return date.fromisoformat(value).isoformat()
    if kind == 'decimal':
        if not value.is_finite():
            raise ValueError('Неконечное число PostgreSQL.')
        return format(value, 'f')
    if kind == 'number' and not isfinite(value):
        raise ValueError('Неконечное число PostgreSQL.')
    return value


def poll(settings, path, stop, announced):
    checkpoint = load_checkpoint(path)
    with connect(settings) as connection, connection.cursor() as cursor:
        if stop.is_set():
            return
        table, source, pg_type, columns = describe_table(cursor, settings)
        if checkpoint is not None and checkpoint['source'] != source:
            raise SourceError('Таблица или столбец изменились после сохранения позиции. Создайте новый экземпляр.')
        if stop.is_set():
            return
        supported = [(name, column_type) for name, column_type, *_ in columns if column_type in FIELD_TYPES]
        fields = [column_field(name, column_type) for name, column_type in supported]
        new_fields = [field for field in fields if field['key'] not in announced]
        if new_fields:
            emit('fields', fields=new_fields)
            announced.update(field['key'] for field in new_fields)

        column = sql.Identifier('src', settings['cursor_column'])
        if checkpoint is None:
            row = cursor.execute(
                sql.SQL('SELECT {key}::text FROM {table} AS src ORDER BY {key} DESC LIMIT 1').format(
                    key=column, table=table,
                )
            ).fetchone()
            if not stop.is_set():
                save_checkpoint(path, source, row[0] if row else None)
            return

        projection = sql.SQL(', ').join(column_expression(name, column_type) for name, column_type in supported)
        after = sql.SQL('WHERE {} > %s::{}').format(column, sql.Identifier('pg_catalog', pg_type))
        position = checkpoint['position']
        for _ in range(10):
            if stop.is_set():
                return
            query = sql.SQL(
                'SELECT {fields}, {key}::text FROM {table} AS src {where} ORDER BY {key} LIMIT %s'
            ).format(fields=projection, key=column, table=table,
                     where=after if position is not None else sql.SQL(''))
            params = (position, PAGE_SIZE) if position is not None else (PAGE_SIZE,)
            rows = cursor.execute(query, params).fetchall()
            for row in rows:
                if stop.is_set():
                    return
                try:
                    values = {field['key']: record_value(value, field['type']) for field, value in zip(fields, row)}
                    emit('record', values=values)
                except (ValueError, UnicodeError):
                    emit('error', code='invalid_record',
                         message='Строка пропущена. Значение несовместимо с JSON или запись превышает 1 МиБ.',
                         fatal=False)
            if rows:
                position = rows[-1][-1]
                save_checkpoint(path, source, position)
            if len(rows) < PAGE_SIZE:
                return


def wait_for_stop(stream, stop, errors):
    try:
        command = read_command(stream)
        if command is not None and command.get('type') != 'stop':
            raise CommandError('После запуска ожидается команда stop.')
    except (CommandError, OSError):
        errors.append('Ожидается корректная команда stop или закрытие stdin.')
    finally:
        stop.set()


def run(stream):
    try:
        command = read_command(stream)
        if command is None:
            return 0
        settings, path = parse_start(command)
    except (CommandError, OSError) as exc:
        message = str(exc) if isinstance(exc, CommandError) else 'Не удалось прочитать команду запуска.'
        emit('error', code='invalid_start', message=message, fatal=True)
        return 1

    emit('ready', protocol=PROTOCOL)
    stop = Event()
    errors = []
    Thread(target=wait_for_stop, args=(stream, stop, errors), daemon=True).start()
    announced = set()
    while not stop.is_set():
        try:
            poll(settings, path, stop, announced)
        except SourceError as exc:
            emit('error', code='source_error', message=str(exc), fatal=False)
        except psycopg.Error:
            emit('error', code='postgresql_error',
                 message='Ошибка PostgreSQL. Проверьте подключение, режим TLS и право SELECT на таблицу.', fatal=False)
        except BrokenPipeError:
            return 1
        except (OSError, ValueError):
            emit('error', code='state_error', message='Не удалось прочитать или сохранить позицию опроса.', fatal=True)
            return 1
        stop.wait(settings['interval_seconds'])
    if errors:
        emit('error', code='invalid_stop', message=errors[0], fatal=True)
        return 1
    return 0


if __name__ == '__main__':
    # Блокирующее чтение команды использует отдельный буфер от sys.stdin.
    command_stream = open(sys.stdin.fileno(), 'rb', closefd=False)
    try:
        sys.exit(run(command_stream))
    except BrokenPipeError:
        sys.exit(1)
