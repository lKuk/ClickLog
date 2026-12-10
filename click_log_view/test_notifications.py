import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import ch
from .models import Journal, JournalAccess, NotificationMatch, NotificationNotice, NotificationRule, NotificationUpdate


class NotificationTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.owner = users.create_user(username='owner')
        self.reader = users.create_user(username='reader')
        self.outsider = users.create_user(username='outsider')
        self.journal = Journal.objects.create(name='События', table_name='notification_test')
        self.journal.fields.create(name='status', label='Статус', type='string', searchable=True)
        JournalAccess.objects.create(user=self.owner, journal=self.journal, level=JournalAccess.EDIT)
        JournalAccess.objects.create(user=self.reader, journal=self.journal, level=JournalAccess.VIEW)
        self.client.force_login(self.owner)
        self.create = reverse('notification_create', args=[self.journal.pk])
        self.poll = reverse('notification_poll')
        self.tree = {'logic': 'and', 'items': [{'col': 'status', 'op': 'eq', 'value': 'ошибка'}]}

    @patch('click_log_view.notifications.ch.enable_notification_tracking')
    @patch('click_log_view.notifications.ch.query')
    def test_create_edit_and_delete_filter(self, query, enable_tracking):
        existing = str(uuid4())
        query.side_effect = [SimpleNamespace(result_rows=[(100, [existing])]), SimpleNamespace(result_rows=[])]
        page = self.client.get(self.create, {'filter': json.dumps(self.tree)})
        self.assertContains(page, 'notification-filter-client')
        self.assertContains(page, 'Колонки в уведомлении')
        response = self.client.post(self.create, {'name': 'Ошибки', 'filter': json.dumps(self.tree),
                                                 'detail_columns': ['status', '_created_at']})
        self.assertRedirects(response, reverse('notification_list'))
        rule = NotificationRule.objects.get()
        self.assertEqual(rule.filter, self.tree)
        self.assertEqual(rule.existing_ids, [existing])
        self.assertEqual(rule.detail_columns, ['status', '_created_at'])
        enable_tracking.assert_called_once_with(self.journal)
        edit = reverse('notification_edit', args=[rule.pk])
        page = self.client.get(edit)
        self.assertContains(page, '"op": "eq"')
        self.assertContains(page, 'name="detail_columns" value="status" id="id_detail_columns_0" checked')
        self.assertRedirects(self.client.post(edit, {'name': 'Сбои', 'filter': json.dumps(self.tree),
                                                    'detail_columns': ['_created_by']}),
                             reverse('notification_list'))
        rule.refresh_from_db()
        self.assertEqual((rule.name, rule.start_second, rule.revision), ('Сбои', 100, 0))
        self.assertEqual(rule.detail_columns, ['_created_by'])
        query.side_effect = [SimpleNamespace(result_rows=[(120, [])]), SimpleNamespace(result_rows=[])]
        self.assertRedirects(self.client.post(edit, {'name': 'Сбои', 'search': 'сбой'}),
                             reverse('notification_list'))
        rule.refresh_from_db()
        self.assertEqual((rule.search, rule.filter, rule.start_second, rule.revision), ('сбой', None, 120, 1))
        delete = reverse('notification_delete', args=[rule.pk])
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertRedirects(self.client.post(delete), reverse('notification_list'))
        self.assertFalse(NotificationRule.objects.exists())

    @patch('click_log_view.notifications.ch.query')
    def test_invalid_filter_cannot_be_saved(self, query):
        tree = {'items': [self.tree, {'col': 'removed', 'op': 'empty'}]}
        self.assertContains(self.client.post(self.create, {'name': 'Ошибка', 'filter': json.dumps(tree)}),
                            'Проверьте условия фильтра')
        self.assertFalse(NotificationRule.objects.exists())
        query.assert_not_called()

    @patch('click_log_view.notifications.ch.query')
    def test_notification_rejects_columns_from_another_journal(self, query):
        response = self.client.post(self.create, {'name': 'Ошибка', 'filter': json.dumps(self.tree),
                                                 'detail_columns': ['other_column']})
        self.assertTrue(response.context['form']['detail_columns'].errors)
        self.assertFalse(NotificationRule.objects.exists())
        query.assert_not_called()

    @patch('click_log_view.notifications._observe_changes')
    @patch('click_log_view.notifications.ch.query')
    def test_created_notice_stores_selected_values_from_latest_record(self, query, observe):
        self.journal.fields.create(name='flag', label='Признак', type='bool')
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, start_second=100, filter=self.tree,
            detail_columns=['status', 'flag'],
        )
        query.side_effect = [
            SimpleNamespace(result_rows=[(115,)]),
            SimpleNamespace(result_rows=[(uuid4(), 101, 'первая', True), (uuid4(), 102, 'последняя', False)]),
        ]
        notice, = self.client.post(self.poll).json()['active']
        self.assertEqual(notice['count'], 2)
        self.assertEqual(notice['details'], [
            {'name': 'status', 'label': 'Статус', 'value': 'последняя'},
            {'name': 'flag', 'label': 'Признак', 'value': False},
        ])
        self.assertEqual(self.client.get(self.poll).json()['active'], [notice])
        self.assertIn('`flag` AS `_notice_value_1`', query.call_args.args[0])

        NotificationRule.objects.filter(pk=rule.pk).update(detail_columns=['flag'])
        self.assertEqual(self.client.get(self.poll).json()['active'][0]['details'], notice['details'][1:])

    @patch('click_log_view.notifications._observe_changes')
    @patch('click_log_view.notifications.ch.query')
    def test_delivery_is_separate_for_each_user_and_checks_permissions(self, query, observe):
        existing, event = str(uuid4()), uuid4()
        rule = NotificationRule.objects.create(
            name='Общее', owner=self.owner, journal=self.journal, shared=True,
            start_second=100, existing_ids=[existing], filter=self.tree,
        )
        NotificationRule.objects.create(
            name='Личное', owner=self.owner, journal=self.journal, start_second=100, filter=self.tree,
        )
        self.client.force_login(self.reader)
        self.assertNotContains(self.client.get(reverse('notification_list')), 'Личное')
        self.assertEqual(self.client.get(reverse('notification_edit', args=[rule.pk])).status_code, 403)
        self.assertEqual(self.client.post(self.create, {'name': 'Общее', 'search': 'сбой', 'shared': 'on'}).status_code, 403)

        def result(sql, params=None):
            if params is None:
                return SimpleNamespace(result_rows=[(115,)])
            self.assertEqual(params['p0'], 'ошибка')
            self.assertIn('`_created_at` >= toDateTime({lower:UInt32})', sql)
            self.assertEqual(params['upper'], 110)
            if 'existing' in params:
                self.assertEqual(params['existing'], [existing])
            return SimpleNamespace(result_rows=[(event, 100)])

        query.side_effect = result
        events = self.client.post(self.poll).json()['events']
        self.assertEqual([item['rule'] for item in events], ['Общее'])
        journal_url = urlsplit(events[0]['url'])
        self.assertEqual(journal_url.path, reverse('journal_data', args=[self.journal.pk]))
        params = parse_qs(journal_url.query)
        self.assertEqual(params['sort'], ['-_created_at'])
        self.assertEqual(json.loads(params['filter'][0]), self.tree)
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.client.force_login(self.owner)
        self.assertEqual(len(self.client.post(self.poll).json()['events']), 2)

    @patch('click_log_view.notifications.EVENT_LIMIT', 2)
    @patch('click_log_view.notifications._observe_changes')
    @patch('click_log_view.notifications.ch.query')
    def test_poll_retries_errors_and_pages_events_in_the_same_second(self, query, observe):
        NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, start_second=100, filter=self.tree,
        )
        first, second, third = uuid4(), uuid4(), uuid4()
        now = SimpleNamespace(result_rows=[(115,)])
        query.side_effect = [
            now, ch.ClickHouseError('временная ошибка'),
            now, SimpleNamespace(result_rows=[(first, 101), (second, 101)]),
            now, SimpleNamespace(result_rows=[(third, 101)]),
            now,
        ]
        with self.assertLogs('click_log_view.notifications', level='WARNING'):
            self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.assertEqual(self.client.post(self.poll).json()['events'][0]['count'], 2)
        self.assertEqual(self.client.post(self.poll).json()['events'][0]['count'], 1)
        self.assertEqual(query.call_args.args[1]['after'], str(second))
        self.assertEqual(self.client.post(self.poll).json()['events'], [])

    @patch('click_log_view.notifications.ch.update_row')
    @patch('click_log_view.notifications._observe_changes')
    @patch('click_log_view.notifications.ch.query')
    def test_edit_notifies_when_record_enters_filter(self, query, observe, update):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, shared=True, start_second=100, filter=self.tree,
            detail_columns=['status', 'details'],
        )
        row_id = uuid4()
        edit = reverse('record_edit', args=[self.journal.pk, row_id])
        values = {'status': 'ок', 'details': 'описание'}
        self.journal.fields.create(name='details', label='Описание', type='string', position=1)

        def result(sql, params=None):
            if params is None:
                # Изменённая запись уже была в журнале до настройки правила.
                return SimpleNamespace(result_rows=[(115,)])
            if 'record_id' in params:
                self.assertEqual(params['record_id'], str(row_id))
                if values['status'] != params['p0']:
                    return SimpleNamespace(result_rows=[])
                result = (1,) if sql.startswith('SELECT 1') else (values['status'], values['details'])
                return SimpleNamespace(result_rows=[result])
            if 'lower' in params:
                return SimpleNamespace(result_rows=[])
            return SimpleNamespace(result_rows=[
                (values['status'], values['details'], None, self.owner.username, None, row_id),
            ])

        def save(journal, record_id, changes):
            self.assertEqual(record_id, row_id)
            values.update((column.name, value) for column, value in changes)

        query.side_effect = result
        update.side_effect = save
        self.assertEqual(self.client.post(edit, {**values, 'status': 'ошибка'}).status_code, 302)
        self.assertEqual(self.client.post(edit, {**values, 'details': 'новое описание'}).status_code, 302)
        self.assertEqual(self.client.post(edit, {**values, 'status': 'ок'}).status_code, 302)
        self.assertEqual(list(NotificationUpdate.objects.values_list('rule_id', 'row_id')), [(rule.pk, row_id)])

        self.client.force_login(self.reader)
        events = self.client.post(self.poll).json()['events']
        self.assertEqual([(event['kind'], event['count']) for event in events], [('updated', 1)])
        self.assertEqual([detail['value'] for detail in events[0]['details']], ['ошибка', 'описание'])
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.poll).json()['events'], [])

        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(edit, {**values, 'status': 'ошибка'}).status_code, 302)
        events = self.client.post(self.poll).json()['events']
        self.assertEqual([(event['kind'], event['count']) for event in events], [('updated', 2)])
        self.assertEqual(events[0]['details'][1]['value'], 'новое описание')

    @patch('click_log_view.notifications._observe_changes')
    @patch('click_log_view.notifications.ch.query')
    def test_poll_delivers_edit_once_even_if_row_is_also_in_insertion_window(self, query, observe):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, start_second=100, filter=self.tree,
        )
        row_id = uuid4()
        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=row_id)
        now = SimpleNamespace(result_rows=[(115,)])
        query.side_effect = [now, SimpleNamespace(result_rows=[(row_id, 101)]), now]
        events = self.client.post(self.poll).json()['events']
        self.assertEqual([(event['kind'], event['count']) for event in events], [('updated', 1)])
        self.assertEqual(self.client.post(self.poll).json()['events'], [])

    @patch('click_log_view.notifications.ch.enable_notification_tracking')
    @patch('click_log_view.notifications.ch.query')
    def test_external_edits_notify_only_on_entry_into_filter(self, query, enable_tracking):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, shared=True,
            start_second=100, filter=self.tree, detail_columns=['status'],
        )
        already_matching, changed = uuid4(), uuid4()
        second = 115
        edited = []
        pending = []

        def result(sql, params=None):
            if params is None:
                return SimpleNamespace(result_rows=[(second,)])
            if 'system.mutations' in sql:
                return SimpleNamespace(result_rows=pending)
            if '`_observation_time`' in sql:
                self.assertEqual(params['p0'], 'ошибка')
                return SimpleNamespace(result_rows=[
                    row for row in edited if params['lower'] <= row[1] < params['upper']
                ])
            if 'lower' in params:
                return SimpleNamespace(result_rows=[])
            return SimpleNamespace(result_rows=[(already_matching,)])

        query.side_effect = result
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        enable_tracking.assert_called_once_with(self.journal)
        self.assertTrue(NotificationMatch.objects.filter(rule=rule, row_id=already_matching).exists())
        edited = [(already_matching, 111, 1, 1, 'ошибка'), (changed, 112, 1, 1, 'ошибка')]
        second = 120
        pending = [(self.journal.table_name, 111)]
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        pending = []
        event, = self.client.post(self.poll).json()['events']
        self.assertEqual(event['count'], 1)
        self.assertEqual(event['details'][0]['value'], 'ошибка')
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.client.force_login(self.reader)
        self.assertEqual([item['kind'] for item in self.client.post(self.poll).json()['events']], ['updated'])
        self.assertEqual(self.client.post(self.poll).json()['events'], [])

        edited = [(changed, 116, 0, 1, 'ок')]
        second = 125
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        edited = [(changed, 121, 1, 1, 'ошибка')]
        second = 130
        self.assertEqual([item['count'] for item in self.client.post(self.poll).json()['events']], [1])
        self.assertEqual(list(NotificationUpdate.objects.values_list('row_id', flat=True)), [changed, changed])

    @patch('click_log_view.notifications.ch.query', side_effect=ch.ClickHouseError('нет соединения'))
    def test_notice_survives_navigation_and_reopens_only_for_new_events(self, query):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, shared=True,
            start_second=100, filter=self.tree,
        )
        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=uuid4())
        response = self.client.post(self.poll).json()
        self.assertEqual(len(response['events']), 1)
        notice, = response['active']
        self.assertEqual(notice['count'], 1)

        page = self.client.get(reverse('notification_list'))
        self.assertContains(page, 'id="notification-state"')
        self.assertContains(page, notice['dismiss_url'])
        self.assertEqual(self.client.get(self.poll).json()['active'], [notice])
        self.assertEqual(self.client.post(self.poll).json(), {'events': [], 'active': [notice]})

        self.client.force_login(self.reader)
        reader_notice, = self.client.post(self.poll).json()['active']
        self.client.post(notice['dismiss_url'], {'total': notice['total']})
        self.assertEqual(self.client.get(self.poll).json()['active'], [reader_notice])

        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.poll).json()['active'], [notice])
        self.assertEqual(self.client.post(notice['dismiss_url'], {'total': notice['total']}).status_code, 204)
        self.assertEqual(self.client.get(self.poll).json()['active'], [])
        self.assertEqual(self.client.post(self.poll).json()['active'], [])

        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=uuid4())
        reopened, = self.client.post(self.poll).json()['active']
        self.assertEqual((reopened['id'], reopened['total'], reopened['count']), (notice['id'], 2, 1))
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.poll).json()['active'], [reader_notice])

    @patch('click_log_view.notifications.ch.query', side_effect=ch.ClickHouseError('нет соединения'))
    def test_dismiss_from_stale_tab_keeps_new_events(self, query):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, start_second=100, filter=self.tree,
        )
        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=uuid4())
        stale, = self.client.post(self.poll).json()['active']
        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=uuid4())
        current, = self.client.post(self.poll).json()['active']
        self.assertEqual(current['count'], 2)

        self.assertEqual(self.client.post(stale['dismiss_url'], {'total': stale['total']}).status_code, 204)
        remaining, = self.client.get(self.poll).json()['active']
        self.assertEqual((remaining['total'], remaining['count']), (2, 1))
        self.assertEqual(self.client.post(remaining['dismiss_url'], {'total': remaining['total']}).status_code, 204)
        self.assertEqual(self.client.get(self.poll).json()['active'], [])

    @patch('click_log_view.notifications.ch.query', side_effect=ch.ClickHouseError('нет соединения'))
    def test_dismiss_all_closes_only_current_users_notices(self, query):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, shared=True,
            start_second=100, filter=self.tree,
        )
        created = NotificationNotice.objects.create(rule=rule, user=self.owner, kind='created', total=3)
        updated = NotificationNotice.objects.create(rule=rule, user=self.owner, kind='updated', total=2)
        other = NotificationNotice.objects.create(rule=rule, user=self.reader, kind='updated', total=1)
        dismiss_all = reverse('notification_dismiss_all')
        self.assertContains(self.client.get(reverse('notification_list')), 'Закрыть все')
        self.assertEqual(self.client.get(dismiss_all).status_code, 405)

        response = self.client.post(dismiss_all)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(dict(response.json()['dismissed']), {created.pk: 3, updated.pk: 2})
        self.assertEqual(self.client.get(self.poll).json()['active'], [])

        NotificationUpdate.objects.create(rule=rule, revision=rule.revision, row_id=uuid4())
        event, = self.client.post(self.poll).json()['active']
        self.assertEqual((event['id'], event['total'], event['count']), (updated.pk, 3, 1))
        self.client.force_login(self.reader)
        event, = self.client.get(self.poll).json()['active']
        self.assertEqual((event['id'], event['count']), (other.pk, 1))
