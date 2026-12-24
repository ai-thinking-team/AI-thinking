from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .extraction import ACCEPTED_EXTENSIONS, ExtractionError, check_upload


MAX_FILES = 5
MAX_TOTAL_BYTES = 20 * 1024 * 1024
ACCEPTED = ','.join(ACCEPTED_EXTENSIONS)


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def clean(self, data, initial=None):
        files = data if isinstance(data, (list, tuple)) else [data]
        return [super(MultipleFileField, self).clean(item, initial) for item in files or [None]]


def current_language():
    """The interface language, as one of the codes in settings.LANGUAGES."""
    code = (translation.get_language() or settings.LANGUAGE_CODE).split('-')[0]
    return code if code in dict(settings.LANGUAGES) else settings.LANGUAGE_CODE


class UploadForm(forms.Form):
    files = MultipleFileField(
        label=gettext_lazy('Slides or handouts'),
        allow_empty_file=True,  # check_upload() names the file in its message
        widget=MultipleFileInput(attrs={'accept': ACCEPTED}),
        error_messages={'required': gettext_lazy('Choose at least one file.')},
    )
    title = forms.CharField(label=gettext_lazy('Title (optional)'), max_length=200, required=False)
    language = forms.ChoiceField(
        label=gettext_lazy('Language of the summary'), choices=settings.LANGUAGES, initial=current_language,
    )

    def clean_files(self):
        files = self.cleaned_data['files']
        if len(files) > MAX_FILES:
            raise ValidationError(_('Upload at most %(count)s files at a time.') % {'count': MAX_FILES})
        try:
            for upload in files:
                check_upload(upload)
        except ExtractionError as exc:
            raise ValidationError(str(exc)) from exc
        if sum(upload.size for upload in files) > MAX_TOTAL_BYTES:
            raise ValidationError(_('These files are larger than %(limit)s MB together. Upload fewer at a time.') % {
                'limit': MAX_TOTAL_BYTES // (1024 * 1024),
            })
        return files
