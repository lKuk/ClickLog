"""Права доступа к журналам.

Администратор (is_superuser) управляет пользователями и журналами и видит всё.
Остальным доступ выдаётся по журналу: «просмотр» или «просмотр и редактирование».
Публичный журнал доступен на просмотр всем активным пользователям.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .models import Journal, JournalAccess


def is_admin(user):
    return user.is_authenticated and user.is_active and user.is_superuser


def visible_journals(user):
    qs = Journal.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(Q(is_public=True) | Q(access__user=user)).distinct()


def access_level(user, journal):
    if is_admin(user):
        return JournalAccess.EDIT
    level = JournalAccess.objects.filter(journal=journal, user=user).values_list('level', flat=True).first()
    if level:
        return level
    return JournalAccess.VIEW if journal.is_public else None


def can_edit(user, journal):
    return access_level(user, journal) == JournalAccess.EDIT


def admin_required(view):
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_admin(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


def get_journal(request, pk, edit=False):
    journal = get_object_or_404(Journal, pk=pk)
    level = access_level(request.user, journal)
    if level is None or (edit and level != JournalAccess.EDIT):
        raise PermissionDenied
    return journal
