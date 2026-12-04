"""Настройки виджетов и агрегаты доски журнала."""
import re
from decimal import Decimal
from math import isfinite

from django import forms
from django.utils.translation import gettext, gettext_lazy, gettext_noop
from django.conf import settings
from django.utils.formats import date_format

from . import ch
from .models import FieldType
from .pivot import AGGREGATES, aggregate_sql, dimension_sql
from .query import LIST_OPS, MAX_CONDITIONS, MAX_DEPTH, NO_VALUE_OPS, OPERATORS, QueryBuilder
from .schema import parse_value
from .templatetags.journal_tags import format_number

MAX_WIDGETS = 12
GROUP_LIMITS = (5, 10, 20, 30)
SCALAR_WIDGETS = ('metric', 'gauge')
GAUGE_FIELDS = ('gauge_min', 'gauge_max')
COLOR_FIELDS = ('color_mode', 'color_start', 'color_end')
WIDGET_PALETTES = {
    '': (gettext_lazy('Автоматическая'), tuple(
        f'hsl({(158 + i * 137.508) % 360:.1f} 58% {66 if i % 2 == 0 else 61}%)'
        for i in range(max(GROUP_LIMITS))
    )),
    'contrast': (gettext_lazy('Контрастная'), (
        '#4378cf', '#dc8544', '#4a9e80', '#b66cab', '#d2ab37', '#d26a7d', '#5aabc0', '#8e81ce',
    )),
    'cool': (gettext_lazy('Холодная'), (
        '#2c68b6', '#53b5a8', '#7770bd', '#48a4d0', '#496a91', '#86be83', '#aa87c7', '#67bfd7',
    )),
    'warm': (gettext_lazy('Тёплая'), (
        '#bf5958', '#e6a33a', '#975f93', '#df7950', '#a97d46', '#ed998d', '#bc694c', '#d7b85b',
    )),
    'vivid': (gettext_lazy('Яркая'), (
        '#3366dd', '#f08223', '#23a56b', '#a347ca', '#e74663', '#13a6bb', '#e1b624', '#7264e8',
    )),
    'pastel': (gettext_lazy('Пастельная'), (
        '#9db9ee', '#ffc49e', '#a8d7bb', '#ceb1e7', '#efaabb', '#9edadd', '#f1da86', '#b9b0ee',
    )),
    'earth': (gettext_lazy('Земляные тона'), (
        '#567450', '#bb6b49', '#bc9a52', '#7b5750', '#829984', '#c5947d', '#8d8349', '#a6726d',
    )),
    'ocean': (gettext_lazy('Океан'), (
        '#234b83', '#255eaa', '#2475bf', '#1d8cc4', '#16a1bf', '#32b5bc', '#67c8c3', '#a0dcd2',
    )),
    'forest': (gettext_lazy('Лес'), (
        '#215447', '#2c6951', '#397e51', '#4b934f', '#65a34e', '#84b24f', '#a4bf5d', '#c6cc77',
    )),
    'sunset': (gettext_lazy('Закат'), (
        '#5a3b87', '#814392', '#ac4a8f', '#cd5780', '#e46a6a', '#f08355', '#f6a449', '#f7c867',
    )),
    'lavender': (gettext_lazy('Лаванда'), (
        '#493578', '#60458f', '#7556a5', '#8969b8', '#9d7dc9', '#b090d7', '#c1a6e3', '#d4bef0',
    )),
    'coral': (gettext_lazy('Коралловая'), (
        '#9c3d56', '#b34a5c', '#ca5764', '#dc686d', '#e97c7b', '#f1918a', '#f7a799', '#fcc0ac',
    )),
    'slate': (gettext_lazy('Графитовая'), (
        '#323e4c', '#42505e', '#536170', '#657280', '#778492', '#8996a3', '#9eabb7', '#b7c2ce',
    )),
    'blue_orange': (gettext_lazy('Сине-оранжевая'), (
        '#21588c', '#2c72a4', '#438dbb', '#63add0', '#edbd78', '#e49b4f', '#ce7737', '#ad5429',
    )),
}
WIDGET_TYPES = (
    ('metric', gettext_lazy('Показатель')),
    ('gauge', gettext_lazy('Спидометр')),
    ('bars', gettext_lazy('Горизонтальная столбчатая диаграмма')),
    ('columns', gettext_lazy('Вертикальная столбчатая диаграмма')),
    ('line', gettext_lazy('Линейный график')),
    ('pie', gettext_lazy('Круговая диаграмма')),
    ('table', gettext_lazy('Таблица')),
)
PERIODS = {
    'all': gettext_lazy('За всё время'),
    '10s': gettext_lazy('Последние 10 секунд'),
    '30s': gettext_lazy('Последние 30 секунд'),
    '1m': gettext_lazy('Последнюю минуту'),
    '5m': gettext_lazy('Последние 5 минут'),
    '10m': gettext_lazy('Последние 10 минут'),
    '15m': gettext_lazy('Последние 15 минут'),
    '30m': gettext_lazy('Последние 30 минут'),
    '1h': gettext_lazy('Последний час'),
    '3h': gettext_lazy('Последние 3 часа'),
    '6h': gettext_lazy('Последние 6 часов'),
    '12h': gettext_lazy('Последние 12 часов'),
    '24h': gettext_lazy('Последние 24 часа'),
    '2d': gettext_lazy('Последние 2 дня'),
    '3d': gettext_lazy('Последние 3 дня'),
    '5d': gettext_lazy('Последние 5 дней'),
    '7d': gettext_lazy('Последние 7 дней'),
    '30d': gettext_lazy('Последние 30 дней'),
    '90d': gettext_lazy('Последние 90 дней'),
}
TIME_GROUPINGS = {
    'week': (gettext_lazy('По неделям'), '1 WEEK', 'd.m.Y'),
    '': (gettext_lazy('По дням'), None, 'd.m.Y'),
    'hour': (gettext_lazy('По часам'), '1 HOUR', 'd.m.Y H:i'),
    'half_hour': (gettext_lazy('По полчаса'), '30 MINUTE', 'd.m.Y H:i'),
    'minute': (gettext_lazy('По минутам'), '1 MINUTE', 'd.m.Y H:i'),
    'half_minute': (gettext_lazy('По 30 секунд'), '30 SECOND', 'd.m.Y H:i:s'),
    'second': (gettext_lazy('По секундам'), '1 SECOND', 'd.m.Y H:i:s'),
}
REFRESH_INTERVALS = (
    (0, gettext_lazy('Выключено')),
    (1, gettext_lazy('1 секунда')),
    (3, gettext_lazy('3 секунды')),
    (5, gettext_lazy('5 секунд')),
    (10, gettext_lazy('10 секунд')),
    (15, gettext_lazy('15 секунд')),
    (30, gettext_lazy('30 секунд')),
    (60, gettext_lazy('1 минута')),
    (180, gettext_lazy('3 минуты')),
    (300, gettext_lazy('5 минут')),
    (600, gettext_lazy('10 минут')),
    (1800, gettext_lazy('30 минут')),
    (3600, gettext_lazy('1 час')),
    (10800, gettext_lazy('3 часа')),
    (21600, gettext_lazy('6 часов')),
    (43200, gettext_lazy('12 часов')),
    (86400, gettext_lazy('Раз в сутки')),
)

