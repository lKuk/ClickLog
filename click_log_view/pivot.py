"""Сводные таблицы по отфильтрованным записям ClickHouse."""
from itertools import groupby
from math import isnan

from django import forms
from django.utils.translation import gettext, gettext_lazy
from django.conf import settings

from . import ch
from .models import FieldType
from .query import QueryBuilder

AGGREGATES = {
    'count': (gettext_lazy('Количество'), 'count({field})'),
    'sum': (gettext_lazy('Сумма'), 'sumOrNull({field})'),
    'avg': (gettext_lazy('Среднее'), 'avgOrNull({field})'),
    'min': (gettext_lazy('Минимум'), 'minOrNull({field})'),
    'max': (gettext_lazy('Максимум'), 'maxOrNull({field})'),
}
MAX_ROWS = 100
MAX_COLUMNS = 30
MAX_LEVELS = 4
NAN = float('nan')


def aggregate_sql(aggregate, measure):
    expression = AGGREGATES[aggregate][1]
    field = '' if aggregate == 'count' and not measure else ch.qi(measure)
    return expression.format(field=field)


def dimension_sql(column):
    expr = ch.qi(column.name)
    if column.type == FieldType.DATETIME:
        return f'toDate(toTimeZone({expr}, {ch.qs(settings.TIME_ZONE)}))'
    return expr


class PivotLimitError(ValueError):
    pass


class PivotForm(forms.Form):
    row = forms.MultipleChoiceField(label=gettext_lazy('Строки'), required=False)
    column = forms.MultipleChoiceField(label=gettext_lazy('Столбцы'), required=False)
    aggregate = forms.ChoiceField(label=gettext_lazy('Расчёт'), choices=[(k, v[0]) for k, v in AGGREGATES.items()])
    measure = forms.ChoiceField(label=gettext_lazy('Числовое поле'), required=False)

    def __init__(self, data, columns):
        super().__init__(data)
        dimensions = [
            (c.name, gettext('%(label)s (по дням)') % {'label': c.label} if c.type == FieldType.DATETIME else c.label)
            for c in columns if c.type not in (FieldType.TEXT, FieldType.UUID)
        ]
        self.fields['row'].choices = [('', gettext('Без группировки')), *dimensions]
        self.fields['column'].choices = self.fields['row'].choices
        self.fields['measure'].choices = [('', gettext('Выберите для числового расчёта')),
                                          *((c.name, c.label) for c in columns if c.is_numeric)]

    def clean(self):
        data = super().clean()
        for axis in ('row', 'column'):
            if axis not in data:
                continue
            names = [name for name in data[axis] if name]
            data[axis] = names
            if len(names) > MAX_LEVELS:
                self.add_error(axis, gettext('Выберите не более %(MAX_LEVELS)s полей.') % {'MAX_LEVELS': MAX_LEVELS})
            elif len(names) != len(set(names)):
                self.add_error(axis, gettext('Каждое поле можно выбрать только один раз.'))
        if set(data.get('row', ())) & set(data.get('column', ())):
            self.add_error('column', gettext('Выберите разные поля для строк и столбцов.'))
        if data.get('aggregate') in ('sum', 'avg', 'min', 'max') and not data.get('measure'):
            self.add_error('measure', gettext('Выберите числовое поле.'))
        return data


def axis_headers(keys, depth):
    """Объединяет соседние заголовки с общим предком."""
    for level in range(depth or 1):
        band = []
        for prefix, entries in groupby(enumerate(keys), key=lambda entry: entry[1][:level + 1]):
            if len(prefix) < level:
                continue
            start, _ = next(entries)
            subtotal = len(prefix) == level
            band.append({'start': start, 'span': 1 + sum(1 for _ in entries),
                         'levels': max(1, depth - level) if subtotal else 1,
                         'subtotal': subtotal, 'value': None if subtotal else prefix[-1]})
        yield band


def sort_axis(keys):
    # Внутри группы её дочерние значения идут перед промежуточным итогом.
    return sorted(keys, key=lambda key: (
        *((0, value is None, value is NAN, value) for value in key), (1,)
    ))


