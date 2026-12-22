"""A test has one format. The format maps shared catalogue parameters and the layout."""
from laboratory.models import ResultTemplate, ResultTemplateField


def ensure_test_format(test):
    """Return the test's own format, creating and adopting one when it has none."""
    template = test.default_template if test.default_template_id else None
    if template is None or template.test_id != test.pk or template.status == 'RETIRED' or not template.is_active:
        template = (
            ResultTemplate.objects.filter(test=test, status='PUBLISHED', is_active=True).order_by('-version').first()
            or ResultTemplate.objects.filter(test=test, is_active=True).exclude(status='RETIRED').order_by('-version').first()
        )
    if template is None:
        template = ResultTemplate.objects.create(
            test=test,
            name='Standard',
            version=1,
            status='PUBLISHED',
            report_title=test.name,
            is_active=True,
        )
    if test.default_template_id != template.pk:
        type(test).objects.filter(pk=test.pk).update(default_template_id=template.pk)
        test.default_template_id = template.pk
        test.default_template = template
    return template


def map_parameter(template, parameter, **kwargs):
    """Place a catalogue parameter on a format. The same parameter can sit on many formats."""
    field = template.fields.filter(parameter=parameter).first()
    if field is not None:
        return field
    order = kwargs.pop('display_order', None)
    if order is None:
        order = (template.fields.order_by('-display_order').values_list('display_order', flat=True).first() or 0) + 1
    return ResultTemplateField.objects.create(
        template=template,
        parameter=parameter,
        display_order=order,
        show_reference_range=kwargs.pop('show_reference_range', True),
        include_in_report=kwargs.pop('include_in_report', parameter.show_in_report),
        section_label=kwargs.pop('section_label', ''),
        is_gross=kwargs.pop('is_gross', False),
        is_required=kwargs.pop('is_required', None),
    )
