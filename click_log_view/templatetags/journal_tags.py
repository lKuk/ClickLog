from datetime import date, datetime
from decimal import Decimal

from django import template
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.translation import get_language, gettext

from ..models import FieldType
from ..notifications import active_notifications

register = template.Library()

NBSP = ' '


register.simple_tag(active_notifications)


def _group(s):
    return s if get_language() == 'en' else s.replace(',', NBSP)


def _decimal(s):
    return s if get_language() == 'en' else s.replace('.', ',')


def format_number(v, ftype):
    if ftype == FieldType.INT:
        return _group(f'{v:,}')
    if ftype == FieldType.DECIMAL:
        return _decimal(_group(f'{v:,.2f}'))
    if isinstance(v, float):
        if v != 0 and (abs(v) >= 1e15 or abs(v) < 1e-4):
            return _decimal(f'{v:g}')
        s = f'{v:,.6f}'.rstrip('0').rstrip('.')
        return _decimal(_group(s))
    return str(v)


@register.filter
def cell(value, col):
    """Значение ячейки таблицы в зависимости от типа столбца."""
    if value is None or value == '':
        return format_html('<span class="null">—</span>')
    t = col.type
    if t == FieldType.BOOL:
        return format_html('<span class="badge {}">{}</span>', 'yes' if value else 'no', gettext('Да') if value else gettext('Нет'))
    if t == FieldType.DATETIME and isinstance(value, datetime):
        return format_html('<span class="nowrap">{}</span>', value.strftime('%d.%m.%Y %H:%M:%S'))
    if t == FieldType.DATE and isinstance(value, date):
        return value.strftime('%d.%m.%Y')
    if t in (FieldType.INT, FieldType.FLOAT, FieldType.DECIMAL) and isinstance(value, (int, float, Decimal)):
        return format_number(value, t)
    if t == FieldType.URL:
        return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>', value, value)
    if t == FieldType.EMAIL:
        return format_html('<a href="mailto:{}">{}</a>', value, value)
    if t == FieldType.CHOICE:
        return format_html('<span class="chip">{}</span>', value)
    if t == FieldType.UUID:
        return format_html('<code>{}</code>', value)
    if t == FieldType.TEXT:
        text = str(value)
        return format_html('<span class="clip" title="{}">{}</span>', text[:2000], text[:300])
    return str(value)


@register.filter
def raw_value(value):
    """Значение для фильтра «по этому значению» (атрибут data-v)."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:1000]


@register.filter
def type_label(ftype):
    try:
        return FieldType(ftype).label
    except ValueError:
        return ftype


@register.filter
def is_numeric_col(col):
    return col.type in (FieldType.INT, FieldType.FLOAT, FieldType.DECIMAL)


@register.filter
def filesize(n):
    if n is None:
        return '—'
    units = (gettext('Б'), gettext('КБ'), gettext('МБ'), gettext('ГБ'), gettext('ТБ'))
    for index, unit in enumerate(units):
        if n < 1024 or index == len(units) - 1:
            return f'{n:.0f} {unit}' if index == 0 else f'{_decimal(f"{n:.1f}")} {unit}'
        n /= 1024


@register.filter
def thousands(n):
    if n is None:
        return '—'
    return _group(f'{n:,}')


@register.simple_tag(takes_context=True)
def qs(context, **kwargs):
    """Текущая строка запроса с заменой параметров: {% qs page=2 %}."""
    params = context['request'].GET.copy()
    for k, v in kwargs.items():
        if v in (None, ''):
            params.pop(k, None)
        else:
            params[k] = v
    return '?' + urlencode(params, doseq=True) if params else '?'


@register.simple_tag
def page_qs(base_query, page):
    return '?' + base_query + (f'&page={page}' if base_query else f'page={page}')
