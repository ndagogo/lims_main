"""Shared parameter multiple-value sets."""
from django.db import transaction

from core.models import SequenceCounter
from laboratory.models import ParameterMultipleValueSet

COUNTER_KEY = 'parameter-multiple-value'


def format_multiple_value_code(number):
    return f'LPR{int(number):03d}'


def preview_multiple_value_code():
    counter = SequenceCounter.objects.filter(key=COUNTER_KEY).first()
    number = (counter.value if counter else 0) + 1
    code = format_multiple_value_code(number)
    while ParameterMultipleValueSet.objects.filter(code=code).exists():
        number += 1
        code = format_multiple_value_code(number)
    return code


def allocate_multiple_value_code():
    with transaction.atomic():
        counter, _created = SequenceCounter.objects.select_for_update().get_or_create(
            key=COUNTER_KEY, defaults={'value': 0},
        )
        counter.value += 1
        code = format_multiple_value_code(counter.value)
        while ParameterMultipleValueSet.objects.filter(code=code).exists():
            counter.value += 1
            code = format_multiple_value_code(counter.value)
        counter.save(update_fields=['value'])
        return code


def clean_multiple_values(raw_values):
    cleaned = []
    seen = set()
    for raw in raw_values:
        value = ' '.join(str(raw or '').split())
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value[:120])
    return cleaned
