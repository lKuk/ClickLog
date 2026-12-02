import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from click_log_view import ch
from click_log_view.forms import default_initial
from click_log_view.models import NUMERIC_TYPES, FieldType
from click_log_view.schema import parse_value

from .catalog import finite_number


COMPATIBLE = {
    'string': NUMERIC_TYPES | {FieldType.STRING, FieldType.TEXT, FieldType.CHOICE, FieldType.EMAIL, FieldType.URL,
                               FieldType.UUID},
    'integer': {FieldType.INT},
    'number': {FieldType.FLOAT},
    'decimal': {FieldType.DECIMAL},
    'boolean': {FieldType.BOOL},
    'date': {FieldType.DATE},
    'datetime': {FieldType.DATETIME},
}
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\Z')
DATETIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}'
                      r'(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})\Z')
DECIMAL = re.compile(r'[+-]?[0-9]+(?:\.[0-9]+)?\Z')
TEXT_NUMBER = re.compile(r'([+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?)'
                         r'(?:\s*(?:[^\W\d_]+|%))?')
MISSING = object()


def compatible(source, destination):
    return destination.type in COMPATIBLE[source['type']]


def needs_value(field):
    return not field.default_value.strip() and (field.required or not field.nullable)


def source_value(spec, value):
    if value is None and spec['nullable']:
        return None
    kind = spec['type']
    if kind == 'boolean' and type(value) is bool:
        return value
    if kind == 'integer' and type(value) is int and -2**63 <= value < 2**63:
        return value
    if kind == 'number' and finite_number(value):
        return float(value)
    if isinstance(value, str):
        if kind == 'string':
            value.encode('utf-8')
            return value
        if kind == 'decimal' and DECIMAL.fullmatch(value):
            return Decimal(value)
        if kind == 'date' and DATE.fullmatch(value):
            return date.fromisoformat(value)
        if kind == 'datetime' and DATETIME.fullmatch(value):
            return datetime.fromisoformat(value.upper()).replace(microsecond=0)
    raise ValueError('Значение не соответствует объявленному типу.')


def journal_value(field, value):
    if value is MISSING:
        value = default_initial(field)
    if value is None:
        if field.nullable and not field.required:
            return None
        raise ValueError('Требуется значение.')
    if field.type in (FieldType.DATE, FieldType.DATETIME):
        return value
    if field.required and value == '':
        raise ValueError('Требуется значение.')
    if field.type == FieldType.CHOICE and value not in field.choice_list:
        raise ValueError('Значение отсутствует в списке вариантов.')
    if field.type == FieldType.EMAIL and not value:
        raise ValueError('Требуется адрес электронной почты.')
    if field.type == FieldType.URL and not value:
        raise ValueError('Требуется URL.')
    if field.type in NUMERIC_TYPES and isinstance(value, str):
        match = TEXT_NUMBER.fullmatch(value.strip())
        if match is None:
            raise ValueError('Требуется число с необязательной единицей измерения или знаком %.')
        value = match[1].replace(',', '.')
        if field.type == FieldType.INT:
            exact = Decimal(value)
            if not -2**63 <= exact < 2**63 or exact != exact.to_integral_value():
                raise ValueError('Требуется целое число в допустимом диапазоне.')
            return int(exact)
    parsed = parse_value(field.type, value, field.choice_list, strict=True)
    if field.type == FieldType.DECIMAL and (not parsed.is_finite() or abs(parsed) >= 10**16):
        raise ValueError('Денежное значение вне диапазона.')
    if field.type == FieldType.FLOAT and not finite_number(parsed):
        raise ValueError('Неконечное число.')
    if field.type == FieldType.INT and not -2**63 <= parsed < 2**63:
        raise ValueError('Целое значение вне диапазона.')
    return parsed


def parse_record(active, values):
    parsed = {}
    for key, value in values.items():
        if key not in active:
            raise ValueError('Получено необъявленное поле.')
        try:
            parsed[key] = source_value(active[key], value)
        except (ValueError, InvalidOperation):
            raise ValueError(f'Некорректное значение входного поля «{active[key]["label"]}».') from None
    return parsed


def store_record(instance, active, parsed):
    if instance.journal_id is None:
        return
    pending = instance.discovered_fields.keys() - set(instance.confirmed_fields) - active.keys()
    if pending.intersection(instance.mapping.values()):
        return

    fields = list(instance.journal.fields.all())
    if instance.mapping.keys() - {str(field.pk) for field in fields}:
        raise ValueError('Обновите сопоставление после изменения столбцов журнала.')
    row = []
    known = instance.discovered_fields | active
    for field in fields:
        key = instance.mapping.get(str(field.pk))
        if key and (key not in known or not compatible(known[key], field)):
            raise ValueError(f'Обновите сопоставление столбца «{field.label}».')
        try:
            row.append(journal_value(field, parsed.get(key, MISSING)))
        except (ValueError, InvalidOperation, OverflowError):
            raise ValueError(f'Некорректное или отсутствующее значение столбца «{field.label}».') from None
    ch.insert(instance.journal, [row + [f'integration:{instance.pk}']],
              [field.name for field in fields] + ['_created_by'])