DEFAULT_WIDGETS = [
    {'id': 'total', 'title': gettext_noop('Всего записей'), 'kind': 'metric', 'aggregate': 'count',
     'measure': '', 'dimension': '', 'period': 'all', 'limit': 10, 'size': 'normal'},
    {'id': 'activity', 'title': gettext_noop('Записи по дням'), 'kind': 'bars', 'aggregate': 'count',
     'measure': '', 'dimension': '_created_at', 'period': '7d', 'limit': 10, 'size': 'normal'},
]


def _normalize_widget_config(config, columns):
    if config and 'period' not in config and 'days' in config:
        config = config.copy()
        days = str(config['days'])
        config['period'] = 'all' if days == '0' else f'{days}d'

    if not config or 'widget_filter' in config or not config.get('filter_column'):
        return config
    name = config['filter_column']
    value = config.get('filter_value', '')
    column = next((column for column in columns if column.name == name), None)
    op = 'eq'
    if column:
        try:
            if column.type == FieldType.BOOL:
                op = 'true' if parse_value(FieldType.BOOL, value) else 'false'
            elif column.is_temporal:
                if column.type == FieldType.DATETIME and re.search(r'\d:\d', value):
                    value = parse_value(FieldType.DATETIME, value).isoformat()
                else:
                    value = parse_value(FieldType.DATE, value.split('T')[0].split(' ')[0]).isoformat()
        except ValueError:
            pass
    result = config.copy()
    result['widget_filter'] = {'logic': 'and', 'items': [{'col': name, 'op': op, 'value': value}]}
    return result


