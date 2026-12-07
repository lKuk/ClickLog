import asyncio
import json
import math
import sys
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Thread

import asyncssh


PROTOCOL = 1
MAX_COMMAND_BYTES = 1024 * 1024
MAX_OUTPUT_BYTES = 16 * 1024
POLL_TIMEOUT = 15
MAX_INT64 = 2 ** 63 - 1

COLLECT_SCRIPT = b"""
set -eu
export LC_ALL=C
test "$(uname -s)" = Linux
printf 'hostname=%s\n' "$(uname -n)"
printf 'kernel_release=%s\n' "$(uname -r)"
printf 'architecture=%s\n' "$(uname -m)"
if [ -r /etc/os-release ]; then
    awk -F= '$1 == "ID" {print "os_id=" $2; exit}' /etc/os-release
fi
awk '{print "uptime_seconds=" $1}' /proc/uptime
awk '/^cpu[0-9]+ / {count++} END {print "cpu_count=" count}' /proc/stat
awk '{print "load_1m=" $1; print "load_5m=" $2; print "load_15m=" $3}' /proc/loadavg
awk '
    $1 == "MemTotal:" {print "memory_total_kib=" $2}
    $1 == "MemAvailable:" {print "memory_available_kib=" $2}
' /proc/meminfo
disk=$(df -Pk /)
printf '%s\n' "$disk" | awk 'NR == 2 {print "root_total_kib=" $2; print "root_available_kib=" $4}'
"""


class CommandError(ValueError):
    pass


class KnownHostsError(Exception):
    pass


@dataclass(frozen=True)
class ConnectionSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)
    host_key: asyncssh.SSHKey | None
    interval_seconds: int


def emit(kind, **data):
    message = json.dumps({'type': kind, **data}, ensure_ascii=False, allow_nan=False)
    sys.stdout.buffer.write(message.encode('utf-8') + b'\n')
    sys.stdout.buffer.flush()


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
        command = json.loads(line.decode('utf-8'), object_pairs_hook=unique_keys, parse_constant=reject_nonfinite)
    except (ValueError, RecursionError) as exc:
        raise CommandError('Ожидается команда в формате JSON UTF-8.') from exc
    if not isinstance(command, dict):
        raise CommandError('Команда должна быть объектом JSON.')
    return command


def read_host_key(value):
    if isinstance(value, str) and not value.strip():
        return None
    try:
        if not isinstance(value, str) or len(value.strip().splitlines()) != 1:
            raise ValueError
        return asyncssh.import_public_key(value.strip())
    except (ValueError, asyncssh.KeyImportError) as exc:
        raise CommandError('Проверьте публичный ключ SSH-сервера в формате OpenSSH.') from exc


