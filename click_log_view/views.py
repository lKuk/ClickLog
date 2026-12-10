"""Работа с данными журналов: таблица, фильтры, записи, импорт и выгрузка."""
import csv
import io
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse, QueryDict, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import get_language, gettext, override
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers

from . import ch
from .forms import ImportForm, RecordDialogSizeForm, RecordForm, default_initial
from .models import DefaultSavedView, FieldType, RecordDialogSize, SavedView
from .notifications import update_record
from .permissions import can_edit, get_journal, is_admin, visible_journals
from .pivot import MAX_LEVELS, PivotForm, PivotLimitError, fetch_pivot, pivot_csv_rows
from .query import PAGE_SIZES, ViewState, distinct_values, fetch_page, filter_client_config, iter_rows
from .schema import empty_value, journal_columns, normalize_ch_value, parse_value

IMPORT_MAX_ERRORS = 50
IMPORT_CHUNK = 50000
SAVED_VIEW_ROUTES = {
    SavedView.Kind.RECORDS: 'journal_data',
    SavedView.Kind.PIVOT: 'journal_pivot',
}
FILTER_KEYS = ('q', 'filter')


def _next_url(request, default):
    url = request.POST.get('next') or request.GET.get('next')
    if url and url_has_allowed_host_and_scheme(url, {request.get_host()}):
        return url
    return default


@login_required
def home(request):
    journals = list(visible_journals(request.user).prefetch_related('fields'))
    stats = ch.table_stats()
    for j in journals:
        j.rows, j.bytes = stats.get(j.table_name, (None, None))
    return render(request, 'journals/home.html', {'journals': journals})


# ---------------------------------------------------------------- таблица журнала

def _saved_views(request, journal):
    return SavedView.objects.filter(journal=journal).filter(Q(user=request.user) | Q(shared=True))


def _default_views(request, journal):
    defaults = DefaultSavedView.objects.filter(journal=journal, user=request.user,
                                               view__in=_saved_views(request, journal)).select_related('view')
    return {default.kind: default.view for default in defaults}


def _selection(params):
    return {key: params[key] for key in FILTER_KEYS if params.get(key)}


def _layout_params(query):
    params = QueryDict(query, mutable=True)
    for key in FILTER_KEYS:
        params.pop(key, None)
    return params


def _view_url(pk, kind, query, selection=None):
    params = _layout_params(query)
    params.update(selection or {})
    return reverse(SAVED_VIEW_ROUTES[kind], args=[pk]) + '?' + (params.urlencode() or 'reset=1')


def _layout_views(request, journal, kind, state):
    views = list(_saved_views(request, journal).filter(kind=kind))
    selection = _selection(state.params())
    for view in views:
        view.apply_url = _view_url(journal.pk, kind, view.query, selection)
    return views


def journal_controls(request, journal, columns, state, default_views, *, extra_params=()):
    params = state.params(page=1)
    extra = [(name, value) for name in extra_params for value in request.GET.getlist(name)]
    filter_params = [(key, value) for key, value in params.items() if key not in FILTER_KEYS] + extra
    filter_views = list(_saved_views(request, journal).filter(kind=SavedView.Kind.FILTERS))
    for view in filter_views:
        view.apply_url = '?' + urlencode(filter_params + list(_selection(QueryDict(view.query)).items()))
    default_pivot = default_views.get(SavedView.Kind.PIVOT)
    pivot_params = _layout_params(default_pivot.query if default_pivot else '')
    for key, value in params.items():
        pivot_params[key] = value
    records_url = reverse('journal_data', args=[journal.pk])
    if state.q or state.has_filter or SavedView.Kind.RECORDS not in default_views:
        records_url += '?' + urlencode(params)
    return {
        'records_url': records_url,
        'pivot_query': pivot_params.urlencode(),
        'filter_client': {
            **filter_client_config(columns, reverse('journal_values', args=[journal.pk])),
            'filter': state.filter,
        },
        'filter_params': filter_params,
        'filter_views': filter_views,
        'selection_query': urlencode(_selection(params)),
        'can_edit': can_edit(request.user, journal),
        'clear_filter_url': '?' + urlencode(list(state.params(page=1, q='', filter='').items()) + extra),
        'filter_value': params.get('filter', ''),
    }


