"""Правила уведомлений и доставка новых событий из журналов."""
import logging
from uuid import UUID

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext, gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import ch
from .models import NotificationCursor, NotificationRule, NotificationUpdate
from .permissions import can_edit, get_journal, is_admin, visible_journals
from .query import MAX_CONDITIONS, MAX_DEPTH, QueryBuilder, ViewState, filter_client_config
from .schema import journal_columns

logger = logging.getLogger(__name__)
EVENT_LIMIT = 50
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
    shared = forms.BooleanField(label=gettext_lazy('Общее для всех пользователей с доступом к журналу'),
                                required=False)

    def __init__(self, *args, columns, allow_shared, **kwargs):
        super().__init__(*args, **kwargs)
        self.columns = columns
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


def _rule_form(request, journal, rule=None):
    columns = journal_columns(journal)
    allow_shared = can_edit(request.user, journal)
    if rule:
        initial = {'name': rule.name, 'search': rule.search, 'filter': rule.filter, 'shared': rule.shared}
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
                # Проверяем также выражения, которые разбирает только ClickHouse.
                where, params = _selection(columns, data['search'], data['filter'])
                ch.query(f'SELECT `_id` FROM {ch.table(journal)} {where} LIMIT 1', params)
                if not NotificationRule.objects.filter(journal=journal).exists():
                    ch.enable_notification_tracking(journal)
                data.update(_baseline(journal))
        except ch.ClickHouseError as exc:
            form.add_error(None, gettext('Ошибка ClickHouse: %(error)s') % {'error': exc})
        else:
            if rule is None:
                NotificationRule.objects.create(journal=journal, owner=request.user, **data)
            else:
                with transaction.atomic():
                    if reset:
                        data['revision'] = rule.revision + 1
                    updated = NotificationRule.objects.filter(pk=rule.pk, revision=rule.revision).update(**data)
                    if updated and reset:
                        NotificationCursor.objects.filter(rule=rule).delete()
                        NotificationUpdate.objects.filter(rule=rule).delete()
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


def _record_matches(journal, row_id, where, params):
    return bool(ch.query(
        f'SELECT 1 FROM {ch.table(journal)} {where} AND `_id` = {{record_id:UUID}} LIMIT 1',
        {**params, 'record_id': str(row_id)},
    ).result_rows)


def update_record(journal, row_id, columns, changes):
    candidates = []
    for rule in NotificationRule.objects.filter(journal=journal):
        try:
            where, params = _selection(columns, rule.search, rule.filter)
            if not _record_matches(journal, row_id, where, params):
                candidates.append((rule, where, params))
        except forms.ValidationError:
            continue
        except ch.ClickHouseError:
            logger.warning('Ошибка проверки уведомления %s перед изменением записи', rule.pk, exc_info=True)

    ch.update_row(journal, row_id, changes)

    matched = []
    for rule, where, params in candidates:
        try:
            if _record_matches(journal, row_id, where, params):
                matched.append(rule)
        except ch.ClickHouseError:
            logger.warning('Ошибка проверки уведомления %s после изменения записи', rule.pk, exc_info=True)

    if matched:
        current = NotificationRule.objects.in_bulk(rule.pk for rule in matched)
        updates = [
            NotificationUpdate(rule_id=rule.pk, revision=rule.revision, row_id=row_id)
            for rule in matched if rule.pk in current and current[rule.pk].revision == rule.revision
        ]
        try:
            NotificationUpdate.objects.bulk_create(updates)
        except IntegrityError:
            # Правило могло быть удалено одновременно с сохранением записи.
            live = NotificationRule.objects.in_bulk(update.rule_id for update in updates)
            NotificationUpdate.objects.bulk_create(update for update in updates if update.rule_id in live)


