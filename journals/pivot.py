"""Сводные таблицы по отфильтрованным записям ClickHouse."""
from math import isnan

from django import forms
from django.conf import settings

from . import ch
from .models import FieldType
from .query import QueryBuilder

AGGREGATES = {
    'count': ('Количество записей', 'count()'),
    'sum': ('Сумма', 'sumOrNull({field})'),
    'avg': ('Среднее', 'avgOrNull({field})'),
    'min': ('Минимум', 'minOrNull({field})'),
    'max': ('Максимум', 'maxOrNull({field})'),
}
MAX_ROWS = 100
MAX_COLUMNS = 30
TOTAL = object()
NAN = float('nan')


class PivotLimitError(ValueError):
    pass


class PivotForm(forms.Form):
    row = forms.ChoiceField(label='Строки', required=False)
    column = forms.ChoiceField(label='Столбцы', required=False)
    aggregate = forms.ChoiceField(label='Расчёт', choices=[(k, v[0]) for k, v in AGGREGATES.items()])
    measure = forms.ChoiceField(label='Числовое поле', required=False)

    def __init__(self, data, columns):
        super().__init__(data)
        dimensions = [
            (c.name, f'{c.label} (по дням)' if c.type == FieldType.DATETIME else c.label)
            for c in columns if c.type not in (FieldType.TEXT, FieldType.UUID)
        ]
        self.fields['row'].choices = [('', 'Без группировки'), *dimensions]
        self.fields['column'].choices = self.fields['row'].choices
        self.fields['measure'].choices = [('', 'Выберите для числового расчёта'),
                                          *((c.name, c.label) for c in columns if c.is_numeric)]

    def clean(self):
        data = super().clean()
        if data.get('row') and data['row'] == data.get('column'):
            self.add_error('column', 'Выберите разные поля для строк и столбцов.')
        if data.get('aggregate') in ('sum', 'avg', 'min', 'max') and not data.get('measure'):
            self.add_error('measure', 'Выберите числовое поле.')
        return data


def fetch_pivot(journal, columns, state, *, row, column, aggregate, measure):
    builder = QueryBuilder(columns)
    where = builder.where(state)
    dimensions = {c.name: c for c in columns}
    aliases = []
    select = []
    for name, alias in ((row, '_pivot_row'), (column, '_pivot_column')):
        if name:
            expr = ch.qi(name)
            if dimensions[name].type == FieldType.DATETIME:
                expr = f'toDate(toTimeZone({expr}, {ch.qs(settings.TIME_ZONE)}))'
            select.extend([f'{expr} AS {alias}', f'GROUPING({alias})'])
            aliases.append(alias)
        else:
            select.extend(['NULL', '1'])

    expression = AGGREGATES[aggregate][1]
    select.append(expression.format(field=ch.qi(measure)) if aggregate != 'count' else expression)
    group = f'GROUP BY CUBE ({", ".join(aliases)})' if aliases else ''
    limit = (MAX_ROWS + 1) * (MAX_COLUMNS + 1)
    result = ch.query(f'SELECT {", ".join(select)} FROM {ch.table(journal)} '
                      f'{where} {group} LIMIT {limit + 1}', builder.params)

    values = {}
    rows, headers = set(), set()
    for row_value, row_total, col_value, col_total, value in result.result_rows:
        # ClickHouse группирует NaN вместе, хотя в Python разные NaN не равны.
        if isinstance(row_value, float) and isnan(row_value):
            row_value = NAN
        if isinstance(col_value, float) and isnan(col_value):
            col_value = NAN
        if not row_total:
            rows.add(row_value)
        if not col_total:
            headers.add(col_value)
        values[TOTAL if row_total else row_value, TOTAL if col_total else col_value] = value
    if len(result.result_rows) > limit or len(rows) > MAX_ROWS or len(headers) > MAX_COLUMNS:
        raise PivotLimitError(
            f'В сводной таблице слишком много групп. Уточните фильтр или выберите другие поля '
            f'(до {MAX_ROWS} строк и {MAX_COLUMNS} столбцов).'
        )

    def ordered(keys):
        return [*sorted(keys, key=lambda value: (value is None, value is NAN, value)), TOTAL]

    header_keys = ordered(headers)
    missing = 0 if aggregate == 'count' else None
    return {
        'headers': header_keys,
        'rows': [(key, [values.get((key, header), missing) for header in header_keys]) for key in ordered(rows)],
        'errors': builder.errors,
    }
