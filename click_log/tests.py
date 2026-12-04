from django.conf import settings
from django.test import Client, SimpleTestCase
from django.urls import reverse


class InterfaceLanguageTests(SimpleTestCase):
    def test_russian_is_the_default_even_with_an_english_browser(self):
        response = self.client.get(reverse('login'), HTTP_ACCEPT_LANGUAGE='en-US,en;q=0.9')

        self.assertEqual(response.headers['Content-Language'], 'ru')
        self.assertContains(response, '<html lang="ru">')
        self.assertContains(response, 'Войти')
        self.assertContains(response, 'data-theme-picker')
        self.assertContains(response, 'name="language" value="en"')

    def test_language_switch_preserves_query_and_localizes_the_browser_catalog(self):
        client = Client(enforce_csrf_checks=True)
        next_url = reverse('login') + '?next=%2Fdashboard%2F'
        client.get(next_url)
        csrf = client.cookies[settings.CSRF_COOKIE_NAME].value
        url = reverse('set_language')

        response = client.post(url, {'language': 'en', 'next': next_url, 'csrfmiddlewaretoken': csrf})
        self.assertRedirects(response, next_url, fetch_redirect_response=False)

        response = client.get(next_url)
        self.assertEqual(response.headers['Content-Language'], 'en')
        self.assertContains(response, '<html lang="en">')
        self.assertContains(response, 'Sign in')
        self.assertContains(response, 'Switch to Russian')
        self.assertContains(client.get(reverse('javascript_catalog')), 'Could not refresh data.')

        client.post(url, {'language': 'ru', 'next': next_url, 'csrfmiddlewaretoken': csrf})
        self.assertContains(client.get(next_url), 'Войти')
