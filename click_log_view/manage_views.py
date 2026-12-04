"""Администрирование журналов: настройки, столбцы и типы данных, права доступа."""
import copy

from django.contrib import messages
from django.utils.translation import gettext, gettext_lazy
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Max
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import ch
from .forms import FieldForm, JournalForm
from .models import Field, FieldType, Journal, JournalAccess
from .permissions import admin_required

User = get_user_model()


@admin_required
def journal_list(request):
    journals = list(Journal.objects.annotate(n_fields=Count('fields', distinct=True),
                                             n_access=Count('access', distinct=True)))
    stats = ch.table_stats()
    for j in journals:
        j.rows, j.bytes = stats.get(j.table_name, (None, None))
    return render(request, 'journals/manage/list.html', {'journals': journals})


def _access_rows(journal):
    """Строки матрицы доступа: (пользователь, текущий уровень) — для всех не-администраторов."""
    current = dict(JournalAccess.objects.filter(journal=journal).values_list('user_id', 'level')) if journal.pk else {}
    users = User.objects.filter(is_superuser=False).order_by('-is_active', 'username')
    return [(u, current.get(u.pk, '')) for u in users]


def _save_access(request, journal):
    for user in User.objects.filter(is_superuser=False):
        level = request.POST.get(f'access_{user.pk}', '')
        if level in (JournalAccess.VIEW, JournalAccess.EDIT):
            JournalAccess.objects.update_or_create(journal=journal, user=user, defaults={'level': level})
        else:
            JournalAccess.objects.filter(journal=journal, user=user).delete()


@admin_required
def journal_create(request):
    journal = Journal()
    if request.method == 'POST':
        form = JournalForm(request.POST, instance=journal)
        if form.is_valid():
            journal = form.save(commit=False)
            journal.created_by = request.user
            try:
                if journal.table_name in ch.table_stats():
                    raise ch.ClickHouseError(gettext('таблица %(table_name)s уже существует в ClickHouse') % {'table_name': journal.table_name})
                ch.create_table(journal)
            except ch.ClickHouseError as e:
                form.add_error(None, gettext('Не удалось создать таблицу: %(e)s') % {'e': e})
            else:
                with transaction.atomic():
                    journal.save()
                    _save_access(request, journal)
                messages.success(request, gettext('Журнал «%(journal)s» создан. Теперь добавьте столбцы.') % {'journal': journal})
                return redirect('manage_fields', pk=journal.pk)
    else:
        form = JournalForm(instance=journal)
    return render(request, 'journals/manage/journal_form.html', {
        'form': form, 'journal': None, 'access_rows': _access_rows(journal), 'levels': JournalAccess.LEVELS,
    })


@admin_required
def journal_edit(request, pk):
    journal = get_object_or_404(Journal, pk=pk)
    old_table = journal.table_name
    if request.method == 'POST':
        form = JournalForm(request.POST, instance=journal)
        if form.is_valid():
            journal = form.save(commit=False)
            try:
                if journal.table_name != old_table:
                    ch.rename_table(old_table, journal)
            except ch.ClickHouseError as e:
                form.add_error('table_name', gettext('Не удалось переименовать таблицу: %(e)s') % {'e': e})
            else:
                with transaction.atomic():
                    journal.save()
                    _save_access(request, journal)
                messages.success(request, gettext('Настройки журнала сохранены.'))
                return redirect('manage_journal_edit', pk=pk)
    else:
        form = JournalForm(instance=journal)
    return render(request, 'journals/manage/journal_form.html', {
        'form': form, 'journal': journal, 'access_rows': _access_rows(journal), 'levels': JournalAccess.LEVELS,
    })


@admin_required
def journal_delete(request, pk):
    journal = get_object_or_404(Journal, pk=pk)
    error = None
    if request.method == 'POST':
        if request.POST.get('confirm', '').strip() != journal.table_name:
            error = gettext('Имя таблицы введено неверно.')
        else:
            try:
                ch.drop_table(journal)
            except ch.ClickHouseError as e:
                error = gettext('Не удалось удалить таблицу: %(e)s') % {'e': e}
            else:
                journal.delete()
                messages.success(request, gettext('Журнал «%(journal)s» и все его данные удалены.') % {'journal': journal})
                return redirect('manage_journals')
    return render(request, 'confirm_delete.html', {
        'title': gettext('Удаление журнала «%(journal)s»') % {'journal': journal},
        'text': gettext(
            'Будут безвозвратно удалены журнал, его таблица в ClickHouse со всеми данными, '
            'сохранённые представления и права доступа.'
        ),
        'confirm_word': journal.table_name,
        'error': error,
        'cancel_url': 'manage_journal_edit', 'cancel_pk': journal.pk,
    })


# ---------------------------------------------------------------- столбцы

