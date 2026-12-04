"""Выборка данных журнала: быстрый поиск, дерево фильтров, сортировка, постраничный вывод.

Состояние представления целиком живёт в GET-параметрах, поэтому его можно сохранить,
передать ссылкой или выгрузить в CSV:

    q       — быстрый поиск (слова через пробел, «фраза в кавычках»)
    filter  — JSON-дерево условий: {"logic": "and"|"or", "not": false, "items": [условие | группа, ...]},
              условие: {"col": "status", "op": "gte", "value": "500", "value2": ""}
    sort    — столбцы через запятую, «-» в начале — по убыванию: "-_created_at,status"; "-" — сброс
    cols    — видимые столбцы в нужном порядке
    page, per — страница и её размер
"""

from django.utils.translation import gettext, gettext_lazy


import json
import re
from dataclasses import dataclass, field as dc_field
from urllib.parse import urlencode

from . import ch
from .models import DEFAULT_PAGE_SIZE, FieldType
from .schema import parse_value

MAX_DEPTH = 4
MAX_CONDITIONS = 100
MAX_SORT = 5
NO_SORT = '-'
PAGE_SIZES = [10, DEFAULT_PAGE_SIZE, 100, 250, 500, 1000]

OPERATORS = {
    'contains': gettext_lazy('содержит'),
    'not_contains': gettext_lazy('не содержит'),
    'eq': gettext_lazy('равно'),
    'ne': gettext_lazy('не равно'),
    'starts': gettext_lazy('начинается с'),
    'ends': gettext_lazy('заканчивается на'),
    'in': gettext_lazy('одно из'),
    'not_in': gettext_lazy('ни одно из'),
    'regex': gettext_lazy('рег. выражение'),
    'gt': gettext_lazy('больше'),
    'gte': gettext_lazy('больше или равно'),
    'lt': gettext_lazy('меньше'),
    'lte': gettext_lazy('меньше или равно'),
    'between': gettext_lazy('между'),
    'today': gettext_lazy('сегодня'),
    'yesterday': gettext_lazy('вчера'),
    'last_days': gettext_lazy('за последние N дней'),
    'this_week': gettext_lazy('текущая неделя'),
    'this_month': gettext_lazy('текущий месяц'),
    'prev_month': gettext_lazy('прошлый месяц'),
    'this_year': gettext_lazy('текущий год'),
    'true': gettext_lazy('да'),
    'false': gettext_lazy('нет'),
    'empty': gettext_lazy('пусто'),
    'not_empty': gettext_lazy('не пусто'),
}
TEMPORAL_LABELS = {
    'gt': gettext_lazy('позже'),
    'gte': gettext_lazy('не раньше'),
    'lt': gettext_lazy('раньше'),
    'lte': gettext_lazy('не позже'),
}