def _filter_leaves(node, depth=0):
    if not isinstance(node, dict) or depth > MAX_DEPTH:
        raise forms.ValidationError(gettext('Некорректная структура фильтра.'))
    if 'items' in node:
        items = node['items']
        if (not isinstance(items, list) or len(items) > MAX_CONDITIONS
                or node.get('logic') not in ('and', 'or') or not isinstance(node.get('not', False), bool)):
            raise forms.ValidationError(gettext('Некорректная группа условий.'))
        for item in items:
            yield from _filter_leaves(item, depth + 1)
    else:
        yield node


def describe_widget_filter(node, columns):
    if 'items' in node:
        parts = [describe_widget_filter(item, columns) for item in node['items'] if item.get('items') != []]
        logic = gettext(' ИЛИ ') if node['logic'] == 'or' else gettext(' И ')
        text = logic.join(parts)
        if node.get('not'):
            return gettext('НЕ (%(text)s)') % {'text': text}
        return f'({text})' if len(parts) > 1 else text
    label = columns[node['col']].label
    op = node['op']
    if op in NO_VALUE_OPS:
        return f'{label} {OPERATORS[op]}'
    value = node.get('value') or ''
    if isinstance(value, list):
        value = ', '.join(value)
    if op == 'between':
        return gettext('%(label)s от %(lower)s до %(upper)s') % {
            'label': label, 'lower': value or '—', 'upper': node.get('value2') or '—',
        }
    return f'{label} {OPERATORS[op]} «{value}»'


