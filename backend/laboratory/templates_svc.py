"""Result template publish/clone and authentication configuration snapshots."""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from laboratory.models import ResultTemplate, ResultTemplateField
from laboratory.services import matching_range


def _dec(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value, 'f')
    return value


def publish_template(template: ResultTemplate, user=None) -> ResultTemplate:
    if template.status == 'PUBLISHED':
        return template
    # Only one published layout per test+name; older releases stay frozen on authenticated results.
    ResultTemplate.objects.filter(
        test=template.test, name=template.name, status='PUBLISHED',
    ).exclude(pk=template.pk).update(status='RETIRED', is_active=False)
    template.status = 'PUBLISHED'
    template.is_active = True
    template.published_at = timezone.now()
    template.published_by = user if getattr(user, 'is_authenticated', False) else None
    template.save(update_fields=['status', 'is_active', 'published_at', 'published_by', 'updated_at'])
    from laboratory.models import Test
    Test.objects.filter(pk=template.test_id, default_template__status='RETIRED').update(default_template=template)
    return template


def resolve_entry_template(test, preferred=None):
    """The test's own format: its adopted template when that format is still active."""
    if preferred is not None and getattr(preferred, 'test_id', None) == getattr(test, 'pk', None):
        if preferred.is_active and preferred.status != 'RETIRED':
            return preferred
    template = None
    if getattr(test, 'default_template_id', None):
        template = ResultTemplate.objects.filter(
            pk=test.default_template_id, is_active=True, status__in=('PUBLISHED', 'DRAFT'),
        ).first()
    if template is not None:
        return template
    return (
        ResultTemplate.objects.filter(test=test, status='PUBLISHED', is_active=True)
        .order_by('-version')
        .first()
    )


def entry_fields_for_sample(sample, template=None):
    """Structured entry fields with server-matched reference intervals (never hardcoded)."""
    from laboratory.services import matching_range, range_display

    test = sample.order.test
    patient = sample.order.visit.patient
    template = resolve_entry_template(test, template)
    fields = []
    for parameter, field in template_parameters(template, test):
        matched = matching_range(parameter, patient)
        required = field.is_required if field and field.is_required is not None else parameter.is_required
        if parameter.result_type in ('SECTION', 'CALCULATED'):
            required = False
        help_rows = list(parameter.help_values.filter(is_active=True).order_by('sort_order', 'code'))
        choices = [row.printed_text or row.code for row in help_rows] or list(parameter.choices or [])
        fields.append({
            'parameter': parameter,
            'field': field,
            'result_type': parameter.result_type,
            'unit': parameter.unit,
            'choices': choices,
            'decimal_places': parameter.decimal_places,
            'calculation': parameter.calculation,
            'section_code': parameter.section_code,
            'section_label': field.section_label if field else '',
            'is_required': required,
            'show_reference_range': field.show_reference_range if field else True,
            'include_in_report': field.include_in_report if field else True,
            'matched_range': matched,
            'matched_range_version': matched.version if matched else None,
            'reference_display': range_display(matched, parameter.reference_range),
            'read_only': parameter.result_type in ('SECTION', 'CALCULATED'),
            'widget': _widget_for(parameter.result_type),
        })
    return template, fields


def _widget_for(result_type: str) -> str:
    return {
        'NUMBER': 'number',
        'TEXT': 'textarea',
        'CHOICE': 'select',
        'MULTI_CHOICE': 'multiselect',
        'BOOLEAN': 'select',
        'QUALITATIVE': 'select',
        'VALUE_SET': 'select',
        'CALCULATED': 'calculated',
        'TABLE': 'number',
        'COMMENT': 'textarea',
        'SECTION': 'section',
    }.get(result_type, 'text')


@transaction.atomic
def clone_template_version(template: ResultTemplate, *, user=None, name=None) -> ResultTemplate:
    """Create the next draft version, copying ordered fields."""
    latest = (
        ResultTemplate.objects.filter(test=template.test, name=template.name)
        .order_by('-version')
        .first()
    )
    next_version = (latest.version if latest else template.version) + 1
    clone = ResultTemplate.objects.create(
        test=template.test,
        name=name or template.name,
        version=next_version,
        status='DRAFT',
        instructions=template.instructions,
        report_title=template.report_title,
        report_profile=template.report_profile,
        column_caption_1=template.column_caption_1,
        column_caption_2=template.column_caption_2,
        column_caption_3=template.column_caption_3,
        column_caption_4=template.column_caption_4,
        interpretation=template.interpretation,
        is_default_male=template.is_default_male,
        is_default_female=template.is_default_female,
        report_header=template.report_header,
        report_footer=template.report_footer,
        is_active=True,
        cloned_from=template,
    )
    for field in template.fields.select_related('parameter').order_by('display_order'):
        ResultTemplateField.objects.create(
            template=clone,
            parameter=field.parameter,
            display_order=field.display_order,
            is_required=field.is_required,
            show_reference_range=field.show_reference_range,
            include_in_report=field.include_in_report,
            section_label=field.section_label,
            is_gross=field.is_gross,
        )
    for column in template.columns.order_by('display_order', 'id'):
        from laboratory.models import ResultTemplateColumn
        ResultTemplateColumn.objects.create(
            template=clone, display_order=column.display_order, role=column.role, caption=column.caption,
        )
    for section in template.sections.order_by('display_order', 'id'):
        from laboratory.models import ResultTemplateSection
        ResultTemplateSection.objects.create(
            template=clone, key=section.key, title=section.title, body=section.body,
            display_order=section.display_order,
        )
    return clone


