from django.template.loader import render_to_string
from django.test import SimpleTestCase

from .board import WIDGET_PALETTES, WidgetForm, _pie_layout, gradient_stops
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
