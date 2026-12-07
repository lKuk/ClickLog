from uuid import uuid4

from django.contrib import messages
from django.utils.translation import gettext
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from . import ch
from .board import (
    DEFAULT_WIDGETS, MAX_WIDGETS, PERIODS, WIDGET_PALETTES, WidgetForm,
    describe_widget_filter, fetch_widget, gradient_stops,
)
from .models import DashboardLayout, JournalBoard
from .permissions import get_journal, visible_journals
from .pivot import AGGREGATES
from .query import ViewState, filter_client_config
from .schema import journal_columns
from .views import _default_views, journal_controls


def _widget_index(widgets, widget_id):
    for index, widget in enumerate(widgets):
        if widget['id'] == widget_id:
            return index
    raise Http404


def _board_widgets(board):
    return list(board.widgets if board else DEFAULT_WIDGETS)


def _widget_title(config):
    title = config['title']
    if any((config.get('id'), title) == (widget['id'], widget['title']) for widget in DEFAULT_WIDGETS):
        return gettext(title)
    return title


def _widget_card(journal, columns, state, config):
    form = WidgetForm(columns, config, allow_legacy_grouping=True)
    card = {**config, 'title': _widget_title(config)}
    if not form.is_valid():
        card['error'] = gettext('Поля журнала изменились. Откройте настройки виджета и выберите поля заново.')
        return card
    data = form.cleaned_data
    colmap = {column.name: column for column in columns}
    calculation = AGGREGATES[data['aggregate']][0]
    if data['measure']:
        calculation += f' · {colmap[data["measure"]].label}'
    card.update({
        'calculation': calculation,
        'period': PERIODS[data['period']],
        'refresh_interval': data['refresh_interval'],
        'color_start': data.get('color_start'),
        'color_end': data.get('color_end'),
    })
    kind = data['kind']
    use_palette = kind == 'pie' or data.get('color_mode') == 'palette'
    palette = WIDGET_PALETTES[data.get('palette', '')][1] if use_palette else ()
    if data['widget_filter']:
        card['filter_text'] = describe_widget_filter(data['widget_filter'], colmap)
    try:
        card.update(fetch_widget(journal, columns, state, data, palette))
    except ch.ClickHouseError as error:
        card['error'] = str(error)
    if kind in ('line', 'gauge', 'metric'):
        colors = (card['color_start'], card['color_end']) if card['color_end'] else palette[:8]
        if colors:
            card['color_start'] = colors[0]
            if kind == 'metric':
                card['metric_gradient'] = ', '.join(colors)
            else:
                card['gradient_id'] = f'widget-gradient-{uuid4().hex}'
                card['gradient_stops'] = gradient_stops(colors, card.get('line'))
    return card


def _move_dashboard_widget(request, layouts, layout, order, revision):
    action = request.POST.get('action')
    key = request.POST.get('widget')
    if action not in ('up', 'down') or not key:
        return HttpResponseBadRequest()
    conflict = gettext('Порядок виджетов уже изменился. Повторите действие.')
    if request.POST.get('revision') != str(revision):
        messages.error(request, conflict)
        return redirect('dashboard')
    if key not in order:
        raise Http404

    index = order.index(key)
    target = index + (-1 if action == 'up' else 1)
    if 0 <= target < len(order):
        order[index], order[target] = order[target], order[index]
        if layout is None:
            _, saved = layouts.get_or_create(user=request.user, defaults={'widget_order': order, 'revision': 1})
        else:
            saved = layouts.filter(revision=revision).update(widget_order=order, revision=revision + 1)
        if not saved:
            messages.error(request, conflict)
    return redirect('dashboard')


@login_required
@require_http_methods(['GET', 'POST'])
def dashboard(request):
    boards = JournalBoard.objects.filter(
        user=request.user, journal__in=visible_journals(request.user),
    ).select_related('journal').order_by('journal__name', 'journal_id')
    pinned_boards = []
    default_order = []
    for board in boards:
        pinned = [(f'{board.journal_id}:{widget["id"]}', widget)
                  for widget in board.widgets if widget.get('pinned')]
        if pinned:
            pinned_boards.append((board.journal, pinned))
            default_order.extend(key for key, _ in pinned)

    layouts = DashboardLayout.objects.filter(user=request.user)
    layout = layouts.first()
    revision = layout.revision if layout else 0
    positions = {key: index for index, key in enumerate(layout.widget_order)} if layout else {}
    order = sorted(default_order, key=lambda key: positions.get(key, len(positions)))
    if request.method == 'POST':
        return _move_dashboard_widget(request, layouts, layout, order, revision)

    cards = {}
    for journal, pinned in pinned_boards:
        columns = journal_columns(journal)
        state = ViewState.from_params({}, journal, columns)
        for key, widget in pinned:
            cards[key] = {**_widget_card(journal, columns, state, widget),
                          'journal': journal, 'dashboard_key': key}
    return render(request, 'journals/dashboard.html', {
        'cards': [cards[key] for key in order],
        'revision': revision,
    })


