"""Правила уведомлений и доставка новых событий из журналов."""
import logging
from datetime import date, datetime
from itertools import islice
from uuid import UUID

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.db.models.functions import Now
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import ch
from .models import FieldType, NotificationCursor, NotificationMatch, NotificationNotice, NotificationRule, NotificationUpdate
from .permissions import can_edit, get_journal, is_admin, visible_journals
from .query import MAX_CONDITIONS, MAX_DEPTH, QueryBuilder, ViewState, filter_client_config
from .schema import journal_columns, normalize_ch_value

logger = logging.getLogger(__name__)
EVENT_LIMIT = 50
OBSERVATION_LIMIT = 1000
# Читаем завершившиеся секунды с запасом на публикацию записей в ClickHouse.
INSERT_GRACE_SECONDS = 5


def _count_conditions(node, columns, depth=0):
    if not isinstance(node, dict) or depth > MAX_DEPTH:
        raise ValueError
    if 'items' in node:
        items = node['items']
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_CONDITIONS:
            raise ValueError
        count = sum(_count_conditions(item, columns, depth + 1) for item in items)
        if count > MAX_CONDITIONS:
            raise ValueError
        return count
    column, operator = node.get('col'), node.get('op')
    if not isinstance(column, str) or column not in columns or not isinstance(operator, str):
        raise ValueError
    return 1


def _selection(columns, search, tree):
    qb = QueryBuilder(columns)
    try:
        if tree is not None:
            _count_conditions(tree, qb.colmap)
        where = qb.where(ViewState(q=search, filter=tree))
    except (ValueError, TypeError, ArithmeticError):
        raise forms.ValidationError(gettext('Проверьте условия фильтра и доступность его полей.')) from None
    if qb.errors:
        raise forms.ValidationError(qb.errors)
    if not where:
        raise forms.ValidationError(gettext('Добавьте условие фильтра или поисковый запрос.'))
    return where, qb.params


class NotificationForm(forms.Form):
    name = forms.CharField(label=gettext_lazy('Название'), max_length=200)
    search = forms.CharField(label=gettext_lazy('Поиск по журналу'), max_length=500, required=False)
    filter = forms.JSONField(required=False, widget=forms.HiddenInput)
    detail_columns = forms.MultipleChoiceField(label=gettext_lazy('Колонки в уведомлении'), required=False,
                                               widget=forms.CheckboxSelectMultiple)
    shared = forms.BooleanField(label=gettext_lazy('Общее для всех пользователей с доступом к журналу'),
                                required=False)

    def __init__(self, *args, columns, allow_shared, **kwargs):
        super().__init__(*args, **kwargs)
        self.columns = columns
        self.fields['detail_columns'].choices = [(column.name, column.label) for column in columns]
        self.allow_shared = allow_shared
        if not allow_shared:
            del self.fields['shared']

    def clean(self):
        data = super().clean()
        if not self.allow_shared and self.data.get('shared'):
            raise PermissionDenied
        if not self.errors:
            _selection(self.columns, data['search'], data['filter'])
        return data

    def clean_detail_columns(self):
        chosen = set(self.cleaned_data['detail_columns'])
        return [column.name for column in self.columns if column.name in chosen]


def _rules(user):
    return NotificationRule.objects.filter(
        journal__in=visible_journals(user),
    ).filter(Q(owner=user) | Q(shared=True))


def _can_manage(user, rule):
    if not rule.shared:
        return rule.owner_id == user.pk
    return is_admin(user) or (rule.owner_id == user.pk and can_edit(user, rule.journal))


def _baseline(journal):
    # Сохраняем ID уже видимых записей той же секунды, включая возможные будущие даты.
    second, ids = ch.query(
        f'SELECT toUnixTimestamp(now()), groupUniqArray(toString(`_id`)) '
        f'FROM {ch.table(journal)} WHERE ifNull(`_received_at`, `_created_at`) >= now()'
    ).result_rows[0]
    return {'start_second': second, 'existing_ids': ids}


