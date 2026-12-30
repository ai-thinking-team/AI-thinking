"""Which language the exercises are shown in, and the small markup of their texts."""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import get_language

from .problems import LANGUAGES

# Set by coding.js, removed when the learner picks a language for the whole site.
COOKIE = 'trellis_statement'


def site_language():
    language = (get_language() or '')[:2]
    return language if language in LANGUAGES else 'en'


def statement_language(request):
    """What the learner chose on an exercise page, otherwise the language of the site."""
    chosen = request.COOKIES.get(COOKIE)
    return chosen if chosen in LANGUAGES else site_language()


def markup(text):
    """Escaped text; `code` becomes a code element."""
    return mark_safe(re.sub(r'`([^`]+)`', r'<code>\1</code>', escape(text)).replace('\n', '<br>'))
