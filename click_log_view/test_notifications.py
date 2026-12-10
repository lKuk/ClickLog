import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import ch
from .models import Journal, JournalAccess, NotificationRule, NotificationUpdate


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
        query.side_effect = [SimpleNamespace(result_rows=[]), SimpleNamespace(result_rows=[(100, [existing])])]
        self.assertContains(self.client.get(self.create, {'filter': json.dumps(self.tree)}), 'notification-filter-client')
        response = self.client.post(self.create, {'name': 'Ошибки', 'filter': json.dumps(self.tree)})
        self.assertRedirects(response, reverse('notification_list'))
        rule = NotificationRule.objects.get()
        self.assertEqual(rule.filter, self.tree)
        self.assertEqual(rule.existing_ids, [existing])
        enable_tracking.assert_called_once_with(self.journal)
        edit = reverse('notification_edit', args=[rule.pk])
        self.assertContains(self.client.get(edit), '"op": "eq"')
        self.assertRedirects(self.client.post(edit, {'name': 'Сбои', 'filter': json.dumps(self.tree)}),
                             reverse('notification_list'))
        rule.refresh_from_db()
        self.assertEqual((rule.name, rule.start_second, rule.revision), ('Сбои', 100, 0))
        query.side_effect = [SimpleNamespace(result_rows=[]), SimpleNamespace(result_rows=[(120, [])])]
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
    def test_delivery_is_separate_for_each_user_and_checks_permissions(self, query):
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
    @patch('click_log_view.notifications.ch.query')
    def test_poll_retries_errors_and_pages_events_in_the_same_second(self, query):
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
    @patch('click_log_view.notifications.ch.query')
    def test_edit_notifies_when_record_enters_filter(self, query, update):
        rule = NotificationRule.objects.create(
            name='Сбои', owner=self.owner, journal=self.journal, shared=True, start_second=100, filter=self.tree,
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
                return SimpleNamespace(result_rows=[(1,)] if values['status'] == params['p0'] else [])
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
        self.assertEqual(self.client.post(self.poll).json()['events'], [])
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.poll).json()['events'], [])

        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(edit, {**values, 'status': 'ошибка'}).status_code, 302)
        events = self.client.post(self.poll).json()['events']
        self.assertEqual([(event['kind'], event['count']) for event in events], [('updated', 2)])

    @patch('click_log_view.notifications.ch.query')
    def test_poll_delivers_edit_once_even_if_row_is_also_in_insertion_window(self, query):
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