def fetch_pivot(journal, columns, state, *, row, column, aggregate, measure):
    builder = QueryBuilder(columns)
    where = builder.where(state)
    dimensions = {c.name: c for c in columns}
    select = []
    aliases = []
    for index, name in enumerate(row + column):
        alias = f'_pivot_{index}'
        expr = dimension_sql(dimensions[name])
        select.extend([f'{expr} AS {alias}', f'GROUPING({alias})'])
        aliases.append(alias)

    select.append(aggregate_sql(aggregate, '' if aggregate == 'count' else measure))
    row_depth = len(row)
    group = ''
    if aliases:
        # Итог для каждой пары префиксов строк и столбцов, включая общий итог.
        sets = [', '.join(aliases[:i] + aliases[row_depth:row_depth + j])
                for i in range(row_depth + 1) for j in range(len(column) + 1)]
        group = 'GROUP BY GROUPING SETS (' + ', '.join(f'({fields})' for fields in sets) + ')'
    limit = (MAX_ROWS + 1) * (MAX_COLUMNS + 1)
    result = ch.query(f'SELECT {", ".join(select)} FROM {ch.table(journal)} '
                      f'{where} {group} LIMIT {limit + 1}', builder.params)

    values = {}
    rows, headers = {()}, {()}
    for result_row in result.result_rows:
        axes = [[], []]
        for index, (value, subtotal) in enumerate(zip(result_row[:-1:2], result_row[1:-1:2])):
            if not subtotal:
                axis = axes[0] if index < row_depth else axes[1]
                axis.append(NAN if isinstance(value, float) and isnan(value) else value)
        row_key, column_key = map(tuple, axes)
        rows.add(row_key)
        headers.add(column_key)
        values[row_key, column_key] = result_row[-1]
    if len(result.result_rows) > limit or len(rows) > MAX_ROWS + 1 or len(headers) > MAX_COLUMNS + 1:
        raise PivotLimitError(
            gettext(
                'В сводной таблице слишком много групп. Уточните фильтр или выберите другие поля (до '
                '%(MAX_ROWS)s строк и %(MAX_COLUMNS)s столбцов).'
            ) % {'MAX_ROWS': MAX_ROWS, 'MAX_COLUMNS': MAX_COLUMNS}
        )

    row_keys, header_keys = sort_axis(rows), sort_axis(headers)
    row_headers = [[] for _ in row_keys]
    for band in axis_headers(row_keys, row_depth):
        for cell in band:
            row_headers[cell['start']].append(cell)
    missing = 0 if aggregate == 'count' else None
    return {
        'column_bands': list(axis_headers(header_keys, len(column))),
        'column_keys': header_keys,
        'row_labels': [dimensions[name].label for name in row] or [gettext('Группа')],
        'rows': [{'headers': cells, 'key': key, 'subtotal': len(key) < max(1, row_depth),
                  'values': [(values.get((key, header), missing), len(header) < max(1, len(column)))
                             for header in header_keys]}
                 for key, cells in zip(row_keys, row_headers)],
        'errors': builder.errors,
    }


def pivot_csv_rows(pivot):
    def axis_label(value):
        if value is None:
            return gettext('Нет значения')
        if value == '':
            return gettext('Пустая строка')
        return value

    def axis_cells(key, depth):
        labels = [axis_label(value) for value in key]
        if len(labels) < depth:
            labels.append(gettext('Итого'))
        return labels + [''] * (depth - len(labels))

    row_labels = [str(label) for label in pivot['row_labels']]
    column_depth = len(pivot['column_bands'])
    columns = [axis_cells(key, column_depth) for key in pivot['column_keys']]
    for level, labels in enumerate(zip(*columns)):
        yield [*(row_labels if level == 0 else [''] * len(row_labels)), *labels]
    for row in pivot['rows']:
        yield axis_cells(row['key'], len(row_labels)) + [value for value, _ in row['values']]
