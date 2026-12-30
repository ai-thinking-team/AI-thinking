from django import template
from django.utils.formats import number_format

from ..statement import markup

register = template.Library()
register.filter('markup', markup)


@register.filter
def memory(kilobytes):
    if kilobytes < 1024:
        return f'{kilobytes} KB'
    return f'{number_format(kilobytes / 1024, 1)} MB'
