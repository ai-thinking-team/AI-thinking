"""The language of the exercises, which is that of the site, and the small markup of their texts."""
import re
import unicodedata

from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import get_language

from .problems import LANGUAGES


def site_language():
    language = (get_language() or '')[:2]
    return language if language in LANGUAGES else 'en'


def written_in(text):
    """Which of our languages a sentence is in, going by its letters."""
    text = unicodedata.normalize('NFC', text.lower())
    if re.search('[\u3040-\u30ff\u4e00-\u9fff]', text):
        return 'ja'
    # Without é, which English borrows (café).
    return 'vi' if re.search('[àáâãèêìíòóôõùúýăđĩũơưạ-ỹ]', text) else 'en'


def markup(text):
    """Escaped text; `code` becomes a code element."""
    return mark_safe(re.sub(r'`([^`]+)`', r'<code>\1</code>', escape(text)).replace('\n', '<br>'))
