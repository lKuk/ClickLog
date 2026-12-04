"""
Настройки ClickLog.

Метаданные (пользователи, журналы, описания полей) хранятся в SQLite,
данные журналов — в ClickHouse.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-e-d^o5#f@z)f3*xz)=@-&y1dm#!d@)6azdgd5-r!-)vql&&+=p',
)
DEBUG = os.environ.get('DJANGO_DEBUG', '1') == '1'
ALLOWED_HOSTS = os.environ.get('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'accounts',
    'click_log_view',
    'click_log_bind',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'click_log.middleware.interface_language',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'click_log.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'click_log_view.context_processors.navigation',
            ],
        },
    },
]

WSGI_APPLICATION = 'click_log.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# Подключение к ClickHouse (HTTP-интерфейс)
CLICKHOUSE = {
    'HOST': os.environ.get('CLICKHOUSE_HOST', 'localhost'),
    'PORT': int(os.environ.get('CLICKHOUSE_PORT', '8123')),
    'USER': os.environ.get('CLICKHOUSE_USER', 'default'),
    'PASSWORD': os.environ.get('CLICKHOUSE_PASSWORD', '111111'),
    'DATABASE': os.environ.get('CLICKHOUSE_DATABASE', 'click_log'),
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 6}},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'ru'
LANGUAGES = [('ru', 'Русский'), ('en', 'English')]
LOCALE_PATHS = [BASE_DIR / 'locale']
TIME_ZONE = os.environ.get('DJANGO_TIME_ZONE', 'Europe/Moscow')
USE_I18N = True
USE_TZ = False

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'login'

DATA_UPLOAD_MAX_NUMBER_FIELDS = 20000
EXPORT_MAX_ROWS = 1_000_000

INTEGRATION_ROOT = BASE_DIR / 'integrations'
INTEGRATION_STATE_DIR = BASE_DIR / '.integration_state'