def parse_start(command):
    if command.get('type') != 'start':
        raise CommandError('Первой командой должна быть start.')
    version = command.get('protocol')
    if type(version) is not int or version != PROTOCOL:
        raise CommandError('Поддерживается только версия протокола 1.')
    instance_id = command.get('instance_id')
    if not isinstance(instance_id, str) or not instance_id:
        raise CommandError('Требуется непустой instance_id.')
    state_dir = command.get('state_dir')
    if not isinstance(state_dir, str) or not Path(state_dir).is_absolute():
        raise CommandError('Требуется абсолютный путь state_dir.')

    settings = command.get('settings')
    if not isinstance(settings, dict):
        raise CommandError('Настройки должны быть объектом JSON.')
    host = settings.get('host')
    if not isinstance(host, str) or not host.strip() or any(char.isspace() for char in host.strip()):
        raise CommandError('Укажите DNS-имя или IP-адрес SSH-сервера.')
    port = settings.get('port', 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise CommandError('Укажите целочисленный порт SSH от 1 до 65535.')
    username = settings.get('username')
    password = settings.get('password')
    if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
        raise CommandError('Укажите логин и пароль SSH.')
    interval = settings.get('interval_seconds', 60)
    if type(interval) is not int or not 1 <= interval <= 2147483647:
        raise CommandError('Укажите целочисленный интервал опроса от 1 до 2147483647 секунд.')
    try:
        host.strip().encode('utf-8')
        username.encode('utf-8')
        password.encode('utf-8')
    except UnicodeError as exc:
        raise CommandError('Проверьте кодировку настроек SSH.') from exc
    return ConnectionSettings(host.strip(), port, username, password,
                              read_host_key(settings.get('host_key', '')), interval)


def parse_metrics(output):
    raw = {}
    for line in output.decode('utf-8').split('\n'):
        if not line:
            continue
        key, separator, value = line.partition('=')
        if not separator or key in raw:
            raise ValueError
        raw[key] = value

    values = {}
    for key in ('hostname', 'kernel_release', 'architecture'):
        if not raw[key]:
            raise ValueError
        values[key] = raw[key]
    if raw.get('os_id'):
        values['os_id'] = raw['os_id'].strip('\'"')
    for key in ('uptime_seconds', 'load_1m', 'load_5m', 'load_15m'):
        number = float(raw[key])
        if not math.isfinite(number) or number < 0:
            raise ValueError
        values[key] = number
    cpu_count = int(raw['cpu_count'])
    if not 1 <= cpu_count <= MAX_INT64:
        raise ValueError
    values['cpu_count'] = cpu_count
    for key in ('memory_total', 'memory_available', 'root_total', 'root_available'):
        if key == 'memory_available' and 'memory_available_kib' not in raw:
            continue
        size = int(raw[f'{key}_kib']) * 1024
        if key == 'root_available':
            size = max(0, size)
        if not 0 <= size <= MAX_INT64:
            raise ValueError
        values[f'{key}_bytes'] = size
    return values


def load_known_hosts(host_key):
    if host_key is not None:
        return ([host_key], [], [])
    try:
        path = Path.home() / '.ssh' / 'known_hosts'
        return asyncssh.read_known_hosts(str(path))
    except (RuntimeError, FileNotFoundError) as exc:
        message = 'Не найден ~/.ssh/known_hosts диспетчера ClickLog. Укажите ключ SSH-сервера вручную.'
        raise KnownHostsError(message) from exc
    except (OSError, ValueError) as exc:
        raise KnownHostsError('Не удалось прочитать ~/.ssh/known_hosts диспетчера ClickLog.') from exc


async def collect(settings):
    async with asyncssh.connect(
        settings.host, port=settings.port, username=settings.username, password=settings.password,
        known_hosts=load_known_hosts(settings.host_key), config=None, client_keys=None, agent_path=None,
        preferred_auth=('password', 'keyboard-interactive'),
    ) as connection:
        process = await connection.create_process(
            'sh -s', input=COLLECT_SCRIPT, encoding=None, stderr=asyncssh.DEVNULL,
        )
        try:
            await process.stdout.readexactly(MAX_OUTPUT_BYTES + 1)
        except asyncio.IncompleteReadError as exc:
            output = exc.partial
        else:
            raise ValueError
        await process.wait(check=True)
        return parse_metrics(output)


async def poll(settings):
    while True:
        try:
            async with asyncio.timeout(POLL_TIMEOUT):
                values = await collect(settings)
        except TimeoutError:
            emit('error', code='timeout', message='Истекло время ожидания ответа по SSH.', fatal=False)
        except KnownHostsError as exc:
            emit('error', code='known_hosts_unavailable', message=str(exc), fatal=False)
        except asyncssh.HostKeyNotVerifiable:
            message = ('Публичный ключ SSH-сервера не совпадает с заданным.' if settings.host_key is not None
                       else 'Публичный ключ SSH-сервера не подтверждён в ~/.ssh/known_hosts.')
            emit('error', code='host_key_mismatch', message=message, fatal=False)
        except asyncssh.PermissionDenied:
            emit('error', code='authentication_failed', message='SSH-сервер отклонил логин или пароль.',
                 fatal=False)
        except (asyncssh.ProcessError, KeyError, ValueError):
            emit('error', code='invalid_metrics', message='Не удалось получить системные показатели Linux.',
                 fatal=False)
        except (asyncssh.Error, OSError):
            emit('error', code='ssh_error', message='Не удалось обменяться данными с SSH-сервером.', fatal=False)
        else:
            emit('record', values=values)
        await asyncio.sleep(settings.interval_seconds)


def wait_for_stop(stream, loop, stop):
    try:
        command = read_command(stream)
        if command is not None and command.get('type') != 'stop':
            raise CommandError('После запуска ожидается команда stop.')
    except (CommandError, OSError):
        callback = stop.set_exception
        result = CommandError('Ожидалась корректная команда stop или закрытие stdin.')
    else:
        callback = stop.set_result
        result = None
    with suppress(RuntimeError):
        loop.call_soon_threadsafe(callback, result)


async def run(stream, settings):
    emit('ready', protocol=PROTOCOL)
    loop = asyncio.get_running_loop()
    stop = loop.create_future()
    Thread(target=wait_for_stop, args=(stream, loop, stop), daemon=True).start()
    worker = asyncio.create_task(poll(settings))
    try:
        done, _ = await asyncio.wait((stop, worker), return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        if not worker.done():
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


def main(stream):
    try:
        command = read_command(stream)
        if command is None:
            return 0
        settings = parse_start(command)
    except (CommandError, OSError) as exc:
        message = str(exc) if isinstance(exc, CommandError) else 'Не удалось прочитать команду запуска.'
        emit('error', code='invalid_start', message=message, fatal=True)
        return 1
    try:
        asyncio.run(run(stream, settings))
    except CommandError as exc:
        emit('error', code='invalid_stop', message=str(exc), fatal=True)
        return 1
    except Exception:
        emit('error', code='internal_error', message='Внутренняя ошибка интеграции Мониторинг ОС Linux по SSH.', fatal=True)
        return 1
    return 0


if __name__ == '__main__':
    # Отдельный буфер stdin позволяет завершиться, если чтение команды ещё заблокировано.
    sys.exit(main(open(0, 'rb', closefd=False)))
