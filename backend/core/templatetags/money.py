from django import template

from core.money import format_naira

register = template.Library()


@register.filter(name='naira')
def naira(value):
    return format_naira(value)
