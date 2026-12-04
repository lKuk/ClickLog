import hashlib
import json
import math
import platform
import re
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils.translation import gettext


VERSION = 1
MAX_MESSAGE = 1024 * 1024
KEY = re.compile(r'[a-z][a-z0-9_]*\Z')
SETTING_TYPES = {'string': str, 'secret': str, 'integer': int, 'number': (int, float), 'boolean': bool}
FIELD_TYPES = {'string', 'integer', 'number', 'decimal', 'boolean', 'date', 'datetime'}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(gettext('Повторяющийся ключ JSON.'))
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(gettext('Неконечное число JSON.'))


def read_json(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=unique_keys, parse_constant=invalid_constant)


def finite_number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def valid_setting(item, value):
    kind = item['type']
    if kind == 'number':
        return finite_number(value)
    return type(value) is SETTING_TYPES[kind]


def descriptors(items, *, source_fields):
    if not isinstance(items, list):
        raise ValueError(gettext('Описания должны быть массивом.'))
    result = {}
    types = FIELD_TYPES if source_fields else SETTING_TYPES
    flag = 'nullable' if source_fields else 'required'
    keys = ('key', 'label', 'type', 'description', flag)
    if not source_fields:
        keys += ('default', 'choices', 'min', 'max')
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get('key'), str)
                or not KEY.fullmatch(item['key']) or item['key'] in result
                or not isinstance(item.get('label'), str) or not item['label']
                or not isinstance(item.get('description', ''), str)
                or not isinstance(item.get('type'), str) or item['type'] not in types
                or type(item.get(flag)) is not bool):
            raise ValueError(gettext('Некорректное описание поля или настройки.'))
        if not source_fields:
            validate_setting_descriptor(item)
        item['label'].encode('utf-8')
        item.get('description', '').encode('utf-8')
        result[item['key']] = {key: item[key] for key in keys if key in item}
    return result


def validate_setting_descriptor(item):
    if item['type'] == 'secret' and ('default' in item or 'choices' in item):
        raise ValueError(gettext('Секрет не может иметь значение по умолчанию или список вариантов.'))
    options = item.get('choices')
    if 'choices' in item and (not isinstance(options, list) or not options
                              or any(not valid_setting(item, value) for value in options)):
        raise ValueError(gettext('Некорректный список вариантов настройки.'))
    for bound in ('min', 'max'):
        if bound in item and (item['type'] not in ('integer', 'number') or not valid_setting(item, item[bound])):
            raise ValueError(gettext('Некорректная числовая граница настройки.'))
    if 'min' in item and 'max' in item and item['min'] > item['max']:
        raise ValueError(gettext('Минимум настройки превышает максимум.'))
    for value in options or ():
        validate_setting(item, value)
    if 'default' in item:
        validate_setting(item, item['default'])


def validate_setting(item, value):
    if (not valid_setting(item, value) or ('choices' in item and value not in item['choices'])
            or ('min' in item and value < item['min']) or ('max' in item and value > item['max'])):
        raise ValueError(gettext('Некорректное значение настройки «%(label)s».') % {'label': gettext(item['label'])})


def settings_values(spec, values):
    result = {}
    for key, item in spec.items():
        if key in values:
            result[key] = values[key]
        elif 'default' in item:
            result[key] = item['default']
        elif item['required']:
            raise ValueError(gettext('Заполните настройку «%(label)s».') % {'label': gettext(item['label'])})
        else:
            continue
        validate_setting(item, result[key])
    return result


def current_platform():
    machine = platform.machine().lower()
    arch = {'amd64': 'x86_64', 'aarch64': 'arm64'}.get(machine, machine)
    return f'{platform.system().lower()}-{arch}'


@dataclass(frozen=True)
class Package:
    id: str
    name: str
    description: str = ''
    version: str = ''
    mode: str = ''
    settings: dict | None = None
    fields: dict | None = None
    dynamic: bool = False
    entrypoint: Path | None = None
    fingerprint: str = ''
    error: str = ''


def load_package(file):
    directory = file.parent.resolve()
    if directory.parent != Path(settings.INTEGRATION_ROOT).resolve() or not file.resolve().is_relative_to(directory):
        raise ValueError(gettext('Манифест находится вне каталога интеграций.'))
    raw = file.read_bytes()
    data = read_json(raw)
    if not isinstance(data, dict) or data.get('id') != file.parent.name or not KEY.fullmatch(file.parent.name):
        raise ValueError(gettext('Идентификатор манифеста должен совпадать с именем каталога.'))
    if type(data.get('v')) is not int or data['v'] != VERSION:
        raise ValueError(gettext('Версия манифеста не поддерживается.'))
    if any(not isinstance(data.get(key), str) or not data[key] for key in ('name', 'description', 'version')):
        raise ValueError(gettext('Укажите название, описание и версию пакета.'))
    if data.get('mode') not in ('listen', 'poll') or type(data.get('dynamic')) is not bool:
        raise ValueError(gettext('Некорректный режим интеграции или значение dynamic.'))
    specs = descriptors(data.get('settings'), source_fields=False)
    fields = descriptors(data.get('fields'), source_fields=True)
    if data['mode'] == 'poll':
        interval = specs.get('interval_seconds', {})
        if interval.get('type') != 'integer' or not interval.get('required') or interval.get('min', 0) < 1:
            raise ValueError(gettext('Для опроса требуется обязательная настройка interval_seconds.'))
    entrypoints = data.get('entrypoints')
    if not isinstance(entrypoints, dict):
        raise ValueError(gettext('Некорректный список точек входа.'))
    target = entrypoints.get(current_platform())
    if not isinstance(target, str) or not target or Path(target).is_absolute():
        raise ValueError(gettext('Для этой платформы отсутствует точка входа пакета.'))
    executable = (directory / target).resolve()
    if not executable.is_relative_to(directory) or not executable.is_file():
        raise ValueError(gettext('Исполняемый файл пакета не найден.'))
    binary = executable.stat()
    fingerprint = hashlib.sha256(raw + f'{binary.st_mtime_ns}:{binary.st_size}'.encode()).hexdigest()
    return Package(data['id'], data['name'], data['description'], data['version'], data['mode'], specs, fields,
                   data['dynamic'], executable, fingerprint)


def discover():
    packages = {}
    for path in sorted(Path(settings.INTEGRATION_ROOT).glob('*/manifest.json')):
        try:
            package = load_package(path)
        except (OSError, ValueError, RecursionError, RuntimeError) as exc:
            package = Package(path.parent.name, path.parent.name, error=str(exc)[:600])
        packages[package.id] = package
    return packages