def _matching_ids(journal, where, params):
    return ch.query(f'SELECT `_id` FROM {ch.table(journal)} {where}', params).result_rows


def _save_matches(rule, row_ids):
    matches = (NotificationMatch(rule=rule, row_id=row_id) for row_id in row_ids)
    while batch := list(islice(matches, OBSERVATION_LIMIT)):
        NotificationMatch.objects.bulk_create(batch, ignore_conflicts=True)


def _rule_form(request, journal, rule=None):
    columns = journal_columns(journal)
    allow_shared = can_edit(request.user, journal)
    if rule:
        initial = {'name': rule.name, 'search': rule.search, 'filter': rule.filter,
                   'shared': rule.shared, 'detail_columns': rule.detail_columns}
    else:
        state = ViewState.from_params(request.GET, journal, columns)
        initial = {'search': state.q, 'filter': state.filter}
    form = NotificationForm(request.POST if request.method == 'POST' else None,
                            initial=initial, columns=columns, allow_shared=allow_shared)
    if request.method == 'POST' and form.is_valid():
        data = {**form.cleaned_data, 'shared': form.cleaned_data.get('shared', False)}
        reset = not rule or any(data[key] != initial[key] for key in ('search', 'filter', 'shared'))
        try:
            if reset:
                where, params = _selection(columns, data['search'], data['filter'])
                if not NotificationRule.objects.filter(journal=journal).exists():
                    ch.enable_notification_tracking(journal)
                data.update(_baseline(journal))
                snapshot = _matching_ids(journal, where, params)
                data.update(observed_second=data['start_second'], observed_row_id=None)
        except ch.ClickHouseError as exc:
            form.add_error(None, gettext('Ошибка ClickHouse: %(error)s') % {'error': exc})
        else:
            if rule is None:
                with transaction.atomic():
                    rule = NotificationRule.objects.create(journal=journal, owner=request.user, **data)
                    _save_matches(rule, (row[0] for row in snapshot))
            else:
                with transaction.atomic():
                    if reset:
                        data['revision'] = rule.revision + 1
                    updated = NotificationRule.objects.filter(pk=rule.pk, revision=rule.revision).update(**data)
                    if updated and reset:
                        NotificationCursor.objects.filter(rule=rule).delete()
                        NotificationUpdate.objects.filter(rule=rule).delete()
                        NotificationMatch.objects.filter(rule=rule).delete()
                        _save_matches(rule, (row[0] for row in snapshot))
                if not updated:
                    messages.error(request, gettext('Уведомление уже было изменено или удалено.'))
                    return redirect('notification_list')
            messages.success(request, gettext('Уведомление сохранено.'))
            return redirect('notification_list')

    try:
        tree = form.fields['filter'].to_python(form['filter'].value())
    except forms.ValidationError:
        tree = initial['filter']
    return render(request, 'journals/notification_form.html', {
        'journal': journal,
        'rule': rule,
        'form': form,
        'filter_client': {
            **filter_client_config(columns, reverse('journal_values', args=[journal.pk])),
            'filter': tree,
            'emptyText': gettext('Добавьте условие или заполните поиск по журналу.'),
        },
    })


@login_required
@require_GET
def notification_list(request):
    rules = list(_rules(request.user).select_related('journal'))
    for rule in rules:
        rule.can_manage = _can_manage(request.user, rule)
        rule.query = ViewState(q=rule.search, filter=rule.filter).querystring(sort='', per='')
    return render(request, 'journals/notification_list.html', {'rules': rules})


@login_required
@require_http_methods(['GET', 'POST'])
def notification_create(request, pk):
    return _rule_form(request, get_journal(request, pk))


@login_required
@require_http_methods(['GET', 'POST'])
def notification_edit(request, pk):
    rule = get_object_or_404(_rules(request.user).select_related('journal'), pk=pk)
    if not _can_manage(request.user, rule):
        raise PermissionDenied
    return _rule_form(request, rule.journal, rule)