class WidgetForm(forms.Form):
    palettes = WIDGET_PALETTES

    title = forms.CharField(label=gettext_lazy('Название'), max_length=100)
    kind = forms.ChoiceField(label=gettext_lazy('Тип виджета'), choices=WIDGET_TYPES, initial='metric')
    aggregate = forms.ChoiceField(label=gettext_lazy('Расчёт'), choices=[(k, v[0]) for k, v in AGGREGATES.items()],
                                  initial='count')
    measure = forms.ChoiceField(label=gettext_lazy('Поле для расчёта'), initial='_id', required=False)
    dimension = forms.ChoiceField(label=gettext_lazy('Группировка по полю'), required=False)
    period = forms.ChoiceField(label=gettext_lazy('Период создания записей'), choices=PERIODS.items(), initial='all')
    limit = forms.TypedChoiceField(label=gettext_lazy('Максимум групп'), choices=[(n, n) for n in GROUP_LIMITS],
                                   coerce=int, initial=10, required=False, empty_value=10)
    gauge_min = forms.FloatField(label=gettext_lazy('Минимум шкалы'), initial=0, required=False)
    gauge_max = forms.FloatField(label=gettext_lazy('Максимум шкалы'), initial=100, required=False)
    color_mode = forms.ChoiceField(
        label=gettext_lazy('Цвет виджета'), required=False,
        choices=[('', gettext_lazy('По умолчанию')), ('solid', gettext_lazy('Сплошной цвет')), ('gradient', gettext_lazy('Градиент')),
                 ('palette', gettext_lazy('Палитра'))],
    )
    color_start = forms.RegexField(
        label=gettext_lazy('Основной цвет'), regex=r'\A#[0-9a-fA-F]{6}\Z', required=False,
        initial='#167556', widget=forms.TextInput(attrs={'type': 'color'}),
        error_messages={'invalid': gettext_lazy('Укажите цвет в формате #RRGGBB.')},
    )
    color_end = forms.RegexField(
        label=gettext_lazy('Конечный цвет градиента'), regex=r'\A#[0-9a-fA-F]{6}\Z', required=False,
        initial='#78ddbe', widget=forms.TextInput(attrs={'type': 'color'}),
        error_messages={'invalid': gettext_lazy('Укажите цвет в формате #RRGGBB.')},
    )
    palette = forms.ChoiceField(
        label=gettext_lazy('Палитра'), initial='', required=False, choices=[(key, name) for key, (name, _) in WIDGET_PALETTES.items()],
    )
    size = forms.ChoiceField(
        label=gettext_lazy('Ширина'), initial='normal',
        choices=[('normal', gettext_lazy('Обычная')), ('third', gettext_lazy('⅓ доски')), ('half', gettext_lazy('½ доски')),
                 ('two-thirds', gettext_lazy('⅔ доски')), ('three-quarters', gettext_lazy('¾ доски')), ('wide', gettext_lazy('На всю доску'))],
    )
    refresh_interval = forms.TypedChoiceField(
        label=gettext_lazy('Частота обновления данных'), choices=REFRESH_INTERVALS, coerce=int,
        initial=0, required=False, empty_value=0,
        help_text=gettext_lazy('Данные обновляются автоматически, пока открыта доска.'),
    )
    widget_filter = forms.JSONField(label=gettext_lazy('Фильтр виджета'), widget=forms.HiddenInput, required=False)

    def __init__(self, columns, data=None, *, initial=None, allow_legacy_grouping=False):
        super().__init__(
            data=_normalize_widget_config(data, columns),
            initial=_normalize_widget_config(initial, columns),
        )
        self.columns = columns
        if self.is_bound:
            kind = self.data.get('kind')
            if kind != 'gauge':
                for name in GAUGE_FIELDS:
                    self.fields[name].disabled = True
            if kind in ('pie', 'table'):
                for name in COLOR_FIELDS:
                    self.fields[name].disabled = True
            self.fields['palette'].disabled = kind == 'table' or (
                kind != 'pie' and self.data.get('color_mode') != 'palette'
            )
        self.numeric_fields = {c.name for c in columns if c.is_numeric}
        self.fields['measure'].choices = [
            ('', gettext('Выберите поле')),
            *((c.name, c.label) for c in columns if c.is_numeric),
            (gettext('Другие поля'), [(c.name, c.label) for c in columns if not c.is_numeric]),
        ]
        if self.initial.get('aggregate') == 'count' and not self.initial.get('measure'):
            self.initial = {**self.initial, 'measure': '_id'}
        dimensions = [('', gettext('Выберите поле'))]
        for column in columns:
            if column.name == '_updated_at' and not allow_legacy_grouping:
                continue
            if column.type == FieldType.DATETIME:
                buckets = TIME_GROUPINGS if column.name == '_created_at' else ('', 'minute')
                for bucket in buckets:
                    value = f'{column.name}:{bucket}' if bucket else column.name
                    label = TIME_GROUPINGS[bucket][0]
                    if column.name != '_created_at':
                        label = f'{column.label} ({label.lower()})'
                    dimensions.append((value, label))
            elif column.type not in (FieldType.TEXT, FieldType.UUID):
                dimensions.append((column.name, column.label))
        self.fields['dimension'].choices = dimensions

    def clean_widget_filter(self):
        tree = self.cleaned_data['widget_filter']
        if tree is None:
            return None
        builder = QueryBuilder(self.columns)
        for index, condition in enumerate(_filter_leaves(tree), start=1):
            if index > MAX_CONDITIONS:
                raise forms.ValidationError(
                    gettext('В фильтре может быть до %(MAX_CONDITIONS)s условий.')
                    % {'MAX_CONDITIONS': MAX_CONDITIONS}
                )
            column, op = condition.get('col'), condition.get('op')
            if not isinstance(column, str) or column not in builder.colmap:
                raise forms.ValidationError(gettext('Выберите существующее поле для каждого условия.'))
            if not isinstance(op, str) or op not in OPERATORS:
                raise forms.ValidationError(gettext('Выберите оператор для каждого условия.'))
            value, end = condition.get('value'), condition.get('value2')
            if op in LIST_OPS and isinstance(value, list):
                valid_value = all(isinstance(item, str) for item in value)
            else:
                valid_value = value is None or isinstance(value, str)
            if not valid_value or (end is not None and not isinstance(end, str)):
                raise forms.ValidationError(gettext('Некорректное значение в условии фильтра.'))
        sql = builder.tree(tree)
        if builder.errors:
            raise forms.ValidationError(builder.errors)
        return tree if sql else None

    def clean(self):
        data = super().clean()
        if 'aggregate' in data and 'measure' in data:
            if data['aggregate'] == 'count':
                data['measure'] = data['measure'] or '_id'
            elif data['measure'] not in self.numeric_fields:
                self.add_error('measure', gettext('Выберите числовое поле.'))
        if data.get('kind') in SCALAR_WIDGETS:
            data['dimension'] = ''
        elif 'dimension' in data and not data['dimension']:
            self.add_error('dimension', gettext('Выберите поле для группировки.'))
        if data.get('kind') != 'gauge':
            for name in GAUGE_FIELDS:
                data.pop(name, None)
        elif all(name in data for name in GAUGE_FIELDS):
            for name in GAUGE_FIELDS:
                if data[name] is None:
                    data[name] = self.fields[name].initial
            if data['gauge_min'] >= data['gauge_max']:
                self.add_error('gauge_max', gettext('Максимум шкалы должен быть больше минимума.'))
        mode = data.get('color_mode')
        if not mode:
            data.pop('color_mode', None)
        colors = {'solid': ('color_start',), 'gradient': ('color_start', 'color_end')}.get(mode, ())
        if not data.get('palette'):
            data.pop('palette', None)
        for name in ('color_start', 'color_end'):
            if name not in colors:
                data.pop(name, None)
            elif name in data and not data[name]:
                self.add_error(name, gettext('Выберите цвет.'))
        return data