def template_parameters(template: ResultTemplate | None, test):
    """Ordered parameters for entry: template fields if present, else all test parameters."""
    if template is not None:
        fields = list(template.fields.select_related('parameter').order_by('display_order', 'parameter__name'))
        if fields:
            return [(f.parameter, f) for f in fields if f.parameter.is_active]
    return [(p, None) for p in test.parameters.filter(is_active=True)]


def _section_snapshot(result, template):
    entered = {row.key: row for row in result.section_texts.all()}
    rows = []
    seen = set()
    if template is not None:
        for section in template.sections.order_by('display_order', 'id'):
            seen.add(section.key)
            saved = entered.get(section.key)
            rows.append({
                'key': section.key,
                'title': (saved.title if saved and saved.title else section.title),
                'body': saved.body if saved else section.body,
                'order': section.display_order,
            })
    for saved in result.section_texts.all():
        if saved.key in seen:
            continue
        rows.append({'key': saved.key, 'title': saved.title, 'body': saved.body, 'order': saved.display_order})
    return rows


def _kit_snapshot(result):
    rows = []
    for row in result.group_rows.select_related('group').prefetch_related('group__fields').order_by('sort_order', 'id'):
        if row.show_on_report is False:
            continue
        fields = []
        for field in row.group.fields.order_by('display_order', 'id'):
            fields.append({
                'code': field.code,
                'name': field.name,
                'value': (row.values or {}).get(field.code, ''),
            })
        rows.append({'group': row.group.name, 'fields': fields, 'show_on_report': True})
    return rows


def _susceptibility_snapshot(result):
    rows = []
    for line in result.susceptibility_lines.select_related('organism', 'antibiotic').order_by('sort_order', 'id'):
        if line.show_on_report is False:
            continue
        rows.append({
            'organism': line.organism_name or (line.organism.name if line.organism_id else ''),
            'antibiotic': line.antibiotic_name or (line.antibiotic.name if line.antibiotic_id else ''),
            'interpretation': line.interpretation,
            'mic': line.mic,
        })
    return rows


