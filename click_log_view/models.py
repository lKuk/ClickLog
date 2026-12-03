from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.db import models

DEFAULT_PAGE_SIZE = 50

IDENT_RE = r'^[A-Za-z][A-Za-z0-9_]{0,62}$'
ident_validator = RegexValidator(
    IDENT_RE,
    'Только латинские буквы, цифры и «_», первый символ — буква, не длиннее 63 символов.',
)


class FieldType(models.TextChoices):
    STRING = 'string', 'Строка'
    TEXT = 'text', 'Многострочный текст'
    INT = 'int', 'Целое число'
    FLOAT = 'float', 'Дробное число'
    DECIMAL = 'decimal', 'Денежное (2 знака)'
    BOOL = 'bool', 'Да / Нет'
    DATE = 'date', 'Дата'
    DATETIME = 'datetime', 'Дата и время'
    CHOICE = 'choice', 'Выбор из списка'
    EMAIL = 'email', 'E-mail'
    URL = 'url', 'Ссылка (URL)'
    UUID = 'uuid', 'UUID'


# Базовые типы ClickHouse для каждого пользовательского типа
CH_TYPES = {
    FieldType.STRING: 'String',
    FieldType.TEXT: 'String',
    FieldType.INT: 'Int64',
    FieldType.FLOAT: 'Float64',
    FieldType.DECIMAL: 'Decimal(18, 2)',
    FieldType.BOOL: 'Bool',
    FieldType.DATE: 'Date32',
    FieldType.DATETIME: 'DateTime',
    FieldType.CHOICE: 'String',
    FieldType.EMAIL: 'String',
    FieldType.URL: 'String',
    FieldType.UUID: 'UUID',
}

STRING_TYPES = {FieldType.STRING, FieldType.TEXT, FieldType.CHOICE, FieldType.EMAIL, FieldType.URL}
NUMERIC_TYPES = {FieldType.INT, FieldType.FLOAT, FieldType.DECIMAL}
TEMPORAL_TYPES = {FieldType.DATE, FieldType.DATETIME}


def ch_column_type(ftype, nullable):
    base = CH_TYPES[ftype]
    if ftype == FieldType.CHOICE:
        return 'LowCardinality(Nullable(String))' if nullable else 'LowCardinality(String)'
    return f'Nullable({base})' if nullable else base


class Journal(models.Model):
    name = models.CharField('Название', max_length=200)
    table_name = models.CharField(
        'Имя таблицы в ClickHouse', max_length=63, unique=True, validators=[ident_validator],
        help_text='Латиница, цифры и «_». Если не заполнить, будет сформировано из названия.',
    )
    description = models.TextField('Описание', blank=True)
    is_public = models.BooleanField('Доступен всем пользователям на просмотр', default=False)
    page_size = models.PositiveIntegerField(
        'Строк на странице по умолчанию', default=DEFAULT_PAGE_SIZE,
        validators=[MinValueValidator(5), MaxValueValidator(1000)],
    )
    default_sort = models.CharField('Сортировка по умолчанию', max_length=200, default='-_created_at')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='created_journals')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Журнал'
        verbose_name_plural = 'Журналы'

    def __str__(self):
        return self.name


class Field(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='fields')
    label = models.CharField('Заголовок', max_length=200)
    name = models.CharField('Имя столбца', max_length=63, validators=[ident_validator],
                            help_text='Латиница, цифры и «_». Если не заполнить, будет сформировано из заголовка.')
    type = models.CharField('Тип данных', max_length=20, choices=FieldType.choices, default=FieldType.STRING)
    choices = models.TextField('Варианты выбора', blank=True, help_text='По одному варианту в строке.')
    nullable = models.BooleanField('Может быть пустым (NULL)', default=True)
    required = models.BooleanField('Обязательно для заполнения', default=False)
    default_value = models.CharField('Значение по умолчанию', max_length=500, blank=True,
                                     help_text='Для дат можно указать today / now.')
    help_text = models.CharField('Подсказка', max_length=300, blank=True)
    show_in_list = models.BooleanField('Показывать в таблице', default=True)
    searchable = models.BooleanField('Участвует в быстром поиске', default=True)
    position = models.IntegerField('Порядок', default=0)

    class Meta:
        ordering = ['position', 'id']
        unique_together = [('journal', 'name')]
        verbose_name = 'Поле'
        verbose_name_plural = 'Поля'

    def __str__(self):
        return f'{self.label} ({self.name})'

    @property
    def ch_type(self):
        return ch_column_type(self.type, self.nullable)

    @property
    def choice_list(self):
        return [c.strip() for c in self.choices.splitlines() if c.strip()]


class JournalAccess(models.Model):
    VIEW, EDIT = 'view', 'edit'
    LEVELS = [(VIEW, 'Просмотр'), (EDIT, 'Просмотр и редактирование')]

    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='access')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='journal_access')
    level = models.CharField(max_length=10, choices=LEVELS, default=VIEW)

    class Meta:
        unique_together = [('journal', 'user')]


class SavedView(models.Model):
    """Сохранённые настройки записей или сводной таблицы журнала."""

    class Kind(models.TextChoices):
        RECORDS = 'records', 'Записи'
        PIVOT = 'pivot', 'Статистика'

    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='saved_views')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='saved_views')
    kind = models.CharField('Раздел', max_length=7, choices=Kind.choices, default=Kind.RECORDS)
    name = models.CharField('Название', max_length=200)
    query = models.TextField(blank=True)
    shared = models.BooleanField('Доступно всем пользователям журнала', default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['journal', 'user', 'name'],
                                    condition=models.Q(kind='pivot'), name='unique_pivot_view_name'),
        ]


class DefaultSavedView(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=7, choices=SavedView.Kind.choices)
    view = models.ForeignKey(SavedView, on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['journal', 'user', 'kind'], name='unique_default_saved_view'),
        ]


class JournalBoard(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    widgets = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['journal', 'user'], name='unique_user_journal_board'),
        ]


class DashboardLayout(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    widget_order = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=0)
