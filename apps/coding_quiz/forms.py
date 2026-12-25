from django import forms

from apps.code_runner.languages import LANGUAGES

MAX_SOURCE = 65_536


class SubmitForm(forms.Form):
    language = forms.ChoiceField(choices=[(code, code) for code in LANGUAGES])
    source = forms.CharField(max_length=MAX_SOURCE, strip=False)
    # What the learner's browser found out, unless an isolated runner does the work.
    results = forms.CharField(required=False)

    def clean_source(self):
        source = self.cleaned_data['source']
        if not source.strip():
            raise forms.ValidationError(self.fields['source'].error_messages['required'], code='required')
        return source.replace('\r\n', '\n')


class NoteForm(forms.Form):
    """How the learner describes the program, for the coach."""
    note = forms.CharField(required=False, max_length=1_000)


class ExplanationForm(forms.Form):
    text = forms.CharField(max_length=2_000)