def _matches(rule, columns, second, row_id, cutoff):
    where, params = _selection(columns, rule.search, rule.filter)
    params.update(lower=second, upper=cutoff)
    extra = ''
    if rule.existing_ids:
        extra += ' AND `_id` NOT IN {existing:Array(UUID)}'
        params['existing'] = rule.existing_ids
    if row_id is not None:
        params['after'] = str(row_id)
    table = ch.table(rule.journal)

    def scan(column, condition=''):
        timestamp = ch.qi(column)
        bounds = f'{timestamp} >= toDateTime({{lower:UInt32}}) AND {timestamp} < toDateTime({{upper:UInt32}})'
        if row_id is not None:
            bounds += f' AND ({timestamp}, `_id`) > (toDateTime({{lower:UInt32}}), {{after:UUID}})'
        return (f'SELECT `_id`, {timestamp} AS `_arrival` FROM {table} '
                f'{where} AND {bounds}{condition}{extra} '
                f'ORDER BY {timestamp}, `_id` LIMIT {EVENT_LIMIT}')

    regular = scan('_created_at', ' AND `_received_at` IS NULL')
    imported = scan('_received_at')
    return ch.query(
        f'SELECT `_id`, toUnixTimestamp(`_arrival`) FROM (({regular}) UNION ALL ({imported})) '
        f'ORDER BY `_arrival`, `_id` LIMIT {EVENT_LIMIT}', params,
    ).result_rows


def _creation_batch(rule, updates, second, row_id, cutoff):
    if cutoff is None or cutoff <= second:
        return second, row_id, 0
    try:
        rows = _matches(rule, journal_columns(rule.journal), second, row_id, cutoff)
    except forms.ValidationError:
        # После изменения схемы журнала правило может потребовать правки.
        return second, row_id, 0
    except ch.ClickHouseError:
        logger.warning('Ошибка проверки уведомления %s в ClickHouse', rule.pk, exc_info=True)
        return second, row_id, 0
    if not rows and cutoff - second < 60:
        return second, row_id, 0
    ids = {UUID(str(record_id)) for record_id, _ in rows}
    # Запись могла попасть под фильтр в результате правки до первой проверки вставок.
    # В этом случае её доставит очередь изменений.
    edited = set(updates.filter(row_id__in=ids).values_list('row_id', flat=True))
    count = len(ids - edited)
    if len(rows) == EVENT_LIMIT:
        last_id, last_second = rows[-1]
        return last_second, UUID(str(last_id)), count
    return cutoff, None, count


def _event(rule, count, kind):
    journal_url = reverse('journal_data', args=[rule.journal_id])
    query = ViewState(q=rule.search, filter=rule.filter).querystring(sort='-_created_at', per='')
    return {
        'rule': rule.name,
        'journal': rule.journal.name,
        'count': count,
        'kind': kind,
        'url': f'{journal_url}?{query}',
    }


@never_cache
@login_required
@require_POST
def notification_poll(request):
    rules = list(_rules(request.user).select_related('journal').prefetch_related('journal__fields'))
    if not rules:
        return JsonResponse({'events': []})
    try:
        cutoff = ch.query('SELECT toUnixTimestamp(now())').result_rows[0][0] - INSERT_GRACE_SECONDS
    except ch.ClickHouseError:
        cutoff = None
    cursors = NotificationCursor.objects.filter(user=request.user)
    events = []
    for rule in rules:
        revisions = cursors.filter(rule=rule, revision=rule.revision)
        cursor = revisions.first()
        second, row_id = (cursor.second, cursor.row_id) if cursor else (rule.start_second, None)
        last_update_id = cursor.last_update_id if cursor else 0
        updates = NotificationUpdate.objects.filter(rule=rule, revision=rule.revision)
        new_second, new_row_id, created_count = _creation_batch(rule, updates, second, row_id, cutoff)
        edit_ids = list(updates.filter(id__gt=last_update_id).order_by('id').values_list('id', flat=True)[:EVENT_LIMIT])
        if not edit_ids and (new_second, new_row_id) == (second, row_id):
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
        claimed = cursor and revisions.filter(
            pk=cursor.pk, second=second, row_id=row_id, last_update_id=last_update_id, rule__in=current_rule,
        ).update(second=new_second, row_id=new_row_id, last_update_id=edit_ids[-1] if edit_ids else last_update_id)
        if claimed:
            if created_count:
                events.append(_event(rule, created_count, 'created'))
            if edit_ids:
                events.append(_event(rule, len(edit_ids), 'updated'))
    return JsonResponse({'events': events}, status=503 if cutoff is None and not events else 200)
