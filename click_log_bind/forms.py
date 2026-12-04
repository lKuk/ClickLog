from django import forms
from django.utils.translation import gettext, gettext_lazy

from click_log_view.models import Journal

from .catalog import validate_setting
from .ingest import compatible, needs_value


class InstanceForm(forms.Form):
    name = forms.CharField(label=gettext_lazy('Название экземпляра'), max_length=200)

    def __init__(self, *args, package, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.package = package
        self.saved_settings = instance.settings if instance else {}
        self.initial['name'] = instance.name if instance else gettext(package.name)
        if package.error:
            return
        for key, spec in package.settings.items():
            name = f'setting_{key}'
            initial = self.saved_settings.get(key, spec.get('default'))
            self.fields[name] = self.make_setting_field(spec, key)
            if spec['type'] != 'secret':
                self.initial[name] = initial

    def make_setting_field(self, spec, key):
        kind = spec['type']
        description = spec.get('description')
        common = {'label': gettext(spec['label']), 'help_text': gettext(description) if description else '',
                  'required': spec['required'] and 'default' not in spec}
        if kind == 'secret':
            if key in self.saved_settings:
                common.update(required=False, help_text=gettext('Оставьте пустым, чтобы сохранить текущее значение.'))
            return forms.CharField(widget=forms.PasswordInput, strip=False, **common)
        if 'choices' in spec or kind == 'boolean':
            options = spec.get('choices', [True, False])
            labels = {True: gettext('Да'), False: gettext('Нет')} if kind == 'boolean' else {}
            return forms.TypedChoiceField(choices=[('', '—')] + [(value, labels.get(value, value)) for value in options],
                                          coerce={str(value): value for value in options}.__getitem__,
                                          empty_value=None, **common)
        if kind in ('integer', 'number'):
            field_class = forms.IntegerField if kind == 'integer' else forms.FloatField
            return field_class(min_value=spec.get('min'), max_value=spec.get('max'), **common)
        return forms.CharField(strip=False, **common)

    def clean(self):
        cleaned = super().clean()
        values = {}
        for key, spec in (self.package.settings or {}).items():
            name = f'setting_{key}'
            if name not in cleaned:
                continue
            value = cleaned[name]
            if value in ('', None):
                if spec['type'] == 'secret' and key in self.saved_settings:
                    value = self.saved_settings[key]
                elif 'default' in spec:
                    value = spec['default']
                else:
                    continue
            try:
                validate_setting(spec, value)
                values[key] = value
            except ValueError as exc:
                self.add_error(name, str(exc))
        cleaned['settings'] = values
        return cleaned


class JournalForm(forms.Form):
    journal = forms.ModelChoiceField(label=gettext_lazy('Журнал'), queryset=Journal.objects.all(), required=False,
                                    empty_label=gettext_lazy('Без журнала'))


class MappingForm(forms.Form):
    def __init__(self, *args, journal, instance, sources, pending, **kwargs):
        super().__init__(*args, **kwargs)
        self.journal = journal
        self.columns = list(journal.fields.all()) if journal else []
        for column in self.columns:
            name = f'column_{column.pk}'
            choices = [('', '—')]
            for key, spec in sources.items():
                if compatible(spec, column):
                    suffix = gettext(' · ожидает подтверждения') if key in pending else ''
                    choices.append((key, f'{spec["label"]}{suffix}'))
            existing = instance.mapping.get(str(column.pk)) if instance.journal_id == journal.pk else None
            if existing and existing not in dict(choices):
                label = sources[existing]['label'] if existing in sources else gettext('Поле интеграции')
                choices.append((existing, gettext('%(label)s · недоступно') % {'label': label}))
            self.fields[name] = forms.ChoiceField(
                label=column.label, choices=choices, required=needs_value(column),
                help_text=column.get_type_display(), initial=existing,
            )
            self.fields[name].valid_sources = {key for key, spec in sources.items() if compatible(spec, column)}

    def clean(self):
        cleaned = super().clean()
        mapping = {}
        for column in self.columns:
            name = f'column_{column.pk}'
            key = cleaned.get(name)
            if key:
                if key not in self.fields[name].valid_sources:
                    self.add_error(name, gettext('Выберите совместимое поле интеграции.'))
                else:
                    mapping[str(column.pk)] = key
        cleaned['mapping'] = mapping
        return cleaned