@login_required
@require_POST
def notification_delete(request, pk):
    rule = get_object_or_404(_rules(request.user).select_related('journal'), pk=pk)
    if not _can_manage(request.user, rule):
        raise PermissionDenied
    rule.delete()
    messages.success(request, gettext('Уведомление удалено.'))
    return redirect('notification_list')


def _detail_columns(rule, columns):
    by_name = {column.name: column for column in columns}
    return [by_name[name] for name in rule.detail_columns if name in by_name]


def _detail_value(column, value):
    if value is None or value == '':
        return None
    if column.type == FieldType.BOOL:
        return bool(value)
    if isinstance(value, datetime):
        return normalize_ch_value(value).strftime('%d.%m.%Y %H:%M:%S')
    if isinstance(value, date):
        return value.strftime('%d.%m.%Y')
    text = str(value)
    return text if len(text) <= 2000 else text[:1999] + '…'


def _details(columns, values):
    return [{'name': column.name, 'label': str(column.label), 'value': _detail_value(column, value)}
            for column, value in zip(columns, values)]


def _detail_projection(columns, *, empty=False):
    return ''.join(f', {"NULL" if empty else ch.qi(column.name)} AS `_notice_value_{index}`'
                   for index, column in enumerate(columns))


def _detail_select(columns):
    return ''.join(f', `_notice_value_{index}`' for index in range(len(columns)))


def _matching_record(journal, row_id, where, params, columns=()):
    select = ', '.join(ch.qi(column.name) for column in columns) or '1'
    rows = ch.query(
        f'SELECT {select} FROM {ch.table(journal)} {where} AND `_id` = {{record_id:UUID}} LIMIT 1',
        {**params, 'record_id': str(row_id)},
    ).result_rows
    return rows[0] if rows else None


def update_record(journal, row_id, columns, changes):
    checks = []
    for rule in NotificationRule.objects.filter(journal=journal):
        try:
            where, params = _selection(columns, rule.search, rule.filter)
            before = _matching_record(journal, row_id, where, params) is not None
            checks.append((rule, where, params, before))
        except forms.ValidationError:
            continue
        except ch.ClickHouseError:
            logger.warning('Ошибка проверки уведомления %s перед изменением записи', rule.pk, exc_info=True)

    ch.update_row(journal, row_id, changes)

    results = []
    for rule, where, params, before in checks:
        try:
            detail_columns = _detail_columns(rule, columns) if not before else []
            record = _matching_record(journal, row_id, where, params, detail_columns)
            results.append((rule, before, record is not None, _details(detail_columns, record or ())))
        except ch.ClickHouseError:
            logger.warning('Ошибка проверки уведомления %s после изменения записи', rule.pk, exc_info=True)

    if results:
        with transaction.atomic():
            for rule, before, after, details in results:
                # Не даём параллельному опросу применить снимок, сделанный до сохранения.
                current = NotificationRule.objects.filter(pk=rule.pk, revision=rule.revision)
                if not current.update(observation_version=F('observation_version') + 1):
                    continue
                if after:
                    _save_matches(rule, [row_id])
                    if not before:
                        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=row_id,
                                                          details=details)
                else:
                    NotificationMatch.objects.filter(rule=rule, row_id=row_id).delete()