@admin_required
def fields_list(request, pk):
    journal = get_object_or_404(Journal, pk=pk)
    fields = list(journal.fields.all())
    if request.method == 'POST':
        # изменение порядка: move=<id>:up|down или order=<id>,<id>,...
        order = [f.pk for f in fields]
        if request.POST.get('order'):
            ids = [int(x) for x in request.POST['order'].split(',') if x.isdigit()]
            order = [i for i in ids if i in order] + [i for i in order if i not in ids]
        elif request.POST.get('move'):
            fid, _, direction = request.POST['move'].partition(':')
            if fid.isdigit() and int(fid) in order:
                i = order.index(int(fid))
                j = i - 1 if direction == 'up' else i + 1
                if 0 <= j < len(order):
                    order[i], order[j] = order[j], order[i]
        with transaction.atomic():
            for pos, fid in enumerate(order):
                Field.objects.filter(pk=fid).update(position=pos)
        return redirect('manage_fields', pk=pk)
    return render(request, 'journals/manage/fields.html', {'journal': journal, 'fields': fields})


def _sync_default_sort(journal, old_name, new_name=None):
    desc = journal.default_sort.startswith('-')
    if journal.default_sort.lstrip('-') == old_name:
        journal.default_sort = (('-' if desc else '') + new_name) if new_name else '-_created_at'
        journal.save(update_fields=['default_sort'])


@admin_required
def field_create(request, pk):
    journal = get_object_or_404(Journal, pk=pk)
    if request.method == 'POST':
        form = FieldForm(request.POST, journal=journal)
        if form.is_valid():
            field = form.save(commit=False)
            field.journal = journal
            field.position = (journal.fields.aggregate(m=Max('position'))['m'] or 0) + 1
            try:
                ch.add_column(journal, field)
            except ch.ClickHouseError as e:
                form.add_error(None, gettext('Ошибка ClickHouse: %(e)s') % {'e': e})
            else:
                field.save()
                messages.success(request, gettext('Столбец «%(label)s» добавлен.') % {'label': field.label})
                if 'add_another' in request.POST:
                    return redirect('manage_field_create', pk=pk)
                return redirect('manage_fields', pk=pk)
    else:
        form = FieldForm(journal=journal)
    return render(request, 'journals/manage/field_form.html', {
        'journal': journal, 'form': form, 'field': None, 'type_hints': TYPE_HINTS,
    })


@admin_required
def field_edit(request, pk, fid):
    journal = get_object_or_404(Journal, pk=pk)
    field = get_object_or_404(Field, pk=fid, journal=journal)
    old = copy.copy(field)
    if request.method == 'POST':
        form = FieldForm(request.POST, instance=field, journal=journal)
        if form.is_valid():
            new = form.save(commit=False)
            try:
                ch.alter_column(journal, old, new)
            except ch.ClickHouseError as e:
                form.add_error(None, gettext('ClickHouse не смог изменить столбец: %(e)s') % {'e': e})
            else:
                new.save()
                if old.name != new.name:
                    _sync_default_sort(journal, old.name, new.name)
                messages.success(request, gettext('Столбец «%(label)s» сохранён.') % {'label': new.label})
                return redirect('manage_fields', pk=pk)
    else:
        form = FieldForm(instance=field, journal=journal)
    return render(request, 'journals/manage/field_form.html', {
        'journal': journal, 'form': form, 'field': old, 'type_hints': TYPE_HINTS,
    })


@admin_required
def field_delete(request, pk, fid):
    journal = get_object_or_404(Journal, pk=pk)
    field = get_object_or_404(Field, pk=fid, journal=journal)
    error = None
    if request.method == 'POST':
        try:
            ch.drop_column(journal, field)
        except ch.ClickHouseError as e:
            error = gettext('Не удалось удалить столбец: %(e)s') % {'e': e}
        else:
            field.delete()
            _sync_default_sort(journal, field.name)
            messages.success(request, gettext('Столбец «%(label)s» удалён.') % {'label': field.label})
            return redirect('manage_fields', pk=pk)
    return render(request, 'confirm_delete.html', {
        'title': gettext('Удаление столбца «%(label)s»') % {'label': field.label},
        'text': gettext('Столбец %(name)s и все его значения в журнале «%(journal)s» будут удалены безвозвратно.') % {'name': field.name, 'journal': journal},
        'error': error,
        'cancel_url': 'manage_fields', 'cancel_pk': journal.pk,
    })


TYPE_HINTS = {
    FieldType.STRING: gettext_lazy('Короткий текст: имя, код, статус. Поиск по подстроке.'),
    FieldType.TEXT: gettext_lazy('Длинный текст, сообщение, стек ошибки.'),
    FieldType.INT: gettext_lazy('Целое со знаком (Int64): количество, код ответа, размер.'),
    FieldType.FLOAT: gettext_lazy('Дробное (Float64): длительность, координаты, метрики.'),
    FieldType.DECIMAL: gettext_lazy('Точное число с 2 знаками (Decimal(18,2)): суммы, цены.'),
    FieldType.BOOL: gettext_lazy('Логическое значение: Да / Нет.'),
    FieldType.DATE: gettext_lazy('Дата без времени (Date32).'),
    FieldType.DATETIME: gettext_lazy('Дата и время с точностью до секунды (DateTime).'),
    FieldType.CHOICE: gettext_lazy('Значение из заданного списка (LowCardinality). Удобно для уровней, статусов, категорий.'),
    FieldType.EMAIL: gettext_lazy('Строка с проверкой формата e-mail.'),
    FieldType.URL: gettext_lazy('Строка с проверкой формата ссылки; в таблице отображается ссылкой.'),
    FieldType.UUID: gettext_lazy('Уникальный идентификатор (UUID).'),
}
