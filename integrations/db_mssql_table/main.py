import hashlib
import json
import os
import re
import sys
from contextlib import closing
from datetime import timezone
from pathlib import Path
from threading import Event, Thread

import pyodbc


PROTOCOL = 1
MAX_MESSAGE = 1024 * 1024
NETWORK_TIMEOUT = 4
ODBC_DRIVERS = ('ODBC Driver 18 for SQL Server', 'ODBC Driver 17 for SQL Server')
FIELD_KEY = re.compile(r'[a-z][a-z0-9_]*')
TEXT_TYPES = {
    'char', 'nchar', 'varchar', 'nvarchar', 'text', 'ntext', 'xml',
    'uniqueidentifier', 'time', 'binary', 'varbinary', 'image', 'timestamp',
}
FIELD_TYPES = {
    'bit': 'boolean', 'date': 'date', 'datetimeoffset': 'datetime',
    **dict.fromkeys(('tinyint', 'smallint', 'int', 'bigint'), 'integer'),
    **dict.fromkeys(('decimal', 'numeric', 'smallmoney', 'money'), 'decimal'),
    **dict.fromkeys(('float', 'real'), 'number'),
    **dict.fromkeys(('smalldatetime', 'datetime', 'datetime2'), 'datetime'),
    **dict.fromkeys(TEXT_TYPES, 'string'),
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
    settings = {'port': 1433, 'schema': 'dbo', 'trust_server_certificate': False,
                'interval_seconds': 60, **settings}
    for key in ('host', 'database', 'schema', 'table', 'username', 'password'):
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
    if type(settings['trust_server_certificate']) is not bool:
        raise CommandError('Настройка trust_server_certificate должна быть логической.')
    if any(len(settings[key].encode('utf-16-le')) > 256 for key in ('database', 'schema', 'table')):
        raise CommandError('Имя базы, схемы или таблицы превышает допустимую длину.')
    source = [settings[key] for key in ('host', 'port', 'database', 'schema', 'table')]
    digest = hashlib.sha256(json.dumps(source).encode('ascii')).hexdigest()
    return settings, Path(directory) / f'checkpoint_{digest}.json'


def identifier(name):
    return '[' + name.replace(']', ']]') + ']'


def connect(settings):
    def attribute(value):
        return '{' + value.replace('}', '}}') + '}'

    server = f"tcp:{settings['host']},{settings['port']}"
    trust = 'yes' if settings['trust_server_certificate'] else 'no'
    installed = pyodbc.drivers()
    driver = next((name for name in ODBC_DRIVERS if name in installed), None)
    if driver is None:
        raise SourceError('Установите Microsoft ODBC Driver 18 или 17 for SQL Server.')
    return pyodbc.connect(
        f'DRIVER={attribute(driver)};'
        f'SERVER={attribute(server)};DATABASE={attribute(settings["database"])};'
        f'UID={attribute(settings["username"])};PWD={attribute(settings["password"])};'
        f'Encrypt=yes;TrustServerCertificate={trust};ConnectRetryCount=0;',
        timeout=NETWORK_TIMEOUT, autocommit=False,
    )


def load_checkpoint(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    if (not isinstance(data, dict) or type(data.get('version')) is not int
            or data['version'] < 0 or not isinstance(data.get('table'), list)):
        raise ValueError('Повреждён файл позиции.')
    return data


def save_checkpoint(path, table, version):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        json.dump({'table': table, 'version': version}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def column_field(name, sql_type):
    kind = FIELD_TYPES[sql_type]
    if FIELD_KEY.fullmatch(name) and not name.startswith('mssql_'):
        key = f'{kind}_{name}'
    else:
        digest = hashlib.sha256(name.encode('utf-8')).hexdigest()
        key = f'mssql_{kind}_{digest}'
    return {'key': key, 'label': name, 'type': kind, 'nullable': True}


def column_expression(name, sql_type):
    column = 'src.' + identifier(name)
    if sql_type in ('datetimeoffset', 'time'):
        return f'CONVERT(nvarchar(48), {column}, 127)'
    return column


def record_value(value, kind):
    if value is None:
        return None
    if kind == 'datetime':
        if isinstance(value, str):
            return value.replace(' ', 'T', 1).replace(' ', '')
        return value.replace(tzinfo=timezone.utc).isoformat()
    if kind == 'date':
        return value.isoformat()
    if kind == 'decimal':
        return format(value, 'f')
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


def poll(settings, path, stop, announced):
    table = '.'.join(identifier(settings[key]) for key in ('schema', 'table'))
    checkpoint = load_checkpoint(path)
    with closing(connect(settings)) as connection:
        connection.timeout = NETWORK_TIMEOUT
        if stop.is_set():
            return
        cursor = connection.cursor()
        cursor.execute('SET TRANSACTION ISOLATION LEVEL SNAPSHOT')
        metadata = cursor.execute(
            """SELECT object_id, create_date, CHANGE_TRACKING_MIN_VALID_VERSION(object_id),
                      CHANGE_TRACKING_CURRENT_VERSION(), HAS_PERMS_BY_NAME(?, 'OBJECT', 'VIEW CHANGE TRACKING')
               FROM sys.tables WHERE object_id = OBJECT_ID(?, 'U')""",
            table, table,
        ).fetchone()
        if not metadata or metadata[2] is None or metadata[3] is None or metadata[4] != 1:
            raise SourceError('Проверьте таблицу, права доступа и настройки Change Tracking.')
        object_id, created, minimum, current, _ = metadata
        table_identity = [object_id, created.isoformat()]
        if checkpoint and (checkpoint['table'] != table_identity or not minimum <= checkpoint['version'] <= current):
            raise SourceError('Сохранённая позиция недоступна в Change Tracking. Проверьте срок хранения и состояние таблицы.')
        if stop.is_set():
            return
        columns = cursor.execute(
            """SELECT c.name, TYPE_NAME(c.system_type_id), ic.key_ordinal
               FROM sys.columns AS c
               LEFT JOIN sys.indexes AS i ON i.object_id = c.object_id AND i.is_primary_key = 1
               LEFT JOIN sys.index_columns AS ic ON ic.object_id = i.object_id
                   AND ic.index_id = i.index_id AND ic.column_id = c.column_id
               WHERE c.object_id = ? AND c.is_hidden = 0
               ORDER BY c.column_id""",
            object_id,
        ).fetchall()
        primary_key = [identifier(name) for name, _, ordinal in columns if ordinal]
        supported = [(name, sql_type) for name, sql_type, _ in columns if sql_type in FIELD_TYPES]
        if not primary_key or not supported:
            raise SourceError('Требуется первичный ключ и хотя бы один столбец поддерживаемого типа.')
        if stop.is_set():
            return
        fields = [column_field(name, sql_type) for name, sql_type in supported]
        new_fields = [field for field in fields if field['key'] not in announced]
        if new_fields:
            emit('fields', fields=new_fields)
            announced.update(field['key'] for field in new_fields)
        if checkpoint and checkpoint['version'] < current:
            projection = ', '.join(column_expression(name, sql_type) for name, sql_type in supported)
            join = ' AND '.join(f'src.{key} = ct.{key}' for key in primary_key)
            cursor.execute(
                f"""SELECT {projection} FROM CHANGETABLE(CHANGES {table}, ?) AS ct
                    INNER JOIN {table} AS src ON {join}
                    WHERE ct.SYS_CHANGE_OPERATION = 'I' AND ct.SYS_CHANGE_VERSION <= ?""",
                checkpoint['version'], current,
            )
            for row in cursor:
                if stop.is_set():
                    return
                try:
                    values = {field['key']: record_value(value, field['type']) for field, value in zip(fields, row)}
                    emit('record', values=values)
                except (ValueError, UnicodeError):
                    emit('error', code='invalid_record',
                         message='Строка пропущена. Значение несовместимо с JSON или запись превышает 1 МиБ.',
                         fatal=False)
        connection.commit()
        if not stop.is_set() and (checkpoint is None or checkpoint['version'] != current):
            save_checkpoint(path, table_identity, current)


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
        except pyodbc.Error:
            emit('error', code='mssql_error',
                 message='Ошибка SQL Server. Проверьте подключение, драйвер, права и режим SNAPSHOT.', fatal=False)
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