def _observed_rows(rule, where, params, cutoff, detail_columns):
    params.update(lower=rule.observed_second, upper=cutoff)
    if rule.observed_row_id is not None:
        params['after'] = str(rule.observed_row_id)
    predicate = where.removeprefix('WHERE ')
    table = ch.table(rule.journal)

    def scan(column, condition, edited):
        timestamp = ch.qi(column)
        bounds = f'{timestamp} >= toDateTime({{lower:UInt32}}) AND {timestamp} < toDateTime({{upper:UInt32}})'
        if rule.observed_row_id is not None:
            bounds += f' AND ({timestamp}, `_id`) > (toDateTime({{lower:UInt32}}), {{after:UUID}})'
        return (f'SELECT `_id`, {timestamp} AS `_observation_time`, {edited} AS edited, '
                f'ifNull(({predicate}), 0) AS matched{_detail_projection(detail_columns, empty=not edited)} FROM {table} '
                f'WHERE {bounds} AND {condition} ORDER BY {timestamp}, `_id` LIMIT {OBSERVATION_LIMIT}')

    regular = scan('_created_at', '`_received_at` IS NULL AND ifNull(`_updated_at` < `_created_at`, 1)', 0)
    imported = scan('_received_at', 'ifNull(`_updated_at` < `_received_at`, 1)', 0)
    edited = scan('_updated_at', '`_updated_at` >= ifNull(`_received_at`, `_created_at`)', 1)
    return ch.query(
        f'SELECT `_id`, toUnixTimestamp(`_observation_time`), matched, edited{_detail_select(detail_columns)} '
        f'FROM (({regular}) UNION ALL ({imported}) UNION ALL ({edited})) '
        f'ORDER BY `_observation_time`, `_id` LIMIT {OBSERVATION_LIMIT}', params,
    ).result_rows


def _observe_changes(rule, columns, cutoff, detail_columns):
    if cutoff is None or (rule.observed_second is not None and cutoff <= rule.observed_second):
        return
    current = NotificationRule.objects.filter(pk=rule.pk, revision=rule.revision,
                                              observation_version=rule.observation_version)
    try:
        where, params = _selection(columns, rule.search, rule.filter)
        if rule.observed_second is None:
            ch.enable_notification_tracking(rule.journal)
            snapshot = _matching_ids(rule.journal, where, params)
            with transaction.atomic():
                if current.update(observed_second=cutoff, observation_version=F('observation_version') + 1):
                    _save_matches(rule, (row[0] for row in snapshot))
            return
        rows = _observed_rows(rule, where, params, cutoff, detail_columns)
    except forms.ValidationError:
        return
    except ch.ClickHouseError:
        logger.warning('Ошибка проверки изменений журнала для уведомления %s', rule.pk, exc_info=True)
        return

    if not rows and cutoff - rule.observed_second < 60:
        return
    if len(rows) == OBSERVATION_LIMIT:
        last_id, last_second = rows[-1][:2]
    else:
        last_id, last_second = None, cutoff
    with transaction.atomic():
        if not current.update(observed_second=last_second, observed_row_id=last_id,
                              observation_version=F('observation_version') + 1):
            return
        matches = NotificationMatch.objects.filter(rule=rule)
        matching = {row_id for row_id, _, matched, *_ in rows if matched}
        edited = [row for row in rows if row[2] and row[3]]
        left = [row_id for row_id, _, matched, *_ in rows if not matched]
        already_matching = set(matches.filter(row_id__in=[row[0] for row in edited]).values_list('row_id', flat=True))
        matches.filter(row_id__in=left).delete()
        _save_matches(rule, matching)
        NotificationUpdate.objects.bulk_create(
            NotificationUpdate(rule=rule, revision=rule.revision, row_id=row_id,
                               details=_details(detail_columns, values))
            for row_id, _, _, _, *values in edited if row_id not in already_matching
        )


def _pending_mutations(rules, cutoff):
    tables = sorted({rule.journal.table_name for rule in rules
                     if rule.observed_second is not None and rule.observed_second < cutoff})
    if not tables:
        return {}
    try:
        rows = ch.query(
            'SELECT table, min(toUnixTimestamp(create_time)) FROM system.mutations '
            'WHERE database = {database:String} AND table IN {tables:Array(String)} AND NOT is_done '
            'GROUP BY table',
            {'database': settings.CLICKHOUSE['DATABASE'], 'tables': tables},
        ).result_rows
    except ch.ClickHouseError:
        return {}
    return dict(rows)