OPS_BY_KIND = {
    'string': ['contains', 'not_contains', 'eq', 'ne', 'starts', 'ends', 'in', 'not_in', 'regex',
               'empty', 'not_empty'],
    'choice': ['in', 'not_in', 'eq', 'ne', 'contains', 'empty', 'not_empty'],
    'number': ['eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'between', 'in', 'not_in', 'empty', 'not_empty'],
    'temporal': ['between', 'eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'today', 'yesterday', 'last_days',
                 'this_week', 'this_month', 'prev_month', 'this_year', 'empty', 'not_empty'],
    'bool': ['true', 'false', 'empty', 'not_empty'],
    'uuid': ['eq', 'ne', 'in', 'not_in', 'empty', 'not_empty'],
}
NO_VALUE_OPS = {'empty', 'not_empty', 'true', 'false', 'today', 'yesterday', 'this_week', 'this_month',
                'prev_month', 'this_year'}
LIST_OPS = {'in', 'not_in'}


def column_kind(col):
    if col.type == FieldType.CHOICE:
        return 'choice'
    if col.is_string:
        return 'string'
    if col.is_numeric:
        return 'number'
    if col.is_temporal:
        return 'temporal'
    if col.type == FieldType.BOOL:
        return 'bool'
    return 'uuid'


def operators_meta():
    """Описание операторов для конструктора фильтров в браузере."""
    return {
        'kinds': OPS_BY_KIND,
        'labels': OPERATORS,
        'temporal_labels': TEMPORAL_LABELS,
        'no_value': sorted(NO_VALUE_OPS),
        'list': sorted(LIST_OPS),
    }


def filter_client_config(columns, values_url):
    return {
        'columns': [{'name': c.name, 'label': c.label, 'kind': column_kind(c), 'type': c.type,
                     'choices': c.choices, 'system': c.system} for c in columns],
        'operators': operators_meta(),
        'valuesUrl': values_url,
    }


class FilterError(ValueError):
    pass


# ---------------------------------------------------------------- состояние представления

def _parse_sort(raw, colmap):
    result = []
    for part in (raw or '').split(','):
        part = part.strip()
        desc = part.startswith('-')
        name = part.lstrip('-+')
        if name in colmap and name not in [n for n, _ in result]:
            result.append((name, desc))
    return result[:MAX_SORT]


def _parse_filter(raw):
    if not raw:
        return None
    try:
        tree = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return tree if isinstance(tree, dict) else None


@dataclass
class ViewState:
    q: str = ''
    filter: dict = None
    sort: list = dc_field(default_factory=list)
    cols: list = dc_field(default_factory=list)
    page: int = 1
    per: int = DEFAULT_PAGE_SIZE

    @classmethod
    def from_params(cls, params, journal, columns):
        colmap = {c.name: c for c in columns}
        raw_sort = params.get('sort')
        sort = []
        if raw_sort != NO_SORT:
            sort = _parse_sort(raw_sort, colmap) or _parse_sort(journal.default_sort, colmap) \
                or [('_created_at', True)]
        cols = [n for n in (params.get('cols') or '').split(',') if n in colmap]
        cols = list(dict.fromkeys(cols)) or [c.name for c in columns if c.show_in_list] \
            or [c.name for c in columns[:8]]
        try:
            per = int(params.get('per') or journal.page_size)
        except ValueError:
            per = journal.page_size
        # Старые ссылки сохраняли прежний размер страницы даже при выборе по умолчанию.
        if per == 25 and journal.page_size == DEFAULT_PAGE_SIZE:
            per = DEFAULT_PAGE_SIZE
        per = min(max(per, 5), max(PAGE_SIZES))
        try:
            page = max(int(params.get('page') or 1), 1)
        except ValueError:
            page = 1
        return cls(q=(params.get('q') or '').strip()[:500], filter=_parse_filter(params.get('filter')),
                   sort=sort, cols=cols, page=page, per=per)

    @property
    def sort_param(self):
        return ','.join(('-' if desc else '') + name for name, desc in self.sort) or NO_SORT

    def params(self, **override):
        p = {
            'q': self.q,
            'filter': json.dumps(self.filter, ensure_ascii=False, separators=(',', ':')) if self.filter else '',
            'sort': self.sort_param,
            'cols': ','.join(self.cols),
            'per': self.per,
            'page': self.page,
        }
        p.update(override)
        return {k: v for k, v in p.items() if v not in ('', None) and not (k == 'page' and v == 1)}

    def querystring(self, **override):
        return urlencode(self.params(**override))

    @property
    def has_filter(self):
        return bool(self.filter and self.filter.get('items'))


# ---------------------------------------------------------------- построитель WHERE

_TOKEN_RE = re.compile(r'"([^"]+)"|(\S+)')


def _like_escape(s):
    return s.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


class QueryBuilder:
    def __init__(self, columns):
        self.columns = columns
        self.colmap = {c.name: c for c in columns}
        self.params = {}
        self.errors = []
        self.filtered_columns = set()
        self._count = 0

    def p(self, value, ch_type):
        name = f'p{len(self.params)}'
        self.params[name] = value
        return f'{{{name}:{ch_type}}}'

    # -------- быстрый поиск

    def search_expr(self, col):
        c = ch.qi(col.name)
        if col.is_string:
            return f"ifNull({c}, '')"
        if col.type == FieldType.DATE:
            return f"ifNull(formatDateTime({c}, '%d.%m.%Y'), '')"
        if col.type == FieldType.DATETIME:
            return f"ifNull(formatDateTime({c}, '%d.%m.%Y %H:%i:%S'), '')"
        if col.type == FieldType.BOOL:
            yes, no = gettext('да'), gettext('нет')
            yes = self.p(f'да {yes}' if yes != 'да' else yes, 'String')
            no = self.p(f'нет {no}' if no != 'нет' else no, 'String')
            return f"multiIf({c} IS NULL, '', {c}, {yes}, {no})"
        return f"ifNull(toString({c}), '')"

    def search(self, q):
        cols = [c for c in self.columns if c.searchable]
        if not q or not cols:
            return None
        parts = []
        for m in _TOKEN_RE.finditer(q):
            token = (m.group(1) or m.group(2)).strip()
            if not token:
                continue
            ph = self.p(token, 'String')
            parts.append('(' + ' OR '.join(f'positionCaseInsensitiveUTF8({self.search_expr(c)}, {ph}) > 0'
                                            for c in cols) + ')')
        return ' AND '.join(parts[:20]) or None

    # -------- дерево фильтров

    def tree(self, node):
        self._count = 0
        return self._tree(node, 0)

    def _tree(self, node, depth):
        if not isinstance(node, dict) or depth > MAX_DEPTH:
            return None
        if 'items' not in node:
            self._count += 1
            return self.condition(node) if self._count <= MAX_CONDITIONS else None
        parts = [s for s in (self._tree(item, depth + 1) for item in (node.get('items') or [])[:MAX_CONDITIONS])
                 if s]
        if not parts:
            return None
        glue = ' OR ' if node.get('logic') == 'or' else ' AND '
        sql = '(' + glue.join(parts) + ')'
        return f'NOT {sql}' if node.get('not') else sql

    def condition(self, cond):
        col = self.colmap.get(cond.get('col'))
        op = cond.get('op')
        if not col:
            return None
        kind = column_kind(col)
        if op not in OPS_BY_KIND[kind]:
            self.errors.append(
                gettext('«%(label)s»: оператор «%(operator)s» не подходит для этого типа')
                % {'label': col.label, 'operator': OPERATORS.get(op, op)}
            )
            return None
        try:
            sql = self._condition(col, kind, op, cond.get('value'), cond.get('value2'))
        except FilterError as e:
            self.errors.append(f'«{col.label}»: {e}')
            return None
        if sql:
            self.filtered_columns.add(col.name)
        return sql

    def _value(self, col, raw):
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raise FilterError(gettext('не указано значение'))
        try:
            return parse_value(col.type, raw)
        except ValueError as e:
            raise FilterError(str(e))

    def _condition(self, col, kind, op, value, value2):
        c = ch.qi(col.name)
        ptype = col.param_type

        if op == 'empty':
            return f"({c} IS NULL OR {c} = '')" if col.is_string else f'{c} IS NULL'
        if op == 'not_empty':
            return f"({c} IS NOT NULL AND {c} != '')" if col.is_string else f'{c} IS NOT NULL'
        if op in ('true', 'false'):
            return f'{c} = {op}'

        if op in LIST_OPS:
            if isinstance(value, str):
                value = re.split(r'[\n;]+' if col.is_string else r'[\n;,\s]+', value)
            values = [v.strip() if isinstance(v, str) else v for v in (value or [])]
            values = [self._value(col, v) for v in values if v not in ('', None)]
            if not values:
                raise FilterError(gettext('список значений пуст'))
            ph = self.p(values, f'Array({ptype})')
            return f'{c} IN {ph}' if op == 'in' else f'({c} IS NULL OR {c} NOT IN {ph})'

        if kind in ('string', 'choice'):
            if value is None or str(value) == '':
                raise FilterError(gettext('не указано значение'))
            s = str(value)
            if op == 'eq':
                return f'{c} = {self.p(s, "String")}'
            if op == 'ne':
                return f'({c} IS NULL OR {c} != {self.p(s, "String")})'
            if op == 'regex':
                return f"match(ifNull({c}, ''), {self.p(s, 'String')})"
            pattern = {'contains': f'%{_like_escape(s)}%', 'not_contains': f'%{_like_escape(s)}%',
                       'starts': f'{_like_escape(s)}%', 'ends': f'%{_like_escape(s)}'}[op]
            neg = 'NOT ' if op == 'not_contains' else ''
            return f"ifNull({c}, '') {neg}ILIKE {self.p(pattern, 'String')}"

        if kind == 'temporal':
            return self._temporal(col, c, op, value, value2)

        # число, uuid
        if op == 'between':
            return self._between(c, ptype, self._opt(col, value), self._opt(col, value2))
        v = self.p(self._value(col, value), ptype)
        return {
            'eq': f'{c} = {v}', 'ne': f'({c} IS NULL OR {c} != {v})',
            'gt': f'{c} > {v}', 'gte': f'{c} >= {v}', 'lt': f'{c} < {v}', 'lte': f'{c} <= {v}',
        }[op]

    def _opt(self, col, raw):
        return None if raw in (None, '') else self._value(col, raw)

    def _between(self, expr, ptype, lo, hi):
        if lo is None and hi is None:
            raise FilterError(gettext('не указаны границы диапазона'))
        parts = []
        if lo is not None:
            parts.append(f'{expr} >= {self.p(lo, ptype)}')
        if hi is not None:
            parts.append(f'{expr} <= {self.p(hi, ptype)}')
        return '(' + ' AND '.join(parts) + ')'

    def _temporal(self, col, c, op, value, value2):
        day = f'toDate({c})'
        relative = {
            'today': f'{day} = today()',
            'yesterday': f'{day} = yesterday()',
            'this_week': f'toStartOfWeek({c}, 1) = toStartOfWeek(today(), 1)',
            'this_month': f'toStartOfMonth({c}) = toStartOfMonth(today())',
            'prev_month': f'toStartOfMonth({c}) = addMonths(toStartOfMonth(today()), -1)',
            'this_year': f'toYear({c}) = toYear(today())',
        }
        if op in relative:
            return relative[op]
        if op == 'last_days':
            try:
                n = int(str(value).strip())
            except (TypeError, ValueError):
                raise FilterError(gettext('укажите количество дней целым числом'))
            if not 1 <= n <= 100000:
                raise FilterError(gettext('количество дней вне диапазона'))
            return f'({day} > today() - {self.p(n, "UInt32")} AND {day} <= today())'

        # Значение без времени сравниваем по дням (для DateTime — по toDate),
        # значение со временем — точно.
        def bound(raw):
            if raw in (None, ''):
                return None
            raw = str(raw).strip()
            if col.type == FieldType.DATETIME and re.search(r'\d:\d', raw):
                return 'exact', self._value(col, raw)
            try:
                return 'day', parse_value(FieldType.DATE, raw.split('T')[0].split(' ')[0])
            except ValueError as e:
                raise FilterError(str(e))

        def side(b, sql_op):
            mode, v = b
            if mode == 'exact':
                return f'{c} {sql_op} {self.p(v, "DateTime")}'
            return f'{day if col.type == FieldType.DATETIME else c} {sql_op} {self.p(v, "Date32")}'

        if op == 'between':
            lo, hi = bound(value), bound(value2)
            if not lo and not hi:
                raise FilterError(gettext('не указаны границы периода'))
            parts = ([side(lo, '>=')] if lo else []) + ([side(hi, '<=')] if hi else [])
            return '(' + ' AND '.join(parts) + ')'
        b = bound(value)
        if not b:
            raise FilterError(gettext('не указано значение'))
        sql_op = {'eq': '=', 'ne': '!=', 'gt': '>', 'gte': '>=', 'lt': '<', 'lte': '<='}[op]
        expr = side(b, sql_op)
        return f'({c} IS NULL OR {expr})' if op == 'ne' else expr

    # -------- итоговые условия

    def where(self, state):
        parts = [s for s in (self.search(state.q), self.tree(state.filter) if state.filter else None) if s]
        return ('WHERE ' + ' AND '.join(parts)) if parts else ''


def order_by(state):
    parts = [f'{ch.qi(name)} {"DESC" if desc else "ASC"} NULLS LAST' for name, desc in state.sort]
    if '_id' not in [n for n, _ in state.sort]:
        parts.append('`_id`')
    return 'ORDER BY ' + ', '.join(parts)


# ---------------------------------------------------------------- выполнение

@dataclass
class Page:
    rows: list
    total: int
    page: int
    per: int
    errors: list
    filtered_columns: set = dc_field(default_factory=set)

    @property
    def pages(self):
        return max((self.total + self.per - 1) // self.per, 1)

    @property
    def start(self):
        return (self.page - 1) * self.per + 1 if self.total else 0

    @property
    def end(self):
        return min(self.page * self.per, self.total)

    def page_range(self):
        """Номера страниц для навигации; None — пропуск («…»)."""
        n, cur = self.pages, self.page
        shown = sorted({1, 2, n - 1, n, *range(cur - 2, cur + 3)} & set(range(1, n + 1)))
        result, prev = [], 0
        for i in shown:
            if i - prev > 1:
                result.append(None)
            result.append(i)
            prev = i
        return result


def fetch_page(journal, columns, state):
    qb = QueryBuilder(columns)
    where = qb.where(state)
    t = ch.table(journal)
    total = ch.query(f'SELECT count() FROM {t} {where}', qb.params).result_rows[0][0]
    pages = max((total + state.per - 1) // state.per, 1)
    page = min(state.page, pages)
    # первый столбец — всегда _id (для ссылок на запись), дальше — видимые столбцы
    select = ', '.join(ch.qi(n) for n in ['_id', *state.cols])
    res = ch.query(f'SELECT {select} FROM {t} {where} {order_by(state)} '
                   f'LIMIT {int(state.per)} OFFSET {int((page - 1) * state.per)}', qb.params)
    return Page(res.result_rows, total, page, state.per, qb.errors, qb.filtered_columns)


def iter_rows(journal, columns, state, names, limit, block=10000):
    """Все строки выборки (для выгрузки) блоками, без загрузки целиком в память."""
    qb = QueryBuilder(columns)
    where = qb.where(state)
    select = ', '.join(ch.qi(n) for n in names)
    sql = f'SELECT {select} FROM {ch.table(journal)} {where} {order_by(state)} LIMIT {int(limit)}'
    try:
        with ch.client().query_row_block_stream(sql, parameters=qb.params) as stream:
            for rows in stream:
                yield from rows
    except Exception as e:
        raise ch.ClickHouseError(ch._short_error(e))


def distinct_values(journal, col, q='', limit=30):
    """Самые частые значения столбца (подсказки в фильтрах)."""
    qb = QueryBuilder([col])
    c = ch.qi(col.name)
    where = f'WHERE {c} IS NOT NULL'
    if q:
        where += f' AND positionCaseInsensitiveUTF8({qb.search_expr(col)}, {qb.p(q, "String")}) > 0'
    res = ch.query(f'SELECT {c} AS v, count() AS n FROM {ch.table(journal)} {where} '
                   f'GROUP BY v ORDER BY n DESC, v LIMIT {int(limit)}', qb.params)
    return res.result_rows
