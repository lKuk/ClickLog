"""Описание столбцов журнала и преобразование значений."""
import re
import uuid
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime
from zoneinfo import ZoneInfo
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings
from django.utils.translation import gettext, gettext_lazy
from django.core.exceptions import ValidationError
from django.core.validators import EmailValidator, URLValidator

from .models import FieldType, STRING_TYPES, NUMERIC_TYPES, TEMPORAL_TYPES, CH_TYPES


@dataclass
class Column:
    name: str
    label: str
    type: str
    nullable: bool = True
    choices: list = dc_field(default_factory=list)
    system: bool = False
    searchable: bool = True
    show_in_list: bool = True

    @property
    def param_type(self):
        """Тип параметра ClickHouse для сравнения со значением столбца."""
        return CH_TYPES[self.type]

    @property
    def is_string(self):
        return self.type in STRING_TYPES

    @property
    def is_numeric(self):
        return self.type in NUMERIC_TYPES

    @property
    def is_temporal(self):
        return self.type in TEMPORAL_TYPES

    def as_dict(self):
        return {'name': self.name, 'label': self.label, 'type': self.type, 'nullable': self.nullable,
                'choices': self.choices, 'system': self.system}


SYSTEM_COLUMNS = [
    Column('_created_at', gettext_lazy('Создано'), FieldType.DATETIME, nullable=False, system=True, searchable=False,
           show_in_list=False),
    Column('_created_by', gettext_lazy('Автор'), FieldType.STRING, nullable=False, system=True, searchable=False,
           show_in_list=False),
    Column('_updated_at', gettext_lazy('Изменено'), FieldType.DATETIME, nullable=True, system=True, searchable=False,
           show_in_list=False),
    Column('_id', gettext_lazy('ID записи'), FieldType.UUID, nullable=False, system=True, searchable=False, show_in_list=False),
]


def journal_columns(journal, fields=None):
    if fields is None:
        fields = list(journal.fields.all())
    cols = [Column(f.name, f.label, f.type, f.nullable, f.choice_list, False, f.searchable, f.show_in_list)
            for f in fields]
    return cols + SYSTEM_COLUMNS


# ---------------------------------------------------------------- парсинг значений

DATE_FORMATS = ['%Y-%m-%d', '%d.%m.%Y', '%d/%m/%Y', '%d.%m.%y']
DATETIME_FORMATS = ['%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M',
                    '%d.%m.%Y %H:%M:%S', '%d.%m.%Y %H:%M', '%d.%m.%Y', '%Y-%m-%d']
TRUE_VALUES = {'1', 'true', 'да', 'yes', 'y', 'д', 'истина', '+', 'on'}
FALSE_VALUES = {'0', 'false', 'нет', 'no', 'n', 'н', 'ложь', '-', 'off'}

_TWO_PLACES = Decimal('0.01')


def _num(s):
    return s.replace(' ', '').replace(' ', '').replace(',', '.')


def parse_value(ftype, raw, choices=None, strict=False):
    """Строка -> значение Python для данного типа. Бросает ValueError с понятным сообщением.

    strict=True дополнительно проверяет e-mail, URL и варианты выбора (для ввода данных).
    """
    if isinstance(raw, (int, float, Decimal, date, datetime, bool, uuid.UUID)) and not isinstance(raw, str):
        s = str(raw)
    else:
        s = '' if raw is None else str(raw).strip()

    if ftype == FieldType.INT:
        try:
            return int(_num(s))
        except ValueError:
            raise ValueError(gettext('«%(s)s» — не целое число') % {'s': s})
    if ftype == FieldType.FLOAT:
        try:
            return float(_num(s))
        except ValueError:
            raise ValueError(gettext('«%(s)s» — не число') % {'s': s})
    if ftype == FieldType.DECIMAL:
        try:
            return Decimal(_num(s)).quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            raise ValueError(gettext('«%(s)s» — не число') % {'s': s})
    if ftype == FieldType.BOOL:
        low = s.lower()
        if low in TRUE_VALUES:
            return True
        if low in FALSE_VALUES:
            return False
        raise ValueError(gettext('«%(s)s» — ожидается Да/Нет') % {'s': s})
    if ftype == FieldType.DATE:
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(s, fmt).date()
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(s).date()
        except ValueError:
            raise ValueError(gettext('«%(s)s» — не дата (ожидается ДД.ММ.ГГГГ или ГГГГ-ММ-ДД)') % {'s': s})
    if ftype == FieldType.DATETIME:
        for fmt in DATETIME_FORMATS:
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(s).replace(tzinfo=None, microsecond=0)
        except ValueError:
            raise ValueError(gettext('«%(s)s» — не дата и время (ожидается ДД.ММ.ГГГГ ЧЧ:ММ)') % {'s': s})
    if ftype == FieldType.UUID:
        try:
            return uuid.UUID(s)
        except ValueError:
            raise ValueError(gettext('«%(s)s» — не UUID') % {'s': s})
    if strict:
        try:
            if ftype == FieldType.EMAIL and s:
                EmailValidator()(s)
            if ftype == FieldType.URL and s:
                URLValidator()(s)
        except ValidationError as e:
            raise ValueError(f'«{s}» — {e.messages[0].rstrip(".").lower()}')
        if ftype == FieldType.CHOICE and choices and s and s not in choices:
            raise ValueError(gettext('«%(s)s» — нет в списке вариантов') % {'s': s})
    return str(raw if raw is not None else '')


def empty_value(ftype, nullable):
    """Значение для пустого ввода."""
    if nullable:
        return None
    return {
        FieldType.INT: 0, FieldType.FLOAT: 0.0, FieldType.DECIMAL: Decimal('0.00'), FieldType.BOOL: False,
        FieldType.DATE: date(1970, 1, 1), FieldType.DATETIME: datetime(1970, 1, 1),
        FieldType.UUID: uuid.UUID(int=0),
    }.get(ftype, '')


def normalize_ch_value(v):
    """ClickHouse отдаёт DateTime с таймзоной — приводим к поясу приложения и убираем её (USE_TZ=False)."""
    if isinstance(v, datetime) and v.tzinfo is not None:
        return v.astimezone(ZoneInfo(settings.TIME_ZONE)).replace(tzinfo=None)
    return v


# ---------------------------------------------------------------- транслитерация имён

_TRANSLIT = dict(zip(
    'абвгдеёжзийклмнопрстуфхцчшщъыьэюя',
    ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's', 't', 'u',
     'f', 'h', 'ts', 'ch', 'sh', 'sch', '', 'y', '', 'e', 'yu', 'ya'],
))


def make_identifier(text, prefix='f'):
    s = ''.join(_TRANSLIT.get(ch, ch) for ch in text.lower())
    s = re.sub(r'[^a-z0-9]+', '_', s).strip('_')
    if not s or not s[0].isalpha():
        s = f'{prefix}_{s}' if s else prefix
    return s[:63]