@login_required
def journal_data(request, pk):
    journal = get_journal(request, pk)
    kind = SavedView.Kind.RECORDS
    default_views = _default_views(request, journal)
    default_view = default_views.get(kind)
    if not request.GET and default_view and default_view.query:
        return redirect(_view_url(pk, kind, default_view.query))
    columns = journal_columns(journal)
    colmap = {c.name: c for c in columns}
    state = ViewState.from_params(request.GET, journal, columns)
    base_params = state.params(page=1)

    page, error = None, None
    try:
        page = fetch_page(journal, columns, state)
    except ch.ClickHouseError as e:
        error = str(e)

    visible = [colmap[n] for n in state.cols]
    sort_pos = {name: (i + 1, desc) for i, (name, desc) in enumerate(state.sort)}
    filtered_columns = page.filtered_columns if page else set()
    headers = [{'col': c, 'sort': sort_pos.get(c.name), 'filtered': c.name in filtered_columns} for c in visible]
    rows = []
    if page:
        for r in page.rows:
            rows.append({'id': r[0], 'cells': [(c, normalize_ch_value(v)) for c, v in zip(visible, r[1:])]})

    client = {
        'sort': [[n, d] for n, d in state.sort],
        'cols': state.cols,
        'defaultCols': [c.name for c in columns if c.show_in_list],
    }
    controls = journal_controls(request, journal, columns, state, default_views)
    record_dialog_enabled = controls['can_edit'] and (journal.allow_manual_records or bool(rows))
    dialog_size = None
    if record_dialog_enabled:
        dialog_size = RecordDialogSize.objects.filter(journal=journal, user=request.user).first()
    return render(request, 'journals/data.html', {
        **controls,
        'active_tab': 'data',
        'journal': journal,
        'state': state,
        'page': page,
        'error': error,
        'headers': headers,
        'rows': rows,
        'saved_views': _layout_views(request, journal, kind, state),
        'default_view': default_view,
        'page_sizes': sorted({*PAGE_SIZES, state.per}),
        'client': client,
        'view_query': state.querystring(q='', filter=''),
        'export_query': state.querystring(page=1),
        'base_query': urlencode(base_params),
        'can_delete_records': controls['can_edit'] and journal.allow_record_delete,
        'record_dialog_enabled': record_dialog_enabled,
        'record_dialog_size': dialog_size,
    })


@login_required
def journal_pivot(request, pk):
    journal = get_journal(request, pk)
    export_csv = request.GET.get('export') == 'csv'
    if export_csv and not journal.allow_csv_export:
        raise PermissionDenied(gettext('В этом журнале запрещён экспорт в CSV.'))
    kind = SavedView.Kind.PIVOT
    default_views = _default_views(request, journal)
    default_view = default_views.get(kind)
    if not request.GET and default_view and default_view.query:
        return redirect(_view_url(pk, kind, default_view.query))
    columns = journal_columns(journal)
    state = ViewState.from_params(request.GET, journal, columns)
    params = state.params(page=1)
    options = request.GET.copy()
    options.setdefault('aggregate', 'count')
    form = PivotForm(options, columns)
    pivot, error, current_query = None, None, ''
    if form.is_valid():
        current_query = urlencode(state.params(page=1, **form.cleaned_data), doseq=True)
        try:
            pivot = fetch_pivot(journal, columns, state, **form.cleaned_data)
        except (ch.ClickHouseError, PivotLimitError) as e:
            error = str(e)
    if pivot is not None and export_csv:
        return _pivot_csv_response(journal, pivot)
    return render(request, 'journals/pivot.html', {
        **journal_controls(request, journal, columns, state, default_views, extra_params=tuple(form.fields)),
        'active_tab': 'pivot',
        'journal': journal,
        'form': form,
        'axes': [(field, (field.value() or [])[:MAX_LEVELS] or [''])
                 for field in (form['row'], form['column'])],
        'level_limit': MAX_LEVELS,
        'pivot': pivot,
        'error': error,
        'state': state,
        'params': params,
        'base_query': state.querystring(page=1),
        'saved_views': _layout_views(request, journal, kind, state),
        'default_view': default_view,
        'current_query': current_query,
        'view_query': _layout_params(current_query).urlencode(),
    })