def _group_label(value, column, temporal_format):
    if value is None:
        return gettext('Нет значения')
    if value == '':
        return gettext('Пустая строка')
    if column.is_temporal:
        return date_format(value, temporal_format)
    if column.type == FieldType.BOOL:
        return gettext('Да') if value else gettext('Нет')
    if column.is_numeric:
        return format_number(value, column.type)
    return str(value)


def fetch_widget(journal, columns, state, config, palette=()):
    builder = QueryBuilder(columns)
    where = builder.where(state)
    conditions = []
    period = config['period']
    if period != 'all':
        amount = int(period[:-1])
        unit = period[-1]
        if unit == 'd':
            start = f'toStartOfDay(now({ch.qs(settings.TIME_ZONE)})) - INTERVAL {amount - 1} DAY'
        else:
            interval_unit = {'s': 'SECOND', 'm': 'MINUTE', 'h': 'HOUR'}[unit]
            start = f'now() - INTERVAL {amount} {interval_unit}'
        conditions.append(f'`_created_at` >= {start}')
    if widget_filter := builder.tree(config.get('widget_filter')):
        conditions.append(widget_filter)
    if conditions:
        where += (' AND ' if where else 'WHERE ') + ' AND '.join(conditions)
    aggregate = config['aggregate']
    expr = aggregate_sql(aggregate, config['measure'])
    source = f'FROM {ch.table(journal)} {where}'
    colmap = builder.colmap
    measure = colmap.get(config['measure'])
    number_type = measure.type if measure and aggregate != 'count' else FieldType.INT
    if aggregate == 'avg' and number_type == FieldType.INT:
        number_type = FieldType.FLOAT

    if config['kind'] in SCALAR_WIDGETS:
        value = ch.query(f'SELECT {expr} {source}', builder.params).result_rows[0][0]
        if config['kind'] == 'gauge':
            gauge = _gauge_layout(value, config['gauge_min'], config['gauge_max'])
            display = format_number(Decimal(str(value)), FieldType.DECIMAL) if gauge.get('has_value') else '—'
            return {'value': display, 'gauge': gauge, 'warnings': builder.errors}
        return {'value': _number(value, number_type), 'warnings': builder.errors}

    dimension_name, _, bucket = config['dimension'].partition(':')
    dimension = colmap[dimension_name]
    grouping_label, interval, temporal_format = TIME_GROUPINGS[bucket]
    if interval:
        group = f'toStartOfInterval({ch.qi(dimension.name)}, INTERVAL {interval}, {ch.qs(settings.TIME_ZONE)})'
    else:
        group = dimension_sql(dimension)
    order = '_board_group DESC NULLS LAST' if dimension.is_temporal else (
        '_board_group ASC NULLS LAST' if config['kind'] == 'line'
        else '_board_value DESC NULLS LAST, _board_group ASC NULLS LAST'
    )
    limit = config['limit']
    rows = ch.query(
        f'SELECT {group} AS _board_group, {expr} AS _board_value {source} '
        f'GROUP BY _board_group ORDER BY {order} LIMIT {limit + 1}', builder.params,
    ).result_rows
    visible = rows[:limit]
    if dimension.is_temporal:
        visible = sorted(visible, key=lambda row: (row[0] is None, row[0]))
    points = [
        {'label': _group_label(group_value, dimension, temporal_format), 'value': _number(value, number_type)}
        for group_value, value in visible
    ]
    dimension_label = dimension.label
    if dimension_name == '_created_at':
        dimension_label = grouping_label
    elif bucket:
        dimension_label = f'{dimension.label} ({grouping_label.lower()})'
    result = {
        'points': points,
        'dimension': dimension_label,
        'dated': dimension.is_temporal,
        'truncated': len(rows) > limit, 'warnings': builder.errors,
    }
    if not points or config['kind'] == 'table':
        return result

    values = [float(value) if value is not None and isfinite(value) else None for _, value in visible]
    finite = [value for value in values if value is not None]
    scale = max(map(abs, finite), default=0) or 1
    fractions = [value / scale if value is not None else None for value in values]
    if config['kind'] == 'line':
        result.update(_line_layout(points, fractions, scale))
    elif config['kind'] == 'pie':
        result.update(_pie_layout(points, fractions, finite, palette))
    elif config['kind'] == 'columns' and not finite:
        result['chart_notice'] = gettext('Нет числовых значений для построения диаграммы.')
    else:
        result.update(_bar_layout(points, fractions, scale))
        if palette:
            for index, point in enumerate(points):
                point['color'] = palette[index % len(palette)]
    return result


