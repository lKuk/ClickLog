import json
import os
import queue
import signal
import subprocess
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager, suppress
from pathlib import Path

from django.conf import settings
from django.db import DatabaseError, close_old_connections, connections
from django.db.models import F
from django.utils.translation import gettext_noop

from click_log_view.ch import ClickHouseError

from .catalog import MAX_MESSAGE, VERSION, descriptors, discover, read_json, settings_values
from .ingest import parse_record, store_record
from .models import IntegrationInstance


Status = IntegrationInstance.Status
TICK = 0.5
START_TIMEOUT = 15
STOP_TIMEOUT = 5
PREVIEW_LIMIT = 240
END = object()


class WorkerBusy(Exception):
    pass


class ProtocolError(ValueError):
    pass


def state_directory():
    return Path(settings.INTEGRATION_STATE_DIR).resolve()


def worker_online():
    try:
        return time.time() - (state_directory() / 'heartbeat').stat().st_mtime < 5
    except OSError:
        return False


@contextmanager
def worker_lock(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / 'worker.lock').open('a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise WorkerBusy from exc
        yield


def send(process, command):
    data = json.dumps(command, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if len(data) > MAX_MESSAGE:
        raise ProtocolError('Команда превышает размер 1 МиБ.')
    process.stdin.write(data + b'\n')
    process.stdin.flush()


def read_output(stream, messages, done):
    try:
        while not done.is_set():
            line = stream.readline(MAX_MESSAGE + 2)
            if not line:
                break
            while not done.is_set():
                try:
                    messages.put(line, timeout=TICK)
                    break
                except queue.Full:
                    pass
            if len(line) > MAX_MESSAGE + 1 or not line.endswith(b'\n'):
                break
    except OSError:
        pass
    finally:
        while not done.is_set():
            try:
                messages.put(END, timeout=TICK)
                break
            except queue.Full:
                pass


def parse_message(line):
    if len(line) > MAX_MESSAGE + 1 or not line.endswith(b'\n'):
        raise ProtocolError('Размер или разделитель сообщения не соответствует протоколу.')
    try:
        message = read_json(line)
    except (ValueError, RecursionError) as exc:
        raise ProtocolError('Процесс отправил некорректный JSON.') from exc
    if not isinstance(message, dict) or not isinstance(message.get('type'), str):
        raise ProtocolError('Сообщение процесса должно содержать тип.')
    return message


def end_process(process, stopping):
    stopping.set()
    if process.poll() is not None:
        return
    try:
        process.wait(timeout=STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        if os.name == 'nt':
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=STOP_TIMEOUT)
            if process.poll() is None:
                process.kill()
        else:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=STOP_TIMEOUT)


def write_commands(process, command, result, stopping):
    try:
        send(process, command)
    except (ValueError, OSError) as exc:
        result.set_exception(exc)
    else:
        result.set_result(None)
        stopping.wait()
        with suppress(OSError):
            send(process, {'type': 'stop'})


class InstanceWorker(threading.Thread):
    def __init__(self, instance, package):
        super().__init__(daemon=True, name=f'integration-{instance.pk}')
        self.instance = instance
        self.package = package
        self.stop_requested = threading.Event()
        self.active = package.fields.copy()
        self.discovered = instance.discovered_fields.copy() if package.dynamic else {}
        self.confirmed = set(instance.confirmed_fields) if instance.field_scope == package.fingerprint else set()
        self.preview = instance.preview_values.copy() if instance.field_scope == package.fingerprint else {}
        self.preview_dirty = False
        self.next_preview_write = 0
        self.diagnostic = ''

    def current(self):
        return IntegrationInstance.objects.filter(pk=self.instance.pk, generation=self.instance.generation)

    def report(self, text):
        if text != self.diagnostic:
            self.current().filter(wanted=True).update(diagnostic=text[:600])
            self.diagnostic = text

    def announce(self, message):
        if not self.package.dynamic:
            raise ProtocolError('Манифест запрещает динамические поля.')
        try:
            incoming = descriptors(message.get('fields'), source_fields=True)
        except ValueError as exc:
            raise ProtocolError('Получено некорректное описание динамических полей.') from exc
        known = self.discovered | self.active
        for key, spec in incoming.items():
            if key in known and any(known[key][prop] != spec[prop] for prop in ('type', 'nullable')):
                raise ProtocolError(f'Описание поля «{known[key]["label"]}» конфликтует с предыдущим.')
        self.active.update(incoming)
        self.discovered.update({key: spec for key, spec in incoming.items() if key not in self.package.fields})
        self.confirmed.update(incoming.keys() - self.package.fields.keys())
        self.current().filter(wanted=True).update(discovered_fields=self.discovered,
                                                 confirmed_fields=sorted(self.confirmed))

    def remember_values(self, values):
        for key, value in values.items():
            if isinstance(value, str):
                text = value or '""'
                if len(text) > PREVIEW_LIMIT:
                    text = text[:PREVIEW_LIMIT] + '…'
            else:
                text = json.dumps(value)
            if self.preview.get(key) != text:
                self.preview[key] = text
                self.preview_dirty = True

    def save_preview(self, *, force=False):
        now = time.monotonic()
        if not self.preview_dirty or (not force and now < self.next_preview_write):
            return
        self.next_preview_write = now + TICK
        try:
            self.current().update(preview_values=self.preview)
        except DatabaseError:
            # Keep the samples for the next attempt without interrupting ingestion.
            return
        self.preview_dirty = False

    def record(self, message):
        if not isinstance(message.get('values'), dict):
            self.report(gettext_noop('Запись пропущена. Ожидается объект values.'))
            return
        instance = self.current().filter(wanted=True).select_related('journal').first()
        if instance is None:
            self.stop_requested.set()
            return
        try:
            parsed = parse_record(self.active, message['values'])
            self.remember_values(message['values'])
            self.save_preview()
            store_record(instance, self.active, parsed)
        except ValueError as exc:
            self.report(str(exc))
        except ClickHouseError:
            self.report(gettext_noop('ClickHouse не принял запись. Проверьте подключение и схему журнала.'))
        else:
            self.report('')

    def exchange(self, process, messages, sent):
        deadline = time.monotonic() + START_TIMEOUT
        ready = False
        while not self.stop_requested.is_set():
            if sent.done():
                sent.result()
            if not ready and time.monotonic() >= deadline:
                raise ProtocolError(gettext_noop('Процесс не подтвердил готовность вовремя.'))
            try:
                line = messages.get(timeout=TICK)
            except queue.Empty:
                self.save_preview()
                if process.poll() is not None:
                    raise ProtocolError(f'Процесс завершился с кодом {process.returncode}.')
                continue
            if self.stop_requested.is_set():
                return
            if line is END:
                raise ProtocolError(f'Процесс завершил обмен. Код выхода: {process.poll()}.')
            message = parse_message(line)
            kind = message['type']
            if kind == 'error':
                fatal = message.get('fatal')
                text = message.get('message')
                if type(fatal) is not bool or not isinstance(text, str) or not isinstance(message.get('code'), str):
                    raise ProtocolError('Процесс отправил некорректное сообщение error.')
                text = text.encode('utf-8', 'replace').decode('utf-8')[:600] or gettext_noop('Ошибка интеграции.')
                if fatal:
                    raise ProtocolError(text)
                if ready:
                    self.report(text)
                    continue
            if not ready and kind == 'ready' and type(message.get('protocol')) is int and message['protocol'] == VERSION:
                ready = True
                self.current().filter(wanted=True).update(status=Status.RUNNING, diagnostic='')
            elif ready and kind == 'fields':
                self.announce(message)
            elif ready and kind == 'record':
                self.record(message)
            else:
                raise ProtocolError('Процесс нарушил порядок или формат сообщений протокола.')

    def run(self):
        failure = ''
        done = threading.Event()
        try:
            values = settings_values(self.package.settings, self.instance.settings)
            directory = state_directory() / str(self.instance.pk)
            directory.mkdir(mode=0o700, exist_ok=True)
            if not self.current().filter(wanted=True).update(status=Status.STARTING, diagnostic='',
                                                            field_scope=self.package.fingerprint,
                                                            discovered_fields=self.discovered,
                                                            confirmed_fields=sorted(self.confirmed),
                                                            preview_values=self.preview):
                return
            inherited = {
                'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL',
                'HOME', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH',
                'LOGNAME', 'USER', 'LNAME', 'USERNAME',
            }
            environment = {key: value for key, value in os.environ.items() if key.upper() in inherited}
            process = subprocess.Popen([str(self.package.entrypoint)],
                                       cwd=Path(settings.INTEGRATION_ROOT) / self.package.id,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=environment,
                                       start_new_session=os.name != 'nt')
            with process:
                messages = queue.Queue(maxsize=32)
                reader = threading.Thread(target=read_output, args=(process.stdout, messages, done), daemon=True)
                start = {'type': 'start', 'protocol': VERSION, 'instance_id': str(self.instance.pk),
                         'state_dir': str(directory), 'settings': values}
                sent = Future()
                stopping = threading.Event()
                sender = threading.Thread(target=write_commands, args=(process, start, sent, stopping), daemon=True)
                reader.start()
                sender.start()
                try:
                    self.exchange(process, messages, sent)
                finally:
                    try:
                        end_process(process, stopping)
                    finally:
                        done.set()
                        reader.join(timeout=1)
                        sender.join(timeout=1)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            failure = str(exc)[:600] or gettext_noop('Ошибка процесса интеграции.')
        except DatabaseError:
            failure = gettext_noop('Не удалось сохранить состояние интеграции.')
        finally:
            try:
                self.save_preview(force=True)
                if failure and not self.stop_requested.is_set():
                    self.current().filter(wanted=True).update(wanted=False, status=Status.ERROR, diagnostic=failure)
                self.current().filter(wanted=False, status=Status.STOPPING).update(status=Status.STOPPED)
            finally:
                connections.close_all()


def supervise(shutdown):
    directory = state_directory()
    heartbeat = directory / 'heartbeat'
    workers = {}
    with worker_lock(directory):
        try:
            while not shutdown.is_set():
                close_old_connections()
                try:
                    reconcile(workers)
                except DatabaseError:
                    shutdown.wait(TICK)
                    continue
                heartbeat.touch()
                shutdown.wait(TICK)
        finally:
            for worker in workers.values():
                worker.stop_requested.set()
            for worker in workers.values():
                worker.join()
            heartbeat.unlink(missing_ok=True)
            connections.close_all()


def reconcile(workers):
    packages = discover()
    wanted = {instance.pk: instance for instance in IntegrationInstance.objects.filter(wanted=True)}
    for pk, worker in list(workers.items()):
        if not worker.is_alive():
            del workers[pk]
            continue
        current = wanted.get(pk)
        package = packages.get(current.package_id) if current else None
        if (not package or package.error or package.fingerprint != worker.package.fingerprint
                or current.generation != worker.instance.generation):
            worker.stop_requested.set()

    IntegrationInstance.objects.filter(wanted=False, status=Status.STOPPING).exclude(pk__in=workers).update(
        status=Status.STOPPED)
    for pk, instance in wanted.items():
        package = packages.get(instance.package_id)
        if not package or package.error:
            IntegrationInstance.objects.filter(pk=pk, generation=instance.generation, wanted=True).update(
                wanted=False, status=Status.ERROR, diagnostic=gettext_noop('Пакет интеграции недоступен.'))
        elif pk not in workers:
            worker = InstanceWorker(instance, package)
            workers[pk] = worker
            worker.start()