@login_required
def journal_values(request, pk):
    """Частые значения столбца — подсказки в конструкторе фильтров."""
    journal = get_journal(request, pk)
    colmap = {c.name: c for c in journal_columns(journal)}
    col = colmap.get(request.GET.get('col'))
    if not col or col.type in (FieldType.TEXT, FieldType.UUID):
        return JsonResponse({'values': []})
    try:
        rows = distinct_values(journal, col, (request.GET.get('q') or '').strip()[:200])
    except ch.ClickHouseError as e:
        return JsonResponse({'values': [], 'error': str(e)})
    values = []
    for v, n in rows:
        v = normalize_ch_value(v)
        values.append({'value': filter_value(v), 'label': display_text(v), 'count': n})
    return JsonResponse({'values': values})


def filter_value(v):
    """Значение в формате, который понимает фильтр."""
    if isinstance(v, datetime):
        return v.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, bool):
        return '1' if v else '0'
    return str(v)


def display_text(v, *, boolean_labels=None):
    if v is None:
        return ''
    if isinstance(v, bool):
        return boolean_labels[v] if boolean_labels is not None else (gettext('Да') if v else gettext('Нет'))
    if isinstance(v, datetime):
        return v.strftime('%d.%m.%Y %H:%M:%S')
    if isinstance(v, date):
        return v.strftime('%d.%m.%Y')
    if isinstance(v, (float, Decimal)) and not isinstance(v, bool):
        return str(v).replace('.', ',')
    return str(v)


# ---------------------------------------------------------------- выгрузка

def _pivot_csv_response(journal, pivot):
    def cell(value):
        if isinstance(value, str) and (
            value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@'))
        ):
            return "'" + value
        return display_text(value)

    filename = f'{journal.table_name}_pivot_{datetime.now():%Y%m%d_%H%M}.csv'
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')
    writer = csv.writer(response, delimiter=';')
    writer.writerows(map(cell, row) for row in pivot_csv_rows(pivot))
    return response


