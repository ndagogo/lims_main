"""Doctor codes assigned when a physician is created by hand."""
import re

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import SequenceCounter
from referrals.models import ReferralDoctor


def _initial(value):
    letters = re.sub(r'[^A-Za-z]', '', value or '')
    return (letters[:1] or 'X').upper()


def allocate_doctor_code(centre, first_name, last_name):
    """branch code + initials + the next number from 00001 for that pair.

    Ngozi Eze at NOWAS (NWS) becomes NWSNE00001. The next doctor with the
    same initials at that centre becomes NWSNE00002.
    """
    branch = re.sub(r'[^A-Za-z0-9]', '', getattr(centre, 'code', '') or '').upper() or 'DOC'
    prefix = f'{branch}{_initial(first_name)}{_initial(last_name)}'
    with transaction.atomic():
        counter, _created = SequenceCounter.objects.select_for_update().get_or_create(
            key=f'doctor-initials-{prefix}',
        )
        for _ in range(100000):
            counter.value += 1
            code = f'{prefix}{counter.value:05d}'
            if not ReferralDoctor.objects.filter(doctor_code__iexact=code).exists():
                counter.save(update_fields=['value'])
                return code
    raise ValidationError(f'No doctor code is left for initials at {branch}.')
