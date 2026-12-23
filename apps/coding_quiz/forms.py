from django import forms
from django.utils.translation import gettext_lazy as _


class AccessibleForm(forms.Form):
    """Associate server-side validation feedback with each rendered control."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.error_messages['required'] = _('This field is required.')
        if not self.is_bound:
            return
        for name in self.fields:
            bound_field = self[name]
            if bound_field.errors:
                bound_field.field.widget.attrs.update({
                    'aria-invalid': 'true',
                    'aria-describedby': f'{bound_field.auto_id}_error',
                })


class CodeForm(AccessibleForm):
    source_code = forms.CharField(
        label=_('Python code'),
        widget=forms.Textarea(attrs={'rows': 12, 'spellcheck': 'false'}),
    )
    reasoning = forms.CharField(
        label=_('Your idea in one or two sentences (optional)'),
        required=False,
        widget=forms.Textarea(attrs={'rows': 2}),
    )
    # Filled in by the page when Python runs in the learner's browser.
    browser_results = forms.CharField(required=False, widget=forms.HiddenInput)


class ExplainForm(AccessibleForm):
    explanation = forms.CharField(
        label=_('Your explanation'),
        widget=forms.Textarea(attrs={'rows': 5}),
    )
