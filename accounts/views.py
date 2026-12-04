"""Управление пользователями системы."""
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext, gettext_lazy

from click_log_view.models import Journal, JournalAccess
from click_log_view.permissions import admin_required

from .forms import UserCreateForm, UserForm

User = get_user_model()

SORTS = {
    'username': gettext_lazy('Логин'),
    'last_name': gettext_lazy('ФИО'),
    'email': 'E-mail',
    'is_superuser': gettext_lazy('Роль'),
    'is_active': gettext_lazy('Статус'),
    'n_access': gettext_lazy('Журналы'),
    'last_login': gettext_lazy('Последний вход'),
    'date_joined': gettext_lazy('Создан'),
}


@admin_required
def user_list(request):
    qs = User.objects.annotate(n_access=Count('journal_access'))
    q = (request.GET.get('q') or '').strip()
    if q:
        for word in q.split():
            qs = qs.filter(Q(username__icontains=word) | Q(first_name__icontains=word)
                           | Q(last_name__icontains=word) | Q(email__icontains=word))
    role = request.GET.get('role')
    if role == 'admin':
        qs = qs.filter(is_superuser=True)
    elif role == 'user':
        qs = qs.filter(is_superuser=False)
    status = request.GET.get('status')
    if status == 'active':
        qs = qs.filter(is_active=True)
    elif status == 'blocked':
        qs = qs.filter(is_active=False)
    journal = request.GET.get('journal')
    if journal and journal.isdigit():
        qs = qs.filter(Q(journal_access__journal_id=journal) | Q(is_superuser=True)).distinct()

    sort = request.GET.get('sort') or 'username'
    if sort.lstrip('-') not in SORTS:
        sort = 'username'
    field = sort.lstrip('-')
    order = [('-' if sort.startswith('-') else '') + field]
    if field == 'last_name':
        order.append(('-' if sort.startswith('-') else '') + 'first_name')
    qs = qs.order_by(*order, 'username')

    page = Paginator(qs, 50).get_page(request.GET.get('page'))
    headers = [{'key': k, 'label': v, 'dir': ('desc' if sort == '-' + k else 'asc' if sort == k else ''),
                'next': ('-' + k if sort == k else k)} for k, v in SORTS.items()]
    return render(request, 'accounts/user_list.html', {
        'page': page, 'headers': headers, 'q': q, 'role': role, 'status': status, 'journal': journal,
        'journals': Journal.objects.only('id', 'name'), 'total': User.objects.count(),
    })


def _journal_access_rows(user):
    current = dict(JournalAccess.objects.filter(user=user).values_list('journal_id', 'level')) if user.pk else {}
    return [(j, current.get(j.pk, '')) for j in Journal.objects.all()]


def _save_journal_access(request, user):
    if user.is_superuser:
        return
    for journal in Journal.objects.all():
        level = request.POST.get(f'access_{journal.pk}', '')
        if level in (JournalAccess.VIEW, JournalAccess.EDIT):
            JournalAccess.objects.update_or_create(journal=journal, user=user, defaults={'level': level})
        else:
            JournalAccess.objects.filter(journal=journal, user=user).delete()


@admin_required
def user_create(request):
    if request.method == 'POST':
        form = UserCreateForm(request.POST, current_user=request.user)
        if form.is_valid():
            with transaction.atomic():
                user = form.save()
                _save_journal_access(request, user)
            messages.success(request, gettext('Пользователь %(username)s создан.') % {'username': user.username})
            return redirect('user_list')
    else:
        form = UserCreateForm(initial={'is_active': True}, current_user=request.user)
    return render(request, 'accounts/user_form.html', {
        'form': form, 'obj': None, 'access_rows': _journal_access_rows(User()), 'levels': JournalAccess.LEVELS,
    })


@admin_required
def user_edit(request, pk):
    obj = get_object_or_404(User, pk=pk)
    if request.method == 'POST':
        form = UserForm(request.POST, instance=obj, current_user=request.user)
        if form.is_valid():
            with transaction.atomic():
                user = form.save()
                _save_journal_access(request, user)
            messages.success(request, gettext('Пользователь %(username)s сохранён.') % {'username': user.username})
            return redirect('user_list')
    else:
        form = UserForm(instance=obj, current_user=request.user)
    return render(request, 'accounts/user_form.html', {
        'form': form, 'obj': obj, 'access_rows': _journal_access_rows(obj), 'levels': JournalAccess.LEVELS,
    })


@admin_required
def user_password(request, pk):
    obj = get_object_or_404(User, pk=pk)
    form = SetPasswordForm(obj, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        if obj.pk == request.user.pk:
            update_session_auth_hash(request, obj)
        messages.success(request, gettext('Пароль пользователя %(username)s изменён.') % {'username': obj.username})
        return redirect('user_edit', pk=pk)
    return render(request, 'accounts/password_form.html', {'form': form, 'obj': obj})


@admin_required
def user_delete(request, pk):
    obj = get_object_or_404(User, pk=pk)
    error = None
    if obj.pk == request.user.pk:
        error = gettext('Нельзя удалить самого себя.')
    elif request.method == 'POST':
        obj.delete()
        messages.success(request, gettext('Пользователь %(username)s удалён.') % {'username': obj.username})
        return redirect('user_list')
    return render(request, 'confirm_delete.html', {
        'title': gettext('Удаление пользователя %(username)s') % {'username': obj.username},
        'text': gettext(
            'Будут удалены учётная запись, её права доступа к журналам и личные сохранённые представления. '
            'Записи в журналах, созданные пользователем, останутся. '
            'Если нужно лишь запретить вход — снимите флажок «Активен».'
        ),
        'error': error, 'blocked': bool(error),
        'cancel_url': 'user_edit', 'cancel_pk': obj.pk,
    })


@login_required
def password_change(request):
    form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)
        messages.success(request, gettext('Пароль изменён.'))
        return redirect('home')
    return render(request, 'accounts/password_form.html', {'form': form, 'obj': None})
