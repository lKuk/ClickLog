import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
from concurrent.futures import Future
from pathlib import Path
from threading import Thread


PROTOCOL = 1
MAX_COMMAND_BYTES = 1024 * 1024
MAX_FIELDS = 256
FIELD_KEY = re.compile(r'[a-z][a-z0-9_]*\Z')


class CommandError(ValueError):
    pass


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CommandError('Ключи сообщения должны быть уникальными.')
        result[key] = value
    return result


def reject_nonfinite(value):
    raise CommandError('Сообщение содержит число вне формата JSON.')


def read_command(stream):
    line = stream.readline(MAX_COMMAND_BYTES + 2)
    if not line:
        return None
    if len(line) > MAX_COMMAND_BYTES + 1 or not line.endswith(b'\n'):
        raise CommandError('Нарушена длина команды или отсутствует разделитель LF.')
    try:
        command = json.loads(
            line.decode('utf-8'), object_pairs_hook=unique_keys,
            parse_constant=reject_nonfinite,
        )
    except (ValueError, RecursionError) as exc:
        raise CommandError('Ожидается команда в формате JSON UTF-8.') from exc
    if not isinstance(command, dict):
        raise CommandError('Команда должна быть объектом JSON.')
    return command


def emit(message_type, **payload):
    line = json.dumps({'type': message_type, **payload}, ensure_ascii=False)
    sys.stdout.buffer.write(line.encode('utf-8') + b'\n')
    sys.stdout.buffer.flush()


def read_delimiter(settings, name, default):
    value = settings.get(name, default)
    if not isinstance(value, str) or not value:
        raise CommandError(f'Требуется непустая строка {name}.')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as exc:
        raise CommandError(f'Требуется строка {name} в UTF-8.') from exc
    return value


def parse_start(command):
    if command.get('type') != 'start':
        raise CommandError('Первой командой должна быть start.')
    version = command.get('protocol')
    if type(version) is not int or version != PROTOCOL:
        raise CommandError('Поддерживается только версия протокола 1.')
    instance_id = command.get('instance_id')
    state_dir = command.get('state_dir')
    if not isinstance(instance_id, str) or not instance_id:
        raise CommandError('Требуется непустой instance_id.')
    if not isinstance(state_dir, str) or not Path(state_dir).is_absolute():
        raise CommandError('Требуется абсолютный путь state_dir.')
    settings = command.get('settings')
    if not isinstance(settings, dict):
        raise CommandError('Настройки должны быть объектом JSON.')

    host = settings.get('host', '127.0.0.1')
    if not isinstance(host, str):
        raise CommandError('Требуется IPv4- или IPv6-адрес в настройке host.')
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise CommandError('Требуется IPv4- или IPv6-адрес в настройке host.') from exc

    port = settings.get('port')
    if type(port) is not int or not 1 <= port <= 65535:
        raise CommandError('Требуется целочисленный port от 1 до 65535.')
    delimiter = read_delimiter(settings, 'delimiter', '|')
    header_delimiter = read_delimiter(settings, 'header_delimiter', '=')
    return address, port, delimiter, header_delimiter


def wait_for_stop(stream, result):
    try:
        command = read_command(stream)
        if command is not None and command.get('type') != 'stop':
            raise CommandError('После запуска ожидается команда stop.')
    except (CommandError, OSError) as exc:
        result.set_exception(exc)
    else:
        result.set_result(None)


def split_field(part, index, header_delimiter):
    header, separator, value = part.partition(header_delimiter)
    label = header.strip()
    if not separator or not label:
        return f'field_{index}', f'Поле {index}', part
    if FIELD_KEY.fullmatch(label) and not label.startswith(('field_', 'header_')):
        return label, label, value
    digest = hashlib.sha256(label.encode('utf-8')).hexdigest()
    return f'header_{digest}', label, value


def receive_records(listener, delimiter, header_delimiter, stop):
    announced = set()
    while not stop.done():
        try:
            packet = listener.recv(65535)
        except TimeoutError:
            continue
        if stop.done():
            break

        try:
            text = packet.decode('utf-8')
        except UnicodeDecodeError:
            emit('error', code='invalid_utf8', message='Датаграмма содержит некорректный UTF-8.', fatal=False)
            continue
        parts = text.split(delimiter, MAX_FIELDS)
        if len(parts) > MAX_FIELDS:
            emit('error', code='too_many_fields', message=f'В датаграмме больше {MAX_FIELDS} полей.', fatal=False)
            continue

        values = {}
        new_fields = []
        for index, part in enumerate(parts, start=1):
            key, label, value = split_field(part, index, header_delimiter)
            values[key] = value
            if key not in announced:
                announced.add(key)
                new_fields.append({'key': key, 'label': label, 'type': 'string', 'nullable': False})
        if new_fields:
            emit('fields', fields=new_fields)
        emit('record', values=values)
    stop.result()


def run(stream):
    try:
        command = read_command(stream)
        if command is None:
            return 0
        address, port, delimiter, header_delimiter = parse_start(command)
    except CommandError as exc:
        emit('error', code='invalid_start', message=str(exc), fatal=True)
        return 1

    family = socket.AF_INET if address.version == 4 else socket.AF_INET6
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as listener:
            if os.name == 'nt':
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            if family == socket.AF_INET6:
                listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            listener.bind((str(address), port))
            listener.settimeout(0.2)
            emit('ready', protocol=PROTOCOL)

            stop = Future()
            Thread(target=wait_for_stop, args=(stream, stop), daemon=True).start()
            receive_records(listener, delimiter, header_delimiter, stop)
    except CommandError as exc:
        emit('error', code='invalid_command', message=str(exc), fatal=True)
        return 1
    except OSError as exc:
        emit('error', code='io_error', message=f'Ошибка ввода-вывода: {exc.strerror or exc}', fatal=True)
        return 1
    return 0


if __name__ == '__main__':
    # Separate the reader from sys.stdin so a blocked command read cannot lock it at shutdown.
    command_stream = open(sys.stdin.fileno(), 'rb', closefd=False)
    try:
        sys.exit(run(command_stream))
    except BrokenPipeError:
        sys.exit(1)
