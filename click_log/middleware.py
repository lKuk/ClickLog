from django.conf import settings
from django.utils import translation
from django.utils.cache import patch_vary_headers


def interface_language(get_response):
    languages = dict(settings.LANGUAGES)

    def middleware(request):
        language = request.COOKIES.get(settings.LANGUAGE_COOKIE_NAME)
        if language not in languages:
            language = settings.LANGUAGE_CODE
        request.LANGUAGE_CODE = language
        with translation.override(language):
            response = get_response(request)
        response.headers.setdefault('Content-Language', language)
        patch_vary_headers(response, ('Cookie',))
        return response

    return middleware
