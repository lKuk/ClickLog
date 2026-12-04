from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .board import WIDGET_PALETTES, WidgetForm, _pie_layout, gradient_stops
from .models import DashboardLayout, Journal, JournalBoard
from .schema import SYSTEM_COLUMNS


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