def build_configuration_snapshot(result) -> dict:
    """Freeze template + parameter + reference-range versions used at authentication."""
    sample = result.sample
    test = sample.order.test
    patient = sample.order.visit.patient
    template = result.template
    if template is None and test.default_template_id:
        template = test.default_template

    parameters = []
    for parameter, field in template_parameters(template, test):
        ranges = []
        for row in parameter.reference_ranges.select_related('gender').filter(is_active=True).order_by(
            'sort_order', 'version', 'sex', 'age_min_years',
        ):
            ranges.append({
                'id': row.pk,
                'version': row.version,
                'population_label': row.population_label,
                'gender': row.gender.name if row.gender_id else '',
                'sex': row.sex,
                'age_min_years': _dec(row.age_min_years),
                'age_max_years': _dec(row.age_max_years),
                'age_min_amount': _dec(row.age_min_amount),
                'age_min_unit': row.age_min_unit,
                'age_max_amount': _dec(row.age_max_amount),
                'age_max_unit': row.age_max_unit,
                'operator': row.operator,
                'low': _dec(row.low),
                'high': _dec(row.high),
                'abnormal_operator': row.abnormal_operator,
                'critical_operator': row.critical_operator,
                'approval_operator': row.approval_operator,
                'critical_low': _dec(row.critical_low),
                'critical_high': _dec(row.critical_high),
                'critical_value_text': row.critical_value_text,
                'approval_low': _dec(row.approval_low),
                'approval_high': _dec(row.approval_high),
                'approval_value_text': row.approval_value_text,
                'verify_low': _dec(row.verify_low),
                'verify_high': _dec(row.verify_high),
                'verify_range_text': row.verify_range_text,
                'pan_low': _dec(row.pan_low),
                'pan_high': _dec(row.pan_high),
                'pan_range_text': row.pan_range_text,
                'app_low': _dec(row.app_low),
                'app_high': _dec(row.app_high),
                'app_flags': row.app_flags,
                'unit': row.unit,
                'display_text': row.display_text,
                'sort_order': row.sort_order,
            })
        matched = matching_range(parameter, patient)
        value_row = result.values.filter(parameter=parameter).first()
        parameters.append({
            'parameter_id': parameter.pk,
            'code': parameter.code,
            'name': parameter.name,
            'method_name': parameter.method_name,
            'result_type': parameter.result_type,
            'unit': parameter.unit,
            'decimal_places': parameter.decimal_places,
            'choices': list(parameter.choices or []),
            'help_values': [
                {
                    'code': row.code,
                    'printed_text': row.printed_text,
                    'is_expected': row.is_expected,
                    'sort_order': row.sort_order,
                }
                for row in parameter.help_values.filter(is_active=True).order_by('sort_order', 'code')
            ],
            'bands': [
                {
                    'label': band.label,
                    'low': _dec(band.low),
                    'high': _dec(band.high),
                    'display_text': band.display_text,
                    'flag': band.flag,
                    'sort_order': band.sort_order,
                }
                for band in parameter.reference_bands.filter(is_active=True).order_by('sort_order', 'label')
            ],
            'calculation': parameter.calculation,
            'section_code': parameter.section_code,
            'legacy_reference_range': parameter.reference_range,
            'is_required': field.is_required if field and field.is_required is not None else parameter.is_required,
            'show_reference_range': field.show_reference_range if field else True,
            'include_in_report': (
                False if value_row is not None and value_row.show_on_report is False
                else (field.include_in_report if field else True)
            ),
            'section_label': field.section_label if field else '',
            'display_order': field.display_order if field else parameter.display_order,
            'is_gross': bool(field.is_gross) if field else False,
            'text_size': parameter.text_size,
            'result_position': parameter.result_position,
            'parameter_in_bold': parameter.parameter_in_bold,
            'reference_ranges': ranges,
            'matched_range_id': matched.pk if matched else None,
            'matched_range_version': matched.version if matched else None,
            'matched_display': (
                value_row.reference_display if value_row and value_row.reference_display
                else (matched.display_text if matched else parameter.reference_range)
            ),
            'value': value_row.value if value_row else '',
            'flag': value_row.flag if value_row else '',
            'comment': value_row.comment if value_row else '',
        })

    return {
        'frozen_at': timezone.now().isoformat(),
        'test': {
            'id': test.pk,
            'code': test.code,
            'name': test.name,
            'department': test.department,
            'discipline': getattr(test, 'discipline', '') or 'GENERAL',
            'service_group': test.service_group.name if test.service_group_id else '',
            'specimen': test.specimen,
            'tat_target_minutes': test.tat_target_minutes,
            'workflow_code': test.default_workflow_code,
        },
        'template': {
            'id': template.pk if template else None,
            'name': template.name if template else '',
            'version': template.version if template else None,
            'status': template.status if template else '',
            'instructions': template.instructions if template else '',
            'format_code': template.format_code if template else '',
            'report_title': template.report_title if template else '',
            'report_profile': template.report_profile if template else 'LEGACY',
            'columns': [
                {'order': column.display_order, 'role': column.role, 'caption': column.caption}
                for column in template.columns.order_by('display_order', 'id')
            ] if template else [],
            'sections': _section_snapshot(result, template),
            'column_caption_1': template.column_caption_1 if template else 'Test',
            'column_caption_2': template.column_caption_2 if template else 'Result',
            'column_caption_3': template.column_caption_3 if template else 'Units',
            'column_caption_4': template.column_caption_4 if template else 'Biological Reference Interval',
            'interpretation': template.interpretation if template else '',
            'report_header': template.report_header if template else '',
            'report_footer': template.report_footer if template else '',
        } if template else None,
        'patient': {
            'sex': getattr(patient, 'sex', ''),
            'date_of_birth': patient.date_of_birth.isoformat() if getattr(patient, 'date_of_birth', None) else None,
        },
        'parameters': parameters,
        'narrative': result.narrative or '',
        'kit_rows': _kit_snapshot(result),
        'susceptibility_lines': _susceptibility_snapshot(result),
    }


def freeze_result_configuration(result, *, signer=None) -> dict:
    """Persist snapshot + template_version on the result (call inside authenticate)."""
    from core.report_format import apply_format_and_signature

    snapshot = build_configuration_snapshot(result)
    template = result.template
    if template is None and result.sample.order.test.default_template_id:
        template = result.sample.order.test.default_template
        result.template = template
    result.template_version = template.version if template else None
    snapshot = apply_format_and_signature(
        snapshot, centre=result.sample.centre, signer=signer, kind='lab',
    )
    result.configuration_snapshot = snapshot
    result.save(update_fields=['template', 'template_version', 'configuration_snapshot', 'updated_at'])
    return snapshot
