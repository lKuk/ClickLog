from datetime import date, datetime

from django import forms
from django.utils.translation import gettext, gettext_lazy

from .models import Field, FieldType, Journal
from .schema import SYSTEM_COLUMNS, make_identifier, parse_value

RESERVED_NAMES = {c.name for c in SYSTEM_COLUMNS}


class JournalForm(forms.ModelForm):
    class Meta:
        model = Journal
        fields = [
            'name', 'table_name', 'description', 'is_public', 'allow_manual_records',
            'allow_record_delete', 'allow_csv_import', 'allow_csv_export', 'page_size', 'default_sort',
        ]
        widgets = {'description': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['table_name'].required = False
        cols = list(self.instance.fields.all()) if self.instance.pk else []
        choices = []
        for name, label in [(f.name, f.label) for f in cols] + [(c.name, c.label) for c in SYSTEM_COLUMNS]:
            choices += [(f'-{name}', gettext('%(label)s — по убыванию') % {'label': label}), (name, gettext('%(label)s — по возрастанию') % {'label': label})]
        self.fields['default_sort'] = forms.ChoiceField(label=gettext('Сортировка по умолчанию'), choices=choices)

    def clean_table_name(self):
        name = self.cleaned_data.get('table_name') or make_identifier(self.cleaned_data.get('name', ''), 'j')
        base, i = name, 2
        while Journal.objects.filter(table_name__iexact=name).exclude(pk=self.instance.pk).exists():
            if self.cleaned_data.get('table_name') and name == self.cleaned_data['table_name']:
                raise forms.ValidationError(gettext('Журнал с такой таблицей уже есть.'))
            name = f'{base[:59]}_{i}'
            i += 1
        return name


class FieldForm(forms.ModelForm):
    class Meta:
        model = Field
        fields = ['label', 'name', 'type', 'choices', 'nullable', 'required', 'default_value', 'help_text',
                  'show_in_list', 'searchable']
        widgets = {'choices': forms.Textarea(attrs={'rows': 5})}

    def __init__(self, *args, journal, **kwargs):
        self.journal = journal
        super().__init__(*args, **kwargs)
        self.fields['name'].required = False
        if not self.instance.pk:
            self.fields['name'].widget.attrs['placeholder'] = gettext('сформируется из заголовка')

    def clean_name(self):
        name = self.cleaned_data.get('name') or make_identifier(self.cleaned_data.get('label', ''))
        if name in RESERVED_NAMES:
            raise forms.ValidationError(gettext('Это имя зарезервировано системой.'))
        if Field.objects.filter(journal=self.journal, name__iexact=name).exclude(pk=self.instance.pk).exists():
            if self.cleaned_data.get('name'):
                raise forms.ValidationError(gettext('Столбец с таким именем уже есть.'))
            base, i = name, 2
            while Field.objects.filter(journal=self.journal, name__iexact=name).exclude(pk=self.instance.pk).exists():
                name = f'{base[:59]}_{i}'
                i += 1
        return name

    def clean(self):
        data = super().clean()
        ftype = data.get('type')
        choices = [c.strip() for c in (data.get('choices') or '').splitlines() if c.strip()]
        if ftype == FieldType.CHOICE and not choices:
            self.add_error('choices', gettext('Укажите хотя бы один вариант.'))
        default = (data.get('default_value') or '').strip()
        if default and ftype and not (ftype in (FieldType.DATE, FieldType.DATETIME) and default in ('today', 'now')):
            try:
                parse_value(ftype, default, choices, strict=True)
            except ValueError as e:
                self.add_error('default_value', str(e))
        return data


# ---------------------------------------------------------------- форма записи журнала

BOOL_CHOICES = [('1', gettext_lazy('Да')), ('0', gettext_lazy('Нет'))]


def _form_field(f, empty_choice_label):
    common = {'label': f.label, 'required': f.required, 'help_text': f.help_text}
    t = f.type
    if t == FieldType.TEXT:
        return forms.CharField(widget=forms.Textarea(attrs={'rows': 4}), **common)
    if t == FieldType.INT:
        return forms.IntegerField(min_value=-2 ** 63, max_value=2 ** 63 - 1, **common)
    if t == FieldType.FLOAT:
        return forms.FloatField(**common)
    if t == FieldType.DECIMAL:
        return forms.DecimalField(max_digits=18, decimal_places=2, **common)
    if t == FieldType.BOOL:
        return forms.TypedChoiceField(
            choices=[('', empty_choice_label)] + BOOL_CHOICES,
            coerce=lambda v: v == '1', empty_value=None, **common)
    if t == FieldType.DATE:
        return forms.DateField(widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'), **common)
    if t == FieldType.DATETIME:
        return forms.DateTimeField(
            widget=forms.DateTimeInput(attrs={'type': 'datetime-local', 'step': 1}, format='%Y-%m-%dT%H:%M:%S'),
            **common)
    if t == FieldType.CHOICE:
        return forms.ChoiceField(choices=[('', empty_choice_label)] + [(c, c) for c in f.choice_list], **common)
    if t == FieldType.EMAIL:
        return forms.EmailField(**common)
    if t == FieldType.URL:
        return forms.URLField(assume_scheme='https', **common)
    if t == FieldType.UUID:
        return forms.UUIDField(**common)
    return forms.CharField(max_length=10000, **common)


def default_initial(f):
    v = (f.default_value or '').strip()
    if not v:
        return None
    if f.type == FieldType.DATE and v == 'today':
        return date.today()
    if f.type == FieldType.DATETIME and v in ('now', 'today'):
        return datetime.now().replace(microsecond=0)
    try:
        value = parse_value(f.type, v, f.choice_list)
    except ValueError:
        return None
    if f.type == FieldType.BOOL:
        return '1' if value else '0'
    return value


class RecordForm(forms.Form):
    def __init__(self, *args, journal_fields, empty_choice_label='—', **kwargs):
        super().__init__(*args, **kwargs)
        self.journal_fields = journal_fields
        for f in journal_fields:
            self.fields[f.name] = _form_field(f, empty_choice_label)
            self.fields[f.name].field_type = f.type


class RecordDialogSizeForm(forms.Form):
    width = forms.IntegerField(min_value=1, max_value=32767)
    height = forms.IntegerField(min_value=1, max_value=32767)


class ImportForm(forms.Form):
    file = forms.FileField(label=gettext_lazy('Файл CSV'))
    delimiter = forms.ChoiceField(label=gettext_lazy('Разделитель'), choices=[
        ('auto', gettext_lazy('Определить автоматически')), (';', gettext_lazy('Точка с запятой ( ; )')), (',', gettext_lazy('Запятая ( , )')),
        ('\t', gettext_lazy('Табуляция')), ('|', gettext_lazy('Вертикальная черта ( | )'))])
    encoding = forms.ChoiceField(label=gettext_lazy('Кодировка'), choices=[
        ('auto', gettext_lazy('Определить автоматически')), ('utf-8-sig', 'UTF-8'), ('cp1251', 'Windows-1251')])