def _matches(rule, columns, second, row_id, cutoff, detail_columns):
    where, params = _selection(columns, rule.search, rule.filter)
    params.update(lower=second, upper=cutoff)
    extra = ''
    if rule.existing_ids:
        extra += ' AND `_id` NOT IN {existing:Array(UUID)}'
        params['existing'] = rule.existing_ids
    if row_id is not None:
        params['after'] = str(row_id)
    table = ch.table(rule.journal)
    projection = _detail_projection(detail_columns)

    def scan(column, condition=''):
        timestamp = ch.qi(column)
        bounds = f'{timestamp} >= toDateTime({{lower:UInt32}}) AND {timestamp} < toDateTime({{upper:UInt32}})'
        if row_id is not None:
            bounds += f' AND ({timestamp}, `_id`) > (toDateTime({{lower:UInt32}}), {{after:UUID}})'
        return (f'SELECT `_id`, {timestamp} AS `_arrival`{projection} FROM {table} '
                f'{where} AND {bounds}{condition}{extra} '
                f'ORDER BY {timestamp}, `_id` LIMIT {EVENT_LIMIT}')

    regular = scan('_created_at', ' AND `_received_at` IS NULL')
    imported = scan('_received_at')
    return ch.query(
        f'SELECT `_id`, toUnixTimestamp(`_arrival`){_detail_select(detail_columns)} '
        f'FROM (({regular}) UNION ALL ({imported})) '
        f'ORDER BY `_arrival`, `_id` LIMIT {EVENT_LIMIT}', params,
    ).result_rows


def _creation_batch(rule, columns, updates, second, row_id, cutoff, detail_columns):
    if cutoff is None or cutoff <= second:
        return second, row_id, 0, []
    try:
        rows = _matches(rule, columns, second, row_id, cutoff, detail_columns)
    except forms.ValidationError:
        # После изменения схемы журнала правило может потребовать правки.
        return second, row_id, 0, []
    except ch.ClickHouseError:
        logger.warning('Ошибка проверки уведомления %s в ClickHouse', rule.pk, exc_info=True)
        return second, row_id, 0, []
    if not rows and cutoff - second < 60:
        return second, row_id, 0, []
    records = {UUID(str(record_id)): values for record_id, _, *values in rows}
    # Запись могла попасть под фильтр в результате правки до первой проверки вставок.
    # В этом случае её доставит очередь изменений.
    for edited_id in updates.filter(row_id__in=records).values_list('row_id', flat=True).distinct():
        records.pop(edited_id, None)
    details = _details(detail_columns, records[next(reversed(records))]) if records else []
    if len(rows) == EVENT_LIMIT:
        last_id, last_second = rows[-1][:2]
        return last_second, UUID(str(last_id)), len(records), details
    return cutoff, None, len(records), details


def _event(rule, count, kind, details):
    journal_url = reverse('journal_data', args=[rule.journal_id])
    query = ViewState(q=rule.search, filter=rule.filter).querystring(sort='-_created_at', per='')
    return {
        'rule': rule.name,
        'journal': rule.journal.name,
        'count': count,
        'kind': kind,
        'url': f'{journal_url}?{query}',
        'details': [detail for detail in details if detail['name'] in rule.detail_columns],
    }


def _notices(user):
    return NotificationNotice.objects.filter(user=user, rule__in=_rules(user))


def active_notifications(user):
    notices = _notices(user).filter(total__gt=F('dismissed')).select_related(
        'rule__journal',
    ).order_by('-updated_at', '-pk')
    return [
        {
            **_event(notice.rule, notice.total - notice.dismissed, notice.kind, notice.details),
            'id': notice.pk,
            'total': notice.total,
            'dismiss_url': reverse('notification_dismiss', args=[notice.pk]),
        }
        for notice in notices
    ]


def _add_notice(user, rule, kind, count, details):
    notice, created = NotificationNotice.objects.get_or_create(
        user=user, rule=rule, kind=kind, defaults={'total': count, 'details': details},
    )
    if not created:
        NotificationNotice.objects.filter(pk=notice.pk).update(total=F('total') + count, details=details,
                                                               updated_at=Now())


