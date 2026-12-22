"""HIV rapid format: a repeatable kit group on a QUAL_GRID draft.

Not run on migrate. Call ensure_hiv_rapid_catalogue() when a centre is ready
to publish it. Existing tests are not modified.
"""
from __future__ import annotations

from laboratory.models import ParameterGroup, ParameterGroupField, ResultTemplate, Test
from laboratory.test_names import normalize_test_name


def ensure_hiv_rapid_catalogue():
    name = normalize_test_name('HIV Rapid Test')
    test = Test.objects.filter(name__iexact=name).first()
    if test is None:
        from laboratory.models import ServiceGroup
        group = ServiceGroup.objects.filter(is_active=True).order_by('code').first()
        if group is None:
            raise RuntimeError('Create a service group before adding HIV Rapid Test.')
        test = Test(
            name=name, service_group=group, department='PATHOLOGY', discipline='IMMUNOLOGY',
        )
        test.save()
    else:
        if test.discipline == 'GENERAL':
            test.discipline = 'IMMUNOLOGY'
            test.save(update_fields=['discipline', 'updated_at'])
    group, _created = ParameterGroup.objects.get_or_create(
        test=test, code='KIT', defaults={'name': 'HIV kit', 'display_order': 1},
    )
    ParameterGroupField.objects.update_or_create(
        group=group, code='BRAND',
        defaults={'name': 'Kit', 'choices': ['Unigold', 'Diagspot', 'Labacon'], 'display_order': 1},
    )
    ParameterGroupField.objects.update_or_create(
        group=group, code='RESULT',
        defaults={'name': 'Result', 'choices': ['Reactive', 'Non-Reactive'], 'display_order': 2},
    )
    template = (
        ResultTemplate.objects.filter(test=test, name='HIV rapid', status='DRAFT').order_by('-version').first()
    )
    if template is None:
        latest = ResultTemplate.objects.filter(test=test, name='HIV rapid').order_by('-version').first()
        template = ResultTemplate.objects.create(
            test=test,
            name='HIV rapid',
            version=(latest.version + 1) if latest else 1,
            status='DRAFT',
            report_profile='QUAL_GRID',
            report_title='HIV RAPID TEST',
            column_caption_1='Kit',
            column_caption_2='Result',
            column_caption_3='',
            column_caption_4='',
        )
    return test, template
