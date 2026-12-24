import hashlib

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, UserCreationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.utils.translation import gettext_lazy as _


MAX_USERNAME_LENGTH = 30
# Wrong passwords for one name before it has to wait.
MAX_FAILED_LOGINS = 10
FAILED_LOGIN_SECONDS = 15 * 60

PASSWORD_HELP = _('At least 8 characters. Not only numbers, and nothing easy to guess.')


class LoginForm(AuthenticationForm):
    error_messages = {
        **AuthenticationForm.error_messages,
        'invalid_login': _('The username or the password is not right. Check both and try again.'),
        'too_many': _('Too many wrong passwords for this username. Wait 15 minutes and try again.'),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = _('Username')
        self.fields['password'].label = _('Password')

    def clean_username(self):
        """Phones like to capitalise the first letter, so upper and lower case are the same name."""
        typed = self.cleaned_data['username']
        names = list(
            get_user_model().objects.filter(username__iexact=typed).values_list('username', flat=True)[:2]
        )
        return names[0] if len(names) == 1 else typed

    def clean(self):
        name = self.cleaned_data.get('username', '').casefold()
        counter = 'failed-logins:' + hashlib.sha256(name.encode()).hexdigest()
        if cache.get(counter, 0) >= MAX_FAILED_LOGINS:
            raise ValidationError(self.error_messages['too_many'], code='too_many')
        try:
            cleaned_data = super().clean()
        except ValidationError:
            cache.add(counter, 0, FAILED_LOGIN_SECONDS)
            try:
                cache.incr(counter)
            except ValueError:  # it ended between the two calls
                pass
            raise
        cache.delete(counter)
        return cleaned_data


class SignUpForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = get_user_model()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        username = self.fields['username']
        username.label = _('Username')
        username.help_text = _('Up to 30 characters: letters, numbers and @ . + - _ without spaces.')
        username.error_messages['invalid'] = _('Use only letters, numbers and @ . + - _ without spaces.')
        username.validators.append(MaxLengthValidator(MAX_USERNAME_LENGTH))
        username.widget.attrs['maxlength'] = MAX_USERNAME_LENGTH
        self.fields['password1'].label = _('Password')
        self.fields['password1'].help_text = PASSWORD_HELP
        self.fields['password2'].label = _('Type the password again')
        self.fields['password2'].help_text = ''


class NewPasswordForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['old_password'].label = _('Current password')
        self.fields['new_password1'].label = _('New password')
        self.fields['new_password1'].help_text = PASSWORD_HELP
        self.fields['new_password2'].label = _('Type the new password again')
        self.fields['new_password2'].help_text = ''


class DeleteAccountForm(forms.Form):
    password = forms.CharField(
        label=_('Your password'), strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
    )

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data['password']
        if not self.user.check_password(password):
            raise ValidationError(_('The password is not right.'))
        return password