def _gauge_layout(value, low, high):
    gauge = {'minimum': format_number(float(low), FieldType.FLOAT),
             'maximum': format_number(float(high), FieldType.FLOAT)}
    if value is None or not isfinite(value):
        return gauge

    reading = float(value)
    bounded = max(low, min(high, reading))
    span = high - low
    if isfinite(span):
        fraction = (bounded - low) / span
    else:
        fraction = (bounded / 2 - low / 2) / (high / 2 - low / 2)
    gauge.update(
        has_value=True,
        outside=reading < low or reading > high,
        progress=round(100 * fraction, 2),
        angle=round(180 * fraction - 90, 2),
    )
    return gauge


def _bar_layout(points, fractions, scale):
    fractions = [value or 0 for value in fractions]
    high = max([0, *fractions])
    low = min([0, *fractions])
    span = high - low
    for point, numeric in zip(points, fractions):
        bound = low if numeric < 0 else high
        point.update({
            'bar_size': round(100 * abs(numeric / span), 2) if span else 0,
            'bar_start': round(100 * ((min(numeric, 0) - low) / span), 2) if span else 0,
            'gradient_progress': round(100 * (numeric / bound), 4) if bound else 0,
            'negative': numeric < 0,
            'zero': numeric == 0,
        })
    axis = round(-100 * (low / span), 2) if span else 0
    positions = (0, 0.25, 0.5, 0.75, 1) if span else (0,)
    ticks = []
    for position in positions:
        value = (low * (1 - position) + high * position) * scale
        ticks.append({'position': 100 * position, 'label': f'{value:.3g}'.replace('.', ',')})
    return {'axis': axis, 'bar_ticks': ticks}


