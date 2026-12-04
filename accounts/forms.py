from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.utils.translation import gettext, gettext_lazy

User = get_user_model()


class UserForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['username', 'last_name', 'first_name', 'email', 'is_active', 'is_superuser']
        labels = {
            'username': gettext_lazy('Логин'),
            'is_active': gettext_lazy('Активен (может входить в систему)'),
            'is_superuser': gettext_lazy('Администратор'),
        }
        help_texts = {
            'username': gettext_lazy('Буквы, цифры и символы @ . + - _'),
            'is_active': '',
            'is_superuser': gettext_lazy('Управляет пользователями и журналами, имеет полный доступ ко всем журналам.'),
        }

    def __init__(self, *args, current_user=None, **kwargs):
        self.current_user = current_user
        super().__init__(*args, **kwargs)

    def clean(self):
        data = super().clean()
        if self.instance.pk and self.instance.pk == getattr(self.current_user, 'pk', None):
            if not data.get('is_active'):
                self.add_error('is_active', gettext('Нельзя заблокировать самого себя.'))
            if not data.get('is_superuser'):
                self.add_error('is_superuser', gettext('Нельзя снять права администратора с самого себя.'))
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_staff = user.is_superuser  # доступ к стандартной админке Django
        if commit:
            user.save()
        return user


class UserCreateForm(UserForm):
    password1 = forms.CharField(
        label=gettext_lazy('Пароль'), strip=False, widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )
    password2 = forms.CharField(
        label=gettext_lazy('Пароль ещё раз'), strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
    )

    def clean_password2(self):
        p1, p2 = self.cleaned_data.get('password1'), self.cleaned_data.get('password2')
        if p1 and p2 and p1 != p2:
            raise forms.ValidationError(gettext('Пароли не совпадают.'))
        return p2

    def _post_clean(self):
        super()._post_clean()
        password = self.cleaned_data.get('password2')
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except forms.ValidationError as e:
                self.add_error('password2', e)

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data['password1'])
        if commit:
            user.save()
        return user