@never_cache
@login_required
@require_POST
def notification_dismiss(request, pk):
    try:
        total = forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(request.POST.get('total'))
    except forms.ValidationError:
        return HttpResponseBadRequest()
    # Закрываем только события, показанные в момент нажатия. Более свежие остаются видимыми.
    _notices(request.user).filter(pk=pk, total__gte=total, dismissed__lt=total).update(dismissed=total)
    return HttpResponse(status=204)


@never_cache
@login_required
@require_POST
def notification_dismiss_all(request):
    notices = _notices(request.user)
    with transaction.atomic():
        notices.filter(total__gt=F('dismissed')).update(dismissed=F('total'))
        dismissed = list(notices.values_list('pk', 'dismissed'))
    return JsonResponse({'dismissed': dismissed})


@never_cache
@login_required
@require_http_methods(['GET', 'POST'])
def notification_poll(request):
    if request.method == 'GET':
        return JsonResponse({'active': active_notifications(request.user)})
    rules = list(_rules(request.user).select_related('journal').prefetch_related('journal__fields'))
    if not rules:
        return JsonResponse({'events': [], 'active': []})
    try:
        cutoff = ch.query('SELECT toUnixTimestamp(now())').result_rows[0][0] - INSERT_GRACE_SECONDS
    except ch.ClickHouseError:
        cutoff = None
    pending = _pending_mutations(rules, cutoff) if cutoff is not None else {}
    cursors = NotificationCursor.objects.filter(user=request.user)
    events = []
    for rule in rules:
        columns = journal_columns(rule.journal)
        detail_columns = _detail_columns(rule, columns)
        observation_cutoff = cutoff
        if rule.journal.table_name in pending:
            # Мутация может опубликовать _updated_at через несколько секунд после запуска.
            observation_cutoff = min(cutoff, pending[rule.journal.table_name])
        _observe_changes(rule, columns, observation_cutoff, detail_columns)
        revisions = cursors.filter(rule=rule, revision=rule.revision)
        cursor = revisions.first()
        second, row_id = (cursor.second, cursor.row_id) if cursor else (rule.start_second, None)
        last_update_id = cursor.last_update_id if cursor else 0
        updates = NotificationUpdate.objects.filter(rule=rule, revision=rule.revision)
        new_second, new_row_id, created_count, created_details = _creation_batch(
            rule, columns, updates, second, row_id, cutoff, detail_columns,
        )
        edits = list(updates.filter(id__gt=last_update_id).order_by('id').values_list('id', 'details')[:EVENT_LIMIT])
        if not edits and (new_second, new_row_id) == (second, row_id):
            continue
        # Условное обновление не даёт двум вкладкам показать одну и ту же порцию событий.
        current_rule = _rules(request.user).filter(pk=rule.pk, revision=rule.revision)
        if cursor is None and current_rule.exists():
            try:
                cursor, _ = cursors.get_or_create(rule=rule, revision=rule.revision, user=request.user,
                                                 defaults={'second': second})
            except IntegrityError:
                if current_rule.exists():
                    raise
        if cursor:
            with transaction.atomic():
                claimed = revisions.filter(
                    pk=cursor.pk, second=second, row_id=row_id, last_update_id=last_update_id, rule__in=current_rule,
                ).update(second=new_second, row_id=new_row_id, last_update_id=edits[-1][0] if edits else last_update_id)
                if claimed:
                    if created_count:
                        kind = NotificationNotice.Kind.CREATED
                        _add_notice(request.user, rule, kind, created_count, created_details)
                        events.append(_event(rule, created_count, kind, created_details))
                    if edits:
                        kind = NotificationNotice.Kind.UPDATED
                        details = edits[-1][1]
                        _add_notice(request.user, rule, kind, len(edits), details)
                        events.append(_event(rule, len(edits), kind, details))
    return JsonResponse({'events': events, 'active': active_notifications(request.user)},
                        status=503 if cutoff is None and not events else 200)
