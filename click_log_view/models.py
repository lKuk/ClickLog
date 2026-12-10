from django.conf import settings
from django.utils.translation import gettext_lazy
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.db import models

DEFAULT_PAGE_SIZE = 50

IDENT_RE = r'^[A-Za-z][A-Za-z0-9_]{0,62}$'
ident_validator = RegexValidator(
    IDENT_RE,
    gettext_lazy('Только латинские буквы, цифры и «_», первый символ — буква, не длиннее 63 символов.'),
)


class FieldType(models.TextChoices):
    STRING = 'string', gettext_lazy('Строка')
    TEXT = 'text', gettext_lazy('Многострочный текст')
    INT = 'int', gettext_lazy('Целое число')
    FLOAT = 'float', gettext_lazy('Дробное число')
    DECIMAL = 'decimal', gettext_lazy('Денежное (2 знака)')
    BOOL = 'bool', gettext_lazy('Да / Нет')
    DATE = 'date', gettext_lazy('Дата')
    DATETIME = 'datetime', gettext_lazy('Дата и время')
    CHOICE = 'choice', gettext_lazy('Выбор из списка')
    EMAIL = 'email', 'E-mail'
    URL = 'url', gettext_lazy('Ссылка (URL)')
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
    name = models.CharField(gettext_lazy('Название'), max_length=200)
    table_name = models.CharField(
        gettext_lazy('Имя таблицы в ClickHouse'), max_length=63, unique=True, validators=[ident_validator],
        help_text=gettext_lazy('Латиница, цифры и «_». Если не заполнить, будет сформировано из названия.'),
    )
    description = models.TextField(gettext_lazy('Описание'), blank=True)
    is_public = models.BooleanField(gettext_lazy('Доступен всем пользователям на просмотр'), default=False)
    allow_manual_records = models.BooleanField(gettext_lazy('Разрешить добавлять записи вручную'), default=True)
    allow_record_delete = models.BooleanField(gettext_lazy('Разрешить удаление записей'), default=False)
    allow_csv_import = models.BooleanField(gettext_lazy('Разрешить импорт из CSV'), default=True)
    allow_csv_export = models.BooleanField(gettext_lazy('Разрешить экспорт в CSV'), default=True)
    page_size = models.PositiveIntegerField(
        gettext_lazy('Строк на странице по умолчанию'), default=DEFAULT_PAGE_SIZE,
        validators=[MinValueValidator(5), MaxValueValidator(1000)],
    )
    default_sort = models.CharField(gettext_lazy('Сортировка по умолчанию'), max_length=200, default='-_created_at')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='created_journals')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = gettext_lazy('Журнал')
        verbose_name_plural = gettext_lazy('Журналы')

    def __str__(self):
        return self.name


class Field(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='fields')
    label = models.CharField(gettext_lazy('Заголовок'), max_length=200)
    name = models.CharField(gettext_lazy('Имя столбца'), max_length=63, validators=[ident_validator],
                            help_text=gettext_lazy('Латиница, цифры и «_». Если не заполнить, будет сформировано из заголовка.'))
    type = models.CharField(gettext_lazy('Тип данных'), max_length=20, choices=FieldType.choices, default=FieldType.STRING)
    choices = models.TextField(gettext_lazy('Варианты выбора'), blank=True, help_text=gettext_lazy('По одному варианту в строке.'))
    nullable = models.BooleanField(gettext_lazy('Может быть пустым (NULL)'), default=True)
    required = models.BooleanField(gettext_lazy('Обязательно для заполнения'), default=False)
    default_value = models.CharField(gettext_lazy('Значение по умолчанию'), max_length=500, blank=True,
                                     help_text=gettext_lazy('Для дат можно указать today / now.'))
    help_text = models.CharField(gettext_lazy('Подсказка'), max_length=300, blank=True)
    show_in_list = models.BooleanField(gettext_lazy('Показывать в таблице'), default=True)
    searchable = models.BooleanField(gettext_lazy('Участвует в быстром поиске'), default=True)
    position = models.IntegerField(gettext_lazy('Порядок'), default=0)

    class Meta:
        ordering = ['position', 'id']
        unique_together = [('journal', 'name')]
        verbose_name = gettext_lazy('Поле')
        verbose_name_plural = gettext_lazy('Поля')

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
    LEVELS = [(VIEW, gettext_lazy('Просмотр')), (EDIT, gettext_lazy('Просмотр и редактирование'))]

    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='access')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='journal_access')
    level = models.CharField(max_length=10, choices=LEVELS, default=VIEW)

    class Meta:
        unique_together = [('journal', 'user')]