@login_required
def journal_export(request, pk):
    journal = get_journal(request, pk)
    if not journal.allow_csv_export:
        raise PermissionDenied(gettext('В этом журнале запрещён экспорт в CSV.'))
    columns = journal_columns(journal)
    colmap = {c.name: c for c in columns}
    state = ViewState.from_params(request.GET, journal, columns)
    if request.GET.get('all_cols'):
        state.cols = [c.name for c in columns]
    cols = [colmap[n] for n in state.cols]
    headers = [str(c.label) for c in cols]
    boolean_labels = {True: gettext('Да'), False: gettext('Нет')}

    def generate():
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=';')
        buf.write('﻿')
        w.writerow(headers)
        for row in iter_rows(journal, columns, state, state.cols, settings.EXPORT_MAX_ROWS):
            w.writerow([display_text(normalize_ch_value(v), boolean_labels=boolean_labels) for v in row])
            if buf.tell() > 65536:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()

    stream = generate()
    try:
        first = next(stream)
    except ch.ClickHouseError as e:
        messages.error(request, gettext('Не удалось выгрузить данные: %(e)s') % {'e': e})
        return redirect(reverse('journal_data', args=[pk]) + '?' + state.querystring())

    def chained():
        yield first
        yield from stream

    filename = f'{journal.table_name}_{datetime.now():%Y%m%d_%H%M}.csv'
    response = StreamingHttpResponse(chained(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# ---------------------------------------------------------------- записи

def _to_ch(f, value):
    if value in (None, ''):
        return empty_value(f.type, f.nullable)
    if f.type == FieldType.DECIMAL:
        return Decimal(value).quantize(Decimal('0.01'))
    return value


def _manual_record_journal(request, pk):
    journal = get_journal(request, pk, edit=True)
    if not journal.allow_manual_records:
        raise PermissionDenied(gettext('В этом журнале запрещено добавлять записи вручную.'))
    return journal


def _record_form_options(fields, modal):
    if modal:
        return {'journal_fields': fields, 'prefix': 'record', 'empty_choice_label': ''}
    return {'journal_fields': fields}


def _record_dialog_response(request, fields, form, *, journal, back, added=False, rid=None, system=()):
    html = render_to_string('journals/_record_create_form.html', {
        'journal': journal, 'form': form, 'back': back, 'action': request.path,
        'added': added, 'rid': rid,
        'system': sorted(system, key=lambda field: field[0].name != '_created_by'),
        'layout_fields': [(f.pk, f.type == FieldType.TEXT, form[f.name]) for f in fields],
    }, request)
    return JsonResponse({'html': html, 'added': added}, status=422 if form.errors else 200)


@login_required
@require_POST
def record_dialog_size(request, pk):
    journal = get_journal(request, pk, edit=True)
    form = RecordDialogSizeForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    RecordDialogSize.objects.update_or_create(journal=journal, user=request.user, defaults=form.cleaned_data)
    return HttpResponse(status=204)


@login_required
@never_cache
@vary_on_headers('X-Requested-With')
def record_create(request, pk):
    journal = _manual_record_journal(request, pk)
    fields = list(journal.fields.all())
    back = _next_url(request, reverse('journal_data', args=[pk]))
    modal = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    form_options = _record_form_options(fields, modal)
    added = False
    if request.method == 'POST':
        form = RecordForm(request.POST, **form_options)
        if form.is_valid():
            values = [_to_ch(f, form.cleaned_data[f.name]) for f in fields]
            try:
                ch.insert(journal, [values + [request.user.username]], [f.name for f in fields] + ['_created_by'])
            except ch.ClickHouseError as e:
                form.add_error(None, gettext('Ошибка ClickHouse: %(e)s') % {'e': e})
            else:
                added = True
                add_another = 'add_another' in request.POST
                if not modal or not add_another:
                    messages.success(request, gettext('Запись добавлена.'))
                    if modal:
                        return JsonResponse({'redirect': back})
                    if add_another:
                        return redirect(reverse('record_create', args=[pk]) + '?' + urlencode({'next': back}))
                    return redirect(back)
    if request.method != 'POST' or added:
        form = RecordForm(initial={f.name: default_initial(f) for f in fields}, **form_options)
    if modal:
        return _record_dialog_response(request, fields, form, journal=journal, back=back, added=added)
    return render(request, 'journals/record_form.html', {
        'journal': journal, 'form': form, 'back': back, 'creating': True, 'can_edit': True,
    })


@login_required
@never_cache
@vary_on_headers('X-Requested-With')
def record_edit(request, pk, rid):
    journal = get_journal(request, pk)
    editable = can_edit(request.user, journal)
    modal = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    if not editable and (modal or request.method == 'POST'):
        raise PermissionDenied
    fields = list(journal.fields.all())
    columns = journal_columns(journal, fields)
    back = _next_url(request, reverse('journal_data', args=[pk]))
    try:
        res = ch.query(f'SELECT {", ".join(ch.qi(c.name) for c in columns)} FROM {ch.table(journal)} '
                       'WHERE `_id` = {id:UUID} LIMIT 1', {'id': rid})
    except ch.ClickHouseError as e:
        if modal:
            return HttpResponse(status=503)
        messages.error(request, str(e))
        return redirect(back)
    if not res.result_rows:
        raise Http404(gettext('Запись не найдена'))
    record = {c.name: normalize_ch_value(v) for c, v in zip(columns, res.result_rows[0])}
    initial = {}
    for f in fields:
        v = record[f.name]
        initial[f.name] = ('1' if v else '0') if f.type == FieldType.BOOL and v is not None else v

    form_options = _record_form_options(fields, modal)
    if request.method == 'POST':
        form = RecordForm(request.POST, initial=initial, **form_options)
        if form.is_valid():
            colmap = {c.name: c for c in columns}
            changes = [(colmap[f.name], _to_ch(f, form.cleaned_data[f.name])) for f in fields
                       if f.name in form.changed_data]
            if not changes:
                messages.info(request, gettext('Изменений нет.'))
                return JsonResponse({'redirect': back}) if modal else redirect(back)
            try:
                update_record(journal, rid, columns, changes)
            except ch.ClickHouseError as e:
                form.add_error(None, gettext('Ошибка ClickHouse: %(e)s') % {'e': e})
            else:
                messages.success(request, gettext('Запись сохранена.'))
                return JsonResponse({'redirect': back}) if modal else redirect(back)
    else:
        form = RecordForm(initial=initial, **form_options)
    if not editable:
        for fld in form.fields.values():
            fld.disabled = True

    system = [(c, record[c.name]) for c in columns if c.system]
    if modal:
        return _record_dialog_response(request, fields, form, journal=journal, back=back, rid=rid, system=system)
    return render(request, 'journals/record_form.html', {
        'journal': journal, 'form': form, 'back': back, 'creating': False, 'can_edit': editable,
        'system': system, 'rid': rid,
    })


@login_required
@require_POST
def records_delete(request, pk):
    journal = get_journal(request, pk, edit=True)
    if not journal.allow_record_delete:
        raise PermissionDenied(gettext('В этом журнале запрещено удалять записи.'))
    back = _next_url(request, reverse('journal_data', args=[pk]))
    ids = []
    for raw in request.POST.getlist('ids'):
        try:
            ids.append(parse_value(FieldType.UUID, raw))
        except ValueError:
            pass
    if not ids:
        messages.warning(request, gettext('Не выбрано ни одной записи.'))
        return redirect(back)
    try:
        ch.delete_rows(journal, ids)
    except ch.ClickHouseError as e:
        messages.error(request, gettext('Не удалось удалить: %(e)s') % {'e': e})
    else:
        messages.success(request, gettext('Удалено записей: %(value)s.') % {'value': len(ids)})
    return redirect(back)


# ---------------------------------------------------------------- импорт CSV

def _decode(raw, encoding):
    if encoding != 'auto':
        return raw.decode(encoding)
    try:
        return raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return raw.decode('cp1251')


@login_required
def journal_import(request, pk):
    journal = get_journal(request, pk, edit=True)
    if not journal.allow_csv_import:
        raise PermissionDenied(gettext('В этом журнале запрещён импорт из CSV.'))
    fields = list(journal.fields.all())
    columns = journal_columns(journal, fields)
    required = {f.name for f in fields if f.required}
    importable = [c for c in columns if c.name not in ('_id', '_updated_at')]
    errors, mapping, ignored = [], [], []

    if request.method == 'POST':
        form = ImportForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                text = _decode(form.cleaned_data['file'].read(), form.cleaned_data['encoding'])
            except (UnicodeDecodeError, LookupError):
                text = None
                errors.append(gettext('Не удалось прочитать файл в выбранной кодировке.'))
            if text is not None:
                delimiter = form.cleaned_data['delimiter']
                if delimiter == 'auto':
                    try:
                        delimiter = csv.Sniffer().sniff(text[:20000], delimiters=';,\t|').delimiter
                    except csv.Error:
                        delimiter = ';'
                reader = csv.reader(io.StringIO(text), delimiter=delimiter)
                header = next(reader, [])
                lookup = {}
                for c in importable:
                    lookup.setdefault(c.name.lower(), c)
                    lookup.setdefault(c.label.strip().lower(), c)
                for language, _ in settings.LANGUAGES:
                    if language != get_language():
                        with override(language):
                            for c in importable:
                                if c.system:
                                    lookup.setdefault(c.label.strip().lower(), c)
                used = set()
                for i, h in enumerate(header):
                    c = lookup.get(h.strip().lower())
                    if c and c.name not in used:
                        mapping.append((i, c))
                        used.add(c.name)
                    elif h.strip():
                        ignored.append(h.strip())
                missing = [f.label for f in fields if f.name in required and f.name not in used]
                if not mapping:
                    errors.append(gettext(
                        'В первой строке файла не найдено ни одного столбца журнала '
                        '(сопоставление идёт по имени столбца или его заголовку).'
                    ))
                elif missing:
                    errors.append(gettext('В файле нет обязательных столбцов: ') + ', '.join(missing))
                else:
                    rows = []
                    for lineno, rec in enumerate(reader, start=2):
                        if not any(cell.strip() for cell in rec):
                            continue
                        values, row_ok = [], True
                        for i, c in mapping:
                            raw = rec[i].strip() if i < len(rec) else ''
                            if not raw:
                                if c.name in required:
                                    errors.append(
                                        gettext('Строка %(lineno)s, «%(label)s»: обязательное поле не заполнено')
                                        % {'lineno': lineno, 'label': c.label}
                                    )
                                    row_ok = False
                                values.append(empty_value(c.type, c.nullable))
                                continue
                            try:
                                values.append(parse_value(c.type, raw, c.choices, strict=True))
                            except ValueError as e:
                                errors.append(
                                    gettext('Строка %(lineno)s, «%(label)s»: %(e)s')
                                    % {'lineno': lineno, 'label': c.label, 'e': e}
                                )
                                row_ok = False
                        if len(errors) >= IMPORT_MAX_ERRORS:
                            errors.append(gettext('… проверка остановлена, слишком много ошибок.'))
                            break
                        if row_ok:
                            rows.append(values)
                    names = [c.name for _, c in mapping]
                    if '_created_by' not in names:
                        names.append('_created_by')
                        rows = [r + [request.user.username] for r in rows]
                    if not errors and not rows:
                        errors.append(gettext('В файле нет строк с данными.'))
                    if not errors:
                        try:
                            for start in range(0, len(rows), IMPORT_CHUNK):
                                ch.insert(journal, rows[start:start + IMPORT_CHUNK], names)
                        except ch.ClickHouseError as e:
                            errors.append(gettext('Ошибка ClickHouse: %(e)s') % {'e': e})
                        else:
                            messages.success(request, gettext('Загружено записей: %(value)s.') % {'value': len(rows)} + (
                                gettext(' Пропущены столбцы: %(value)s.') % {'value': ", ".join(ignored)} if ignored else ''))
                            return redirect('journal_data', pk=pk)
    else:
        form = ImportForm()
    return render(request, 'journals/import.html', {
        'journal': journal, 'form': form, 'errors': errors, 'importable': importable,
        'required': required, 'ignored': ignored,
    })


# ---------------------------------------------------------------- сохранённые представления

@login_required
@require_POST
def view_save(request, pk):
    journal = get_journal(request, pk)
    kind = request.POST.get('kind', SavedView.Kind.RECORDS)
    if kind not in SavedView.Kind.values:
        raise Http404
    name = (request.POST.get('name') or '').strip()[:200]
    raw_query = (request.POST.get('query') or '').lstrip('?')
    if kind == SavedView.Kind.FILTERS:
        state = ViewState.from_params(QueryDict(raw_query), journal, journal_columns(journal))
        query = urlencode(_selection(state.params()))
        return_url = _next_url(request, reverse('journal_data', args=[pk]))
        if not (state.q or state.has_filter):
            messages.error(request, gettext('Добавьте условие фильтра или введите поисковый запрос.'))
            return redirect(return_url)
    else:
        query = _layout_params(raw_query).urlencode()
        return_url = _next_url(request, _view_url(pk, kind, query, _selection(QueryDict(raw_query))))
    if not name:
        messages.error(request, gettext('Укажите название представления.'))
        return redirect(return_url)
    shared = bool(request.POST.get('shared')) and can_edit(request.user, journal)
    SavedView.objects.update_or_create(journal=journal, user=request.user, name=name, kind=kind,
                                       defaults={'query': query, 'shared': shared})
    messages.success(request, gettext('Представление «%(name)s» сохранено.') % {'name': name})
    return redirect(return_url)


@login_required
@require_POST
def view_set_default(request, pk, vid):
    journal = get_journal(request, pk)
    view = get_object_or_404(_saved_views(request, journal), pk=vid, kind__in=SAVED_VIEW_ROUTES)
    selection = _selection(QueryDict(request.POST.get('selection') or ''))
    view_url = _view_url(pk, view.kind, view.query, selection)
    scope = {'journal': journal, 'user': request.user, 'kind': view.kind}
    if request.POST.get('clear'):
        DefaultSavedView.objects.filter(**scope, view=view).delete()
        return redirect(_next_url(request, view_url))

    DefaultSavedView.objects.update_or_create(**scope, defaults={'view': view})
    return redirect(view_url)


@login_required
@require_POST
def view_delete(request, pk, vid):
    journal = get_journal(request, pk)
    view = get_object_or_404(SavedView, pk=vid, journal=journal)
    if view.user_id != request.user.id and not is_admin(request.user):
        raise PermissionDenied
    view.delete()
    messages.success(request, gettext('Представление «%(name)s» удалено.') % {'name': view.name})
    return redirect(_next_url(request, reverse(SAVED_VIEW_ROUTES.get(view.kind, 'journal_data'), args=[pk])))