def _line_layout(points, fractions, scale):
    finite = [value for value in fractions if value is not None]
    if not finite:
        return {'chart_notice': gettext('Нет числовых значений для построения графика.')}
    low, high = min(0, *finite), max(0, *finite)
    span = high - low
    left, right, top, bottom = 82, 582, 16, 184

    def y(value):
        return round(bottom - (bottom - top) * ((value - low) / span if span else 0.5), 2)

    runs, run, dots = [], [], []
    for index, (point, value) in enumerate(zip(points, fractions)):
        if value is None:
            if run:
                runs.append(run)
                run = []
            continue
        x = round(left + (right - left) * (index / (len(points) - 1) if len(points) > 1 else 0.5), 2)
        height = y(value)
        run.append((x, height))
        dots.append({**point, 'x': x, 'y': height})
    if run:
        runs.append(run)
    segments = []
    baseline = y(0)
    for run in runs:
        path = ' '.join(f'{x},{height}' for x, height in run)
        area = f'{run[0][0]},{baseline} {path} {run[-1][0]},{baseline}' if len(run) > 1 else ''
        segments.append({'path': path, 'area': area})
    ticks = [{'y': y(value), 'label': f'{value * scale:.3g}'.replace('.', ',')}
             for value in sorted({low, 0, high}, reverse=True)]
    return {'line': {'segments': segments, 'dots': dots, 'ticks': ticks,
                     'gradient_zero': round(100 * (high / span), 4) if span else 50,
                     'has_positive': high > 0, 'has_negative': low < 0,
                     'first': points[0]['label'], 'last': points[-1]['label']}}


def _pie_layout(points, fractions, finite, palette=()):
    if any(value < 0 for value in finite):
        return {'chart_notice': gettext('Круговая диаграмма доступна для неотрицательных значений.')}
    total = sum(value or 0 for value in fractions)
    if not total:
        return {'chart_notice': gettext('Для круговой диаграммы нужно хотя бы одно положительное значение.')}

    sectors = [(point, value) for point, value in zip(points, fractions) if value]
    colors = palette or WIDGET_PALETTES[''][1]
    stops = []
    start = 0.0
    for index, (point, value) in enumerate(sectors):
        share = value / total * 100
        end = min(start + share, 100) if index + 1 < len(sectors) else 100
        color = colors[index % len(colors)]
        # При повторе палитры первый и последний секторы могут соприкасаться одним цветом.
        if index and index + 1 == len(sectors) and color == colors[0]:
            boundary = end - min(0.4, (end - start) / 8)
            stops.append(f'{color} {start:.8f}% {boundary:.8f}%, var(--border-strong) {boundary:.8f}% {end:.8f}%')
        else:
            stops.append(f'{color} {start:.8f}% {end:.8f}%')
        point.update(color=color, share=share)
        start = end
    return {'pie_gradient': ', '.join(stops)}


def gradient_stops(colors, line=None):
    steps = [index / (len(colors) - 1) for index in range(len(colors))]
    if line is None:
        return [(step * 100, color) for step, color in zip(steps, colors)]

    zero = line['gradient_zero']
    stops = []
    if line['has_positive']:
        stops.extend((zero * (1 - steps[i]), colors[i]) for i in range(len(colors) - 1, 0, -1))
    stops.append((zero, colors[0]))
    if line['has_negative']:
        stops.extend((zero + (100 - zero) * steps[i], colors[i]) for i in range(1, len(colors)))
    return stops


def _number(value, number_type):
    if value is None or not isfinite(value):
        return '—'
    # ClickHouse возвращает Decimal для части расчётов, а avg может вернуть Float64.
    return format_number(value, FieldType.FLOAT if isinstance(value, float) else number_type)