class SavedView(models.Model):
    """Сохранённые настройки записей, статистики или фильтров журнала."""

    class Kind(models.TextChoices):
        RECORDS = 'records', gettext_lazy('Записи')
        PIVOT = 'pivot', gettext_lazy('Статистика')
        FILTERS = 'filters', gettext_lazy('Фильтры')

    journal = models.ForeignKey(Journal, on_delete=models.CASCADE, related_name='saved_views')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='saved_views')
    kind = models.CharField(gettext_lazy('Раздел'), max_length=7, choices=Kind.choices, default=Kind.RECORDS)
    name = models.CharField(gettext_lazy('Название'), max_length=200)
    query = models.TextField(blank=True)
    shared = models.BooleanField(gettext_lazy('Доступно всем пользователям журнала'), default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['journal', 'user', 'name'],
                                    condition=models.Q(kind='pivot'), name='unique_pivot_view_name'),
            models.UniqueConstraint(fields=['journal', 'user', 'name'],
                                    condition=models.Q(kind='filters'), name='unique_filter_view_name'),
        ]


class DefaultSavedView(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=7, choices=[
        (kind.value, kind.label) for kind in (SavedView.Kind.RECORDS, SavedView.Kind.PIVOT)
    ])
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


class RecordDialogSize(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    width = models.PositiveSmallIntegerField()
    height = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['journal', 'user'], name='unique_record_dialog_size'),
        ]


class NotificationRule(models.Model):
    journal = models.ForeignKey(Journal, on_delete=models.CASCADE)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=200)
    search = models.CharField(max_length=500, blank=True)
    filter = models.JSONField(null=True, blank=True)
    detail_columns = models.JSONField(default=list, blank=True)
    shared = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)
    start_second = models.PositiveBigIntegerField()
    existing_ids = models.JSONField(default=list)
    observed_second = models.PositiveBigIntegerField(null=True)
    observed_row_id = models.UUIDField(null=True)
    observation_version = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ['name', 'pk']


class NotificationCursor(models.Model):
    rule = models.ForeignKey(NotificationRule, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    second = models.PositiveBigIntegerField()
    row_id = models.UUIDField(null=True)
    last_update_id = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['rule', 'user', 'revision'], name='unique_notification_cursor'),
        ]


class NotificationUpdate(models.Model):
    rule = models.ForeignKey(NotificationRule, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    row_id = models.UUIDField()
    details = models.JSONField(default=list, blank=True)

    class Meta:
        indexes = [models.Index(fields=['rule', 'revision', 'row_id'])]


class NotificationMatch(models.Model):
    rule = models.ForeignKey(NotificationRule, on_delete=models.CASCADE)
    row_id = models.UUIDField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['rule', 'row_id'], name='unique_notification_match'),
        ]


class NotificationNotice(models.Model):
    class Kind(models.TextChoices):
        CREATED = 'created', gettext_lazy('Новые записи')
        UPDATED = 'updated', gettext_lazy('Изменённые записи')

    rule = models.ForeignKey(NotificationRule, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=7, choices=Kind.choices)
    total = models.PositiveBigIntegerField()
    dismissed = models.PositiveBigIntegerField(default=0)
    details = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['rule', 'user', 'kind'], name='unique_notification_notice'),
        ]
