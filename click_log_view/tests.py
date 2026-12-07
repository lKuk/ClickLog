import csv
from datetime import date
from html import escape
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import ch
from .board import WIDGET_PALETTES, WidgetForm, _pie_layout, gradient_stops
from .models import DashboardLayout, DefaultSavedView, FieldType, Journal, JournalBoard, SavedView
from .query import Page
from .schema import SYSTEM_COLUMNS


class JournalControlsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username='admin', password='test')
        self.client.force_login(self.user)
        self.journal = Journal.objects.create(name='Журнал', table_name='controls')

    @patch('click_log_view.views.fetch_page', return_value=None)
    @patch('click_log_view.views.ch.insert')
    def test_record_dialog_saves_reserved_field_names_and_keeps_journal_query(self, insert, fetch_page):
        self.journal.fields.create(name='next', label='Маршрут', required=True)
        self.journal.fields.create(name='add_another', label='Тема', default_value='Черновик')
        create = reverse('record_create', args=[self.journal.pk])
        back = reverse('journal_data', args=[self.journal.pk]) + '?q=active'
        headers = {'X-Requested-With': 'XMLHttpRequest'}

        page = self.client.get(back)
        self.assertContains(page, 'id="record-create-open"')
        self.assertContains(page, 'id="record-create-dialog"')
        self.assertContains(page, '<h2 id="record-create-title">Журнал</h2>', html=True)
        self.assertContains(page, '<div id="record-create-mode" class="muted">Новая запись</div>', html=True)
        form = self.client.get(create, {'next': back}, headers=headers)
        self.assertIn('name="record-next"', form.json()['html'])
        self.assertIn('value="Черновик"', form.json()['html'])
        self.assertNotIn('data-record-system', form.json()['html'])
        self.assertTemplateUsed(self.client.get(create), 'journals/record_form.html')

        data = {'next': back, 'record-next': 'Путь', 'record-add_another': 'Тема записи'}
        another = self.client.post(create, {**data, 'add_another': '1'}, headers=headers).json()
        self.assertTrue(another['added'])
        self.assertIn('value="Черновик"', another['html'])
        self.assertNotIn('Тема записи', another['html'])
        insert.assert_called_once_with(self.journal, [['Путь', 'Тема записи', self.user.username]],
                                       ['next', 'add_another', '_created_by'])

        done = self.client.post(create, data, headers=headers)
        self.assertEqual(done.json(), {'redirect': back})
        self.assertEqual(insert.call_count, 2)

    @patch('click_log_view.views.ch.insert', side_effect=ch.ClickHouseError('Нет соединения'))
    def test_record_dialog_retains_submitted_values_on_errors(self, insert):
        self.journal.fields.create(name='title', label='Тема', required=True)
        self.journal.fields.create(name='note', label='Примечание')
        create = reverse('record_create', args=[self.journal.pk])
        headers = {'X-Requested-With': 'XMLHttpRequest'}
        values = {'record-note': 'Введённый текст'}

        invalid = self.client.post(create, values, headers=headers)
        self.assertEqual(invalid.status_code, 422)
        self.assertIn('aria-invalid="true"', invalid.json()['html'])
        self.assertIn('Введённый текст', invalid.json()['html'])
        insert.assert_not_called()

        unavailable = self.client.post(create, {**values, 'record-title': 'Новая тема'}, headers=headers)
        self.assertEqual(unavailable.status_code, 422)
        self.assertIn('Нет соединения', unavailable.json()['html'])
        self.assertIn('Введённый текст', unavailable.json()['html'])
        insert.assert_called_once()

    @patch('click_log_view.views.fetch_page')
    @patch('click_log_view.views.ch.query')
    @patch('click_log_view.views.ch.update_row')
    def test_existing_record_uses_shared_dialog_without_manual_creation(self, update, query, fetch_page):
        self.journal.allow_manual_records = False
        self.journal.save(update_fields=['allow_manual_records'])
        self.journal.fields.create(name='next', label='Маршрут', required=True)
        self.journal.fields.create(name='flag', label='Признак', type=FieldType.BOOL, nullable=True)
        rid = uuid4()
        fetch_page.return_value = Page([(rid, 'Старый путь', None)], 1, 1, 50, [])
        query.return_value = SimpleNamespace(result_rows=[('Старый путь', None, None, 'admin', None, rid)])
        back = reverse('journal_data', args=[self.journal.pk]) + '?q=active'
        edit = reverse('record_edit', args=[self.journal.pk, rid])
        headers = {'X-Requested-With': 'XMLHttpRequest'}

        page = self.client.get(back)
        self.assertContains(page, 'id="record-create-dialog"', count=1)
        self.assertContains(page, 'data-record-open="Редактирование записи"')
        self.assertContains(page, 'data-record-metadata', count=1)
        self.assertNotContains(page, 'id="record-create-open"')

        response = self.client.get(edit, {'next': back}, headers=headers)
        self.assertEqual(response.status_code, 200)
        html = response.json()['html']
        self.assertIn(f'action="{edit}"', html)
        self.assertIn('value="Старый путь"', html)
        self.assertIn('<option value="" selected></option>', html)
        self.assertNotIn('id="record-dialog-delete"', html)
        self.assertIn('data-record-system', html)
        self.assertIn('<dt>Создано</dt>', html)
        self.assertIn('<dt>Автор</dt><dd>admin</dd>', html)
        self.assertIn('<dt>Изменено</dt><dd><span class="null">—</span></dd>', html)
        self.assertLess(html.index('<dt>Автор</dt>'), html.index('<dt>Создано</dt>'))
        self.assertLess(html.index('<dt>Создано</dt>'), html.index('<dt>Изменено</dt>'))
        self.assertNotIn('<dt>ID записи</dt>', html)
        self.assertNotIn('name="add_another"', html)

        data = {'next': back, 'record-next': 'Новый путь', 'record-flag': '0'}
        invalid = self.client.post(edit, {**data, 'record-next': ''}, headers=headers)
        self.assertEqual(invalid.status_code, 422)
        self.assertIn('<option value="0" selected>', invalid.json()['html'])
        self.assertIn('data-record-system', invalid.json()['html'])
        update.assert_not_called()

        update.side_effect = ch.ClickHouseError('Нет соединения')
        unavailable = self.client.post(edit, data, headers=headers)
        self.assertEqual(unavailable.status_code, 422)
        self.assertIn('Нет соединения', unavailable.json()['html'])
        self.assertIn('Новый путь', unavailable.json()['html'])

        update.side_effect = None
        saved = self.client.post(edit, data, headers=headers)
        self.assertEqual(saved.json(), {'redirect': back})
        journal, updated_id, values = update.call_args.args
        self.assertEqual((journal, updated_id), (self.journal, rid))
        self.assertEqual([(col.name, value) for col, value in values], [('next', 'Новый путь'), ('flag', False)])
        update.reset_mock()
        unchanged = self.client.post(edit, {**data, 'record-next': 'Старый путь', 'record-flag': ''}, headers=headers)
        self.assertEqual(unchanged.json(), {'redirect': back})
        update.assert_not_called()

        self.journal.is_public = True
        self.journal.save(update_fields=['is_public'])
        self.client.force_login(get_user_model().objects.create_user(username='viewer'))
        self.assertNotContains(self.client.get(back), 'data-record-open')
        self.assertContains(self.client.get(edit), 'value="Старый путь"')
        self.assertEqual(self.client.get(edit, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(edit, data, headers=headers).status_code, 403)
        update.assert_not_called()

    @patch('click_log_view.views.fetch_page')
    @patch('click_log_view.views.ch.query')
    @patch('click_log_view.views.ch.delete_rows')
    def test_journal_setting_controls_record_deletion(self, delete_rows, query, fetch_page):
        rid, another_id = uuid4(), uuid4()
        fetch_page.return_value = Page([(rid,), (another_id,)], 2, 1, 50, [])
        query.return_value = SimpleNamespace(result_rows=[(None, 'admin', None, rid)])
        args = [self.journal.pk]
        settings_url = reverse('manage_journal_edit', args=args)
        data_url = reverse('journal_data', args=args)
        delete_url = reverse('records_delete', args=args)
        edit_url = reverse('record_edit', args=[*args, rid])
        headers = {'X-Requested-With': 'XMLHttpRequest'}
        settings_data = {
            'name': self.journal.name, 'table_name': self.journal.table_name,
            'page_size': self.journal.page_size, 'default_sort': self.journal.default_sort,
            'is_public': 'on',
        }

        self.assertContains(self.client.get(settings_url), 'name="allow_record_delete"')
        self.assertNotContains(self.client.get(data_url), 'id="rows-form"')
        self.assertNotContains(self.client.get(edit_url), f'action="{delete_url}"')
        self.assertEqual(self.client.post(delete_url, {'ids': rid}).status_code, 403)
        delete_rows.assert_not_called()

        enabled = self.client.post(settings_url, {**settings_data, 'allow_record_delete': 'on'})
        self.assertRedirects(enabled, settings_url)
        self.assertContains(self.client.get(data_url), 'id="rows-form"')
        self.assertContains(self.client.get(edit_url), f'action="{delete_url}"')
        self.assertIn('id="record-dialog-delete"', self.client.get(edit_url, headers=headers).json()['html'])
        self.assertRedirects(self.client.post(delete_url, {'ids': [rid, another_id]}), data_url,
                             fetch_redirect_response=False)
        delete_rows.assert_called_once_with(self.journal, [rid, another_id])

        self.client.force_login(get_user_model().objects.create_user(username='read_only'))
        self.assertNotContains(self.client.get(data_url), 'id="rows-form"')
        self.assertNotContains(self.client.get(edit_url), f'action="{delete_url}"')
        self.assertEqual(self.client.post(delete_url, {'ids': rid}).status_code, 403)
        self.client.force_login(self.user)
        self.assertRedirects(self.client.post(settings_url, settings_data), settings_url)
        self.assertEqual(self.client.post(delete_url, {'ids': rid}).status_code, 403)
        self.assertEqual(delete_rows.call_count, 1)

    @patch('click_log_view.views.fetch_page', return_value=None)
    def test_record_dialog_size_is_restored_for_the_same_user_and_journal(self, fetch_page):
        size = reverse('record_dialog_size', args=[self.journal.pk])
        journal_url = reverse('journal_data', args=[self.journal.pk])
        other_journal = Journal.objects.create(name='Другой журнал', table_name='other_journal')
        other_user = get_user_model().objects.create_superuser(username='other_admin')

        self.assertEqual(self.client.post(size, {'width': 740, 'height': 490}).status_code, 204)
        self.assertEqual(self.client.post(size, {'width': 760, 'height': 510}).status_code, 204)
        self.assertEqual(self.client.post(size, {'width': -1, 'height': 510}).status_code, 400)
        self.assertContains(self.client.get(journal_url), 'data-width="760" data-height="510"')
        self.assertNotContains(self.client.get(reverse('journal_data', args=[other_journal.pk])),
                               'data-width="760"')
        self.client.force_login(other_user)
        self.assertNotContains(self.client.get(journal_url), 'data-width="760"')

    @patch('click_log_view.views.fetch_page', return_value=None)
    @patch('click_log_view.views.ch.insert')
    def test_manual_record_permission_applies_to_dialog_and_endpoint(self, insert, fetch_page):
        data = reverse('journal_data', args=[self.journal.pk])
        create = reverse('record_create', args=[self.journal.pk])
        size = reverse('record_dialog_size', args=[self.journal.pk])
        headers = {'X-Requested-With': 'XMLHttpRequest'}
        self.journal.is_public = True
        self.journal.save(update_fields=['is_public'])
        viewer = get_user_model().objects.create_user(username='viewer')
        self.client.force_login(viewer)

        self.assertNotContains(self.client.get(data), 'id="record-create-open"')
        self.assertEqual(self.client.get(create, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(create, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(size, {'width': 740, 'height': 490}).status_code, 403)

        self.client.force_login(self.user)
        self.journal.allow_manual_records = False
        self.journal.save(update_fields=['allow_manual_records'])
        self.assertNotContains(self.client.get(data), 'id="record-create-dialog"')
        self.assertEqual(self.client.get(create, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(create, headers=headers).status_code, 403)
        self.assertEqual(self.client.post(size, {'width': 740, 'height': 490}).status_code, 204)
        insert.assert_not_called()

    @patch('click_log_view.views.fetch_page', return_value=None)
    @patch('click_log_view.views.fetch_pivot', return_value=None)
    def test_shared_controls_and_tab_specific_views(self, fetch_pivot, fetch_page):
        records = SavedView.objects.create(journal=self.journal, user=self.user, name='Мои записи', query='q=old')
        SavedView.objects.create(journal=self.journal, user=self.user, name='Моя статистика',
                                 kind=SavedView.Kind.PIVOT, query='row=_created_at&row=_created_by')
        DefaultSavedView.objects.create(journal=self.journal, user=self.user, kind=records.kind, view=records)
        settings_url = reverse('manage_fields', args=[self.journal.pk])

        for route in ('journal_data', 'journal_pivot', 'journal_board'):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=[self.journal.pk]), {'q': 'active'})
                self.assertContains(response, 'aria-controls="journal-search" aria-expanded="true"')
                self.assertContains(response, 'aria-controls="filter-panel"')
                self.assertNotContains(response, f'href="{settings_url}"')
                self.assertContains(response, 'aria-controls="journal-views"', count=int(route != 'journal_board'))
                if route != 'journal_board':
                    saved_view, = response.context['saved_views']
                    params = parse_qs(urlsplit(saved_view.apply_url).query)
                    self.assertEqual(params['q'], ['active'])
                    if route == 'journal_pivot':
                        self.assertEqual(params['row'], ['_created_at', '_created_by'])
                    self.assertContains(response, f'href="{escape(saved_view.apply_url)}"')
                self.assertContains(response, 'aria-current="page"', count=1)
                self.assertEqual(parse_qs(urlsplit(response.context['records_url']).query)['q'], ['active'])

    def test_saving_layouts_excludes_search_and_filter(self):
        save_url = reverse('view_save', args=[self.journal.pk])
        for kind, route, layout in (
            (SavedView.Kind.RECORDS, 'journal_data', [('sort', '-_created_at'), ('per', '50')]),
            (SavedView.Kind.PIVOT, 'journal_pivot', [('row', '_created_at'), ('row', '_created_by')]),
        ):
            with self.subTest(kind=kind):
                query = urlencode(layout + [('q', 'active'), ('filter', '{"items":[{}]}')])
                next_url = f'{reverse(route, args=[self.journal.pk])}?{query}'
                response = self.client.post(save_url, {
                    'kind': kind, 'name': 'Моё представление', 'query': query, 'next': next_url,
                })
                self.assertRedirects(response, next_url, fetch_redirect_response=False)
                self.assertEqual(SavedView.objects.get(kind=kind).query, urlencode(layout))

        view = SavedView.objects.get(kind=SavedView.Kind.RECORDS)
        view.query += '&q=old&filter=%7B%7D'
        view.save(update_fields=['query'])
        DefaultSavedView.objects.create(journal=self.journal, user=self.user, kind=view.kind, view=view)
        url = reverse('journal_data', args=[self.journal.pk])
        self.assertRedirects(self.client.get(url), url + '?sort=-_created_at&per=50',
                             fetch_redirect_response=False)

    @patch('click_log_view.views.fetch_page', return_value=None)
    @patch('click_log_view.views.fetch_pivot', return_value=None)
    def test_filter_sets_can_be_applied_across_tabs_and_keep_layout(self, fetch_pivot, fetch_page):
        filter_value = '{"logic":"and","not":false,"items":[{"col":"_created_by","op":"eq","value":"admin"}]}'
        query = urlencode({'q': 'saved search', 'filter': filter_value, 'per': 5, 'row': '_created_at'})
        args = [self.journal.pk]
        save_url = reverse('view_save', args=args)
        self.client.post(save_url, {'kind': SavedView.Kind.FILTERS, 'name': 'Набор', 'query': query})
        view = SavedView.objects.get(kind=SavedView.Kind.FILTERS)
        self.assertEqual(parse_qs(view.query), {'q': ['saved search'], 'filter': [filter_value]})

        for route in ('journal_data', 'journal_pivot', 'journal_board'):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=args), {
                    'per': 50, 'row': ['_created_at', '_created_by'], 'q': 'old', 'page': 2,
                })
                displayed, = response.context['filter_views']
                params = parse_qs(urlsplit(displayed.apply_url).query)
                self.assertEqual(params['q'], ['saved search'])
                self.assertEqual(params['filter'], [filter_value])
                self.assertEqual(params['per'], ['50'])
                self.assertNotIn('page', params)
                if route == 'journal_pivot':
                    self.assertEqual(params['row'], ['_created_at', '_created_by'])
                self.assertContains(response, f'href="{escape(displayed.apply_url)}"')
                self.assertNotIn(view, response.context.get('saved_views', []))

        response = self.client.post(reverse('view_set_default', args=[*args, view.pk]))
        self.assertEqual(response.status_code, 404)
        self.client.post(save_url, {'kind': SavedView.Kind.FILTERS, 'name': 'Набор', 'query': 'q=updated'})
        view.refresh_from_db()
        self.assertEqual(view.query, 'q=updated')
        self.client.post(reverse('view_delete', args=[*args, view.pk]))
        self.assertFalse(SavedView.objects.filter(pk=view.pk).exists())

    @patch('click_log_view.views.fetch_pivot', return_value=None)
    def test_filter_controls_keep_statistic_grouping_when_submitting_or_resetting(self, fetch_pivot):
        url = reverse('journal_pivot', args=[self.journal.pk])
        response = self.client.get(url, {'q': 'active', 'row': ['_created_at', '_created_by'], 'aggregate': 'count'})

        self.assertContains(response, 'aria-controls="pivot-settings" aria-expanded="false"')
        self.assertContains(response, '<form id="pivot-settings" method="get" class="panel" hidden>')
        rows = [value for name, value in response.context['filter_params'] if name == 'row']
        self.assertEqual(rows, ['_created_at', '_created_by'])
        reset_params = parse_qs(urlsplit(response.context['clear_filter_url']).query)
        self.assertEqual(reset_params['row'], rows)
        self.assertEqual(reset_params['aggregate'], ['count'])
        self.assertNotIn('q', reset_params)

    def test_pivot_settings_open_when_calculation_parameters_are_invalid(self):
        response = self.client.get(reverse('journal_pivot', args=[self.journal.pk]), {'aggregate': 'sum'})

        self.assertContains(response, 'aria-controls="pivot-settings" aria-expanded="true"')
        self.assertContains(response, '<form id="pivot-settings" method="get" class="panel">')
        self.assertTrue(response.context['form']['measure'].errors)

    @patch('click_log_view.pivot.ch.query')
    def test_pivot_csv_exports_current_grouping_and_totals(self, query):
        created, updated = date(2026, 12, 4), date(2026, 12, 5)
        query.return_value = SimpleNamespace(result_rows=[
            (created, 0, '=1+1', 0, updated, 0, 2),
            (created, 0, '=1+1', 0, None, 1, 2),
            (created, 0, '', 1, updated, 0, 2),
            (created, 0, '', 1, None, 1, 2),
            (None, 1, '', 1, updated, 0, 2),
            (None, 1, '', 1, None, 1, 2),
        ])
        url = reverse('journal_pivot', args=[self.journal.pk])
        page = self.client.get(url, {'q': 'active', 'row': ['_created_at', '_created_by'], 'column': '_updated_at'})
        export_url = '?' + page.context['current_query'] + '&export=csv'
        self.assertContains(page, f'class="btn btn-icon" href="{escape(export_url)}"')
        self.assertContains(page, 'aria-label="Экспорт CSV"')

        response = self.client.get(url + export_url)

        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        self.assertIn('attachment; filename="controls_pivot_', response['Content-Disposition'])
        self.assertTrue(response.content.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(list(csv.reader(StringIO(response.content.decode('utf-8-sig')), delimiter=';')), [
            ['Создано', 'Автор', '05.12.2026', 'Итого'],
            ['04.12.2026', "'=1+1", '2', '2'],
            ['04.12.2026', 'Итого', '2', '2'],
            ['Итого', '', '2', '2'],
        ])
        self.assertEqual(query.call_args_list[0], query.call_args_list[1])

    @patch('click_log_view.views.fetch_pivot', side_effect=ch.ClickHouseError('Ошибка запроса'))
    def test_pivot_csv_shows_query_error_without_download(self, fetch_pivot):
        response = self.client.get(reverse('journal_pivot', args=[self.journal.pk]), {'export': 'csv'})

        self.assertContains(response, 'Ошибка запроса')
        self.assertNotContains(response, 'aria-label="Экспорт CSV"')
        self.assertNotIn('Content-Disposition', response)

    @patch('click_log_view.views.fetch_page', return_value=None)
    @patch('click_log_view.pivot.ch.query', return_value=SimpleNamespace(result_rows=[]))
    def test_csv_permissions_independently_control_buttons_and_requests(self, query, fetch_page):
        args = [self.journal.pk]
        settings_url = reverse('manage_journal_edit', args=args)
        data_url = reverse('journal_data', args=args)
        import_url = reverse('journal_import', args=args)
        export_url = reverse('journal_export', args=args)
        pivot_url = reverse('journal_pivot', args=args)
        settings_data = {
            'name': self.journal.name, 'table_name': self.journal.table_name,
            'page_size': self.journal.page_size, 'default_sort': self.journal.default_sort,
            'allow_manual_records': 'on',
        }

        self.assertRedirects(self.client.post(settings_url, {**settings_data, 'allow_csv_import': 'on'}), settings_url)
        page = self.client.get(data_url)
        self.assertContains(page, f'href="{import_url}"')
        self.assertNotContains(page, 'aria-label="Экспорт CSV"')
        self.assertEqual(self.client.get(import_url).status_code, 200)
        self.assertEqual(self.client.get(export_url).status_code, 403)
        self.assertEqual(self.client.get(pivot_url, {'export': 'csv'}).status_code, 403)
        query.assert_not_called()
        page = self.client.get(pivot_url, {'row': '_created_by'})
        self.assertIsNotNone(page.context['pivot'])
        self.assertNotContains(page, 'aria-label="Экспорт CSV"')

        self.assertRedirects(self.client.post(settings_url, {**settings_data, 'allow_csv_export': 'on'}), settings_url)
        page = self.client.get(data_url)
        self.assertNotContains(page, f'href="{import_url}"')
        self.assertContains(page, 'aria-label="Экспорт CSV"')
        self.assertEqual(self.client.get(import_url).status_code, 403)
        self.assertEqual(self.client.post(import_url).status_code, 403)


class WidgetPaletteTests(SimpleTestCase):
    def test_pie_uses_palette_order_for_visible_sectors_and_legend(self):
        palette = WIDGET_PALETTES['contrast'][1]
        points = [{'value': '40'}, {'value': '0'}, {'value': '40'}]
        layout = _pie_layout(points, [1, 0, 1], [40, 0, 40], palette)

        self.assertEqual([point.get('color') for point in points], [palette[0], None, palette[1]])
        self.assertIn(f'{palette[0]} 0.00000000% 50.00000000%', layout['pie_gradient'])
        self.assertIn(f'{palette[1]} 50.00000000% 100.00000000%', layout['pie_gradient'])
        html = render_to_string('journals/_widget_pie.html', {'card': {'points': points, **layout}})
        self.assertIn(f'--sector-fill:{palette[0]}', html)
        self.assertIn(f'--sector-fill:{palette[1]}', html)

    def test_pie_repeats_a_short_palette(self):
        points = [{}, {}, {}]
        palette = ('#123456', '#abcdef')
        layout = _pie_layout(points, [1, 1, 1], [10, 10, 10], palette)

        self.assertEqual([point['color'] for point in points], ['#123456', '#abcdef', '#123456'])
        self.assertIn('var(--border-strong)', layout['pie_gradient'])

    def test_old_pie_style_is_ignored_when_selecting_a_palette(self):
        data = {
            'title': 'Тест', 'kind': 'pie', 'aggregate': 'count', 'period': 'all',
            'dimension': '_created_at', 'size': 'normal', 'palette': 'warm',
            'color_mode': 'gradient', 'color_start': '#123456', 'color_end': '#abcdef',
        }
        form = WidgetForm(SYSTEM_COLUMNS, data)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['palette'], 'warm')
        self.assertNotIn('color_mode', form.cleaned_data)
        self.assertNotIn('color_start', form.cleaned_data)
        self.assertNotIn('color_end', form.cleaned_data)

    def test_line_palette_uses_zero_and_both_axis_limits(self):
        palette = ('#111111', '#333333', '#555555')
        line = {'gradient_zero': 80, 'has_positive': True, 'has_negative': True}

        self.assertEqual(gradient_stops(palette, line), [
            (0, '#555555'), (40, '#333333'), (80, '#111111'), (90, '#333333'), (100, '#555555'),
        ])


class DashboardOrderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='reader')
        self.client.force_login(self.user)
        self.url = reverse('dashboard')
        self.first = self.create_board('A')
        self.second = self.create_board('B')

    def create_board(self, name, *, is_public=True):
        journal = Journal.objects.create(name=name, table_name=name, is_public=is_public)
        return JournalBoard.objects.create(journal=journal, user=self.user, widgets=[
            {'id': 'shared', 'title': name, 'pinned': True},
        ])

    @patch('click_log_view.board_views._widget_card', side_effect=lambda journal, columns, state, config: config)
    def test_move_persists_across_journals_with_matching_widget_ids(self, widget_card):
        first_key = f'{self.first.journal_id}:shared'
        second_key = f'{self.second.journal_id}:shared'
        response = self.client.get(self.url)
        self.assertEqual([card['dashboard_key'] for card in response.context['cards']], [first_key, second_key])
        self.assertContains(response, 'Переместить раньше', count=1)
        self.assertContains(response, 'Переместить позже', count=1)

        widget_card.reset_mock()
        response = self.client.post(self.url, {'widget': second_key, 'action': 'up', 'revision': 0})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        widget_card.assert_not_called()
        response = self.client.get(self.url)
        self.assertEqual([card['dashboard_key'] for card in response.context['cards']], [second_key, first_key])
        response = self.client.post(self.url, {'widget': second_key, 'action': 'down', 'revision': 1})
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        response = self.client.get(self.url)
        self.assertEqual([card['dashboard_key'] for card in response.context['cards']], [first_key, second_key])
        self.first.refresh_from_db()
        self.second.refresh_from_db()
        self.assertEqual((self.first.revision, self.second.revision), (0, 0))

    def test_move_rejects_stale_revision_and_inaccessible_widget(self):
        private_board = self.create_board('Private', is_public=False)
        response = self.client.post(self.url, {
            'widget': f'{private_board.journal_id}:shared', 'action': 'up', 'revision': 0,
        })
        self.assertEqual(response.status_code, 404)
        self.assertFalse(DashboardLayout.objects.exists())

        key = f'{self.first.journal_id}:shared'
        data = {'widget': key, 'action': 'down', 'revision': 0}
        self.client.post(self.url, data)
        self.client.post(self.url, {**data, 'action': 'up'})
        layout = DashboardLayout.objects.get(user=self.user)
        self.assertEqual(layout.revision, 1)
        self.assertEqual(layout.widget_order, [f'{self.second.journal_id}:shared', key])

    @patch('click_log_view.board_views.fetch_widget', return_value={})
    def test_english_board_localizes_builtin_titles_and_forms(self, fetch_widget):
        journal = Journal.objects.create(name='Журнал команды', table_name='team', is_public=True)
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        response = self.client.get(reverse('journal_board', args=[journal.pk]) + '?widget=total')

        self.assertContains(response, 'Total records')
        self.assertContains(response, 'Records by day')
        self.assertContains(response, 'Widget type')
        self.assertContains(response, 'Switch to Russian')
        self.assertContains(response, 'Журнал команды')
