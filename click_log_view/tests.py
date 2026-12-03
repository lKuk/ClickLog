from django.template.loader import render_to_string
from django.test import SimpleTestCase

from .board import _pie_layout


class PieWidgetColorTests(SimpleTestCase):
    def test_each_sector_shows_the_gradient_up_to_its_value(self):
        points = [{'value': '40'}, {'value': '100'}]
        card = {
            'points': points, 'color_start': '#000000', 'color_end': '#0000ff',
            **_pie_layout(points, [0.4, 1], [40, 100], '#000000', '#0000ff'),
        }

        self.assertEqual([point['color'] for point in points], ['#000066', '#0000ff'])
        self.assertEqual(card['pie_gradient'].count('#000000 '), 2)
        html = render_to_string('journals/_widget_pie.html', {'card': card})
        self.assertIn('linear-gradient(to right, #000000, #000066)', html)
        self.assertIn('linear-gradient(to right, #000000, #0000ff)', html)

    def test_solid_color_is_used_in_all_sectors(self):
        points = [{}, {}]
        layout = _pie_layout(points, [1, 1], [10, 10], '#ffffff')

        self.assertEqual([point['color'] for point in points], ['#ffffff', '#ffffff'])
        self.assertEqual(layout['pie_gradient'].count('var(--border-strong)'), 2)

    def test_single_sector_shows_both_colors_across_the_whole_ring(self):
        layout = _pie_layout([{}], [1], [10], '#123456', '#abcdef')

        self.assertEqual(layout['pie_gradient'], '#123456 0.00000000%, #abcdef 100.00000000%')

    def test_equal_gradient_colors_keep_the_selected_color(self):
        points = [{}, {}]
        layout = _pie_layout(points, [1, 1], [10, 10], '#1234AB', '#1234ab')

        self.assertEqual([point['color'] for point in points], ['#1234ab', '#1234ab'])
        self.assertEqual(layout['pie_gradient'].count('var(--border-strong)'), 2)