@never_cache
@login_required
@require_GET
def journal_board_widget(request, pk, widget_id):
    journal = get_journal(request, pk)
    widgets = _board_widgets(JournalBoard.objects.filter(journal=journal, user=request.user).first())
    config = widgets[_widget_index(widgets, widget_id)]
    if not config.get('refresh_interval'):
        return HttpResponse(status=204)
    columns = journal_columns(journal)
    state = ViewState.from_params(request.GET, journal, columns)
    card = _widget_card(journal, columns, state, config)
    return render(request, 'journals/_widget_result.html', {'card': card},
                  status=503 if card.get('error') else 200)


@login_required
@require_http_methods(['GET', 'POST'])
def journal_board(request, pk):
    journal = get_journal(request, pk)
    columns = journal_columns(journal)
    state = ViewState.from_params(request.GET, journal, columns)
    base_query = state.querystring(page=1)
    url = reverse('journal_board', args=[pk])
    board_url = f'{url}?{base_query}'
    boards = JournalBoard.objects.filter(journal=journal, user=request.user)
    board = boards.first()
    widgets = _board_widgets(board)
    revision = board.revision if board else 0
    form, preview, selected = None, None, None

    if request.method == 'POST':
        if request.POST.get('revision') != str(revision):
            messages.error(request, gettext('Доска уже изменилась. Откройте настройки виджета и повторите действие.'))
            return redirect(board_url)
        action = request.POST.get('action')
        widget_id = request.POST.get('widget')
        index = _widget_index(widgets, widget_id) if widget_id else None
        if action in ('preview', 'save'):
            selected = widgets[index] if index is not None else None
            form = WidgetForm(columns, request.POST)
            if form.is_valid():
                if action == 'preview':
                    preview = _widget_card(journal, columns, state, form.cleaned_data)
                elif index is not None:
                    if form.cleaned_data['title'] == _widget_title(selected):
                        form.cleaned_data['title'] = selected['title']
                    widgets[index] = {'id': widget_id, 'pinned': selected.get('pinned', False), **form.cleaned_data}
                elif len(widgets) < MAX_WIDGETS:
                    widgets.append({'id': uuid4().hex, **form.cleaned_data})
                else:
                    form.add_error(None, gettext('На доске может быть до %(MAX_WIDGETS)s виджетов.') % {'MAX_WIDGETS': MAX_WIDGETS})
            save = action == 'save' and not form.errors
        elif action in ('pin', 'unpin') and index is not None:
            widgets[index] = {**widgets[index], 'pinned': action == 'pin'}
            save = True
        elif action in ('delete', 'up', 'down') and index is not None:
            if action == 'delete':
                widgets.pop(index)
            else:
                target = index + (-1 if action == 'up' else 1)
                if not 0 <= target < len(widgets):
                    return redirect(board_url)
                widgets[index], widgets[target] = widgets[target], widgets[index]
            save = True
        else:
            return HttpResponseBadRequest()

        if save:
            if board is None:
                _, saved = JournalBoard.objects.get_or_create(
                    journal=journal, user=request.user, defaults={'widgets': widgets, 'revision': 1},
                )
            else:
                saved = boards.filter(revision=revision).update(widgets=widgets, revision=revision + 1)
            if not saved:
                messages.error(request, gettext('Доска уже изменилась. Откройте настройки виджета и повторите действие.'))
            return redirect(board_url)
    elif 'widget' in request.GET:
        selected = widgets[_widget_index(widgets, request.GET['widget'])]
        form = WidgetForm(columns, initial={**selected, 'title': _widget_title(selected)})
    elif 'new' in request.GET and len(widgets) < MAX_WIDGETS:
        form = WidgetForm(columns)

    cards = [_widget_card(journal, columns, state, widget) for widget in widgets]
    return render(request, 'journals/board.html', {
        **journal_controls(request, journal, columns, state, _default_views(request, journal),
                           extra_params=('new', 'widget')),
        'active_tab': 'board',
        'journal': journal,
        'state': state,
        'base_query': base_query,
        'board_url': board_url,
        'cards': cards,
        'revision': revision,
        'form': form,
        'widget_filter_client': filter_client_config(columns, reverse('journal_values', args=[pk])) if form else None,
        'preview': preview,
        'selected': selected,
        'can_add': len(widgets) < MAX_WIDGETS,
        'max_widgets': MAX_WIDGETS,
    })
