"""Draft-only parameter and format sheets for the enterprise bulk-upload hub.

Rows never publish a format and never rewrite a signed result snapshot.
A parameter that already sits on a published format is left unchanged.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django.db import transaction

from core.bulk_upload.base import Column, Dataset, RowOutcome, ValidationReport, get_dataset, register
from laboratory.models import (
    AnalyticalMethod, Antibiotic, Organism, ParameterGroup, ParameterGroupField,
    ParameterHelpValue, ReferenceBand, ReferenceRange, ResultTemplate, ResultTemplateColumn,
    ResultTemplateSection, Test, TestParameter,
)
from laboratory.profiles import COLUMN_ROLES, REPORT_PROFILES


def _cell(row, *keys):
    for key in keys:
        value = (row.get(key) or '').strip()
        if value:
            return value
    return ''


def _bool(value, default=True):
    raw = (value or '').strip().lower()
    if not raw:
        return default
    return raw in ('1', 'true', 'yes', 'y', 'active', 'on')


def _decimal(value):
    raw = (value or '').strip().replace(',', '')
    if not raw:
        return None
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f'Invalid number: {value}') from exc


def _check(dataset_key, headers):
    dataset = get_dataset(dataset_key)
    present = set(headers)
    return [header for header in dataset.required_headers if header not in present]


def _test(code):
    code = (code or '').strip()
    if not code:
        raise ValueError('TestCode is required.')
    test = Test.objects.filter(code__iexact=code).first()
    if test is None:
        raise ValueError(f'Unknown test code {code}.')
    return test


def _parameter(code, *, create=False, name=''):
    code = (code or '').strip()
    if not code:
        raise ValueError('ParameterCode is required.')
    found = TestParameter.objects.filter(code__iexact=code).first()
    if found is None and not create:
        raise ValueError(f'Unknown parameter code {code}.')
    if found is not None and found.template_fields.filter(template__status='PUBLISHED').exists():
        raise ValueError(
            f'{code} is on a published format. Clone a draft before changing it.'
        )
    return found


def _draft_format(test, name='Standard', profile='LEGACY'):
    draft = (
        ResultTemplate.objects.filter(test=test, status='DRAFT', is_active=True)
        .order_by('-version')
        .first()
    )
    if draft:
        return draft, False
    published = (
        ResultTemplate.objects.filter(test=test, status='PUBLISHED', is_active=True)
        .order_by('-version')
        .first()
    )
    if published:
        from laboratory.templates_svc import clone_template_version
        return clone_template_version(published), True
    created = ResultTemplate.objects.create(
        test=test, name=name or 'Standard', status='DRAFT', report_title=test.name,
        report_profile=profile if profile in REPORT_PROFILES else 'LEGACY',
    )
    return created, True


def _format_by_code(code, *, draft_only=True):
    code = (code or '').strip()
    if not code:
        raise ValueError('FormatCode is required.')
    template = ResultTemplate.objects.filter(format_code__iexact=code).select_related('test').first()
    if template is None:
        raise ValueError(f'Unknown format code {code}.')
    if draft_only and template.status != 'DRAFT':
        raise ValueError(f'{code} is {template.status}. Load columns and sections onto a draft format.')
    return template


def validate_parameters(headers, rows, *, actor=None):
    missing = _check('lab_parameters', headers)
    report = ValidationReport('lab_parameters', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    seen = set()
    for index, row in enumerate(rows, start=2):
        try:
            test = _test(_cell(row, 'TestCode'))
            code = _cell(row, 'ParameterCode')
            if not code:
                raise ValueError('ParameterCode is required.')
            key = code.casefold()
            if key in seen:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate ParameterCode in this file.', {'ParameterCode': code}))
                continue
            seen.add(key)
            name = _cell(row, 'Name') or code
            existing = _parameter(code, create=True)
            report.outcomes.append(RowOutcome(
                index, 'update' if existing else 'ready', '',
                {'TestCode': test.code, 'ParameterCode': code, 'Name': name},
                {
                    'test_id': test.pk, 'parameter_id': existing.pk if existing else None,
                    'code': code, 'name': name,
                    'result_type': (_cell(row, 'ResultType') or 'NUMBER').upper(),
                    'unit': _cell(row, 'Unit'),
                    'method': _cell(row, 'Method'),
                    'display_order': int(_cell(row, 'DisplayOrder') or '0'),
                    'is_required': _bool(_cell(row, 'Required'), True),
                    'show_in_report': _bool(_cell(row, 'ShowInReport'), True),
                },
            ))
        except (ValueError, TestParameter.DoesNotExist) as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'ParameterCode': _cell(row, 'ParameterCode')}))
    return report.summarize()


def apply_parameters(payloads, *, actor=None):
    created = updated = mapped = 0
    with transaction.atomic():
        for payload in payloads:
            test = Test.objects.get(pk=payload['test_id'])
            method = None
            method_name = payload.get('method') or ''
            if method_name:
                method = AnalyticalMethod.objects.filter(name__iexact=method_name).first()
            if payload.get('parameter_id'):
                parameter = TestParameter.objects.get(pk=payload['parameter_id'])
                parameter.name = payload['name']
                parameter.result_type = payload['result_type'][:12]
                parameter.unit = payload['unit']
                parameter.method = method
                parameter.method_name = method.name if method else method_name
                parameter.display_order = payload['display_order']
                parameter.is_required = payload['is_required']
                parameter.show_in_report = payload['show_in_report']
                parameter.save()
                updated += 1
            else:
                parameter = TestParameter.objects.create(
                    code=payload['code'], name=payload['name'], result_type=payload['result_type'][:12],
                    unit=payload['unit'], method=method, method_name=method.name if method else method_name,
                    display_order=payload['display_order'], is_required=payload['is_required'],
                    show_in_report=payload['show_in_report'],
                )
                created += 1
            draft, _made = _draft_format(test)
            from laboratory.models import ResultTemplateField
            field, was_created = ResultTemplateField.objects.get_or_create(
                template=draft, parameter=parameter,
                defaults={'display_order': payload['display_order'], 'include_in_report': payload['show_in_report']},
            )
            if was_created:
                mapped += 1
            else:
                field.include_in_report = payload['show_in_report']
                field.display_order = payload['display_order']
                field.save(update_fields=['include_in_report', 'display_order', 'updated_at'])
    return {'created': created, 'updated': updated, 'mapped_on_draft': mapped}


def validate_help_values(headers, rows, *, actor=None):
    missing = _check('lab_help_values', headers)
    report = ValidationReport('lab_help_values', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            _test(_cell(row, 'TestCode'))
            parameter = _parameter(_cell(row, 'ParameterCode'))
            code = _cell(row, 'ValueCode')
            if not code:
                raise ValueError('ValueCode is required.')
            report.outcomes.append(RowOutcome(index, 'ready', '', {'ValueCode': code}, {
                'parameter_id': parameter.pk, 'code': code,
                'printed_text': _cell(row, 'PrintedText') or code,
                'sort_order': int(_cell(row, 'SortOrder') or '0'),
                'is_expected': _bool(_cell(row, 'Expected'), False),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_help_values(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            ParameterHelpValue.objects.update_or_create(
                parameter_id=payload['parameter_id'], code=payload['code'],
                defaults={
                    'printed_text': payload['printed_text'],
                    'sort_order': payload['sort_order'],
                    'is_expected': payload['is_expected'],
                    'is_active': True,
                },
            )
            saved += 1
    return {'saved': saved}


def validate_intervals(headers, rows, *, actor=None):
    missing = _check('lab_reference_intervals', headers)
    report = ValidationReport('lab_reference_intervals', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            parameter = _parameter(_cell(row, 'ParameterCode'))
            sex = _cell(row, 'Sex').upper()[:1]
            report.outcomes.append(RowOutcome(index, 'ready', '', {'ParameterCode': parameter.code}, {
                'parameter_id': parameter.pk,
                'sex': sex if sex in ('M', 'F') else '',
                'low': str(_decimal(_cell(row, 'Low'))) if _cell(row, 'Low') else None,
                'high': str(_decimal(_cell(row, 'High'))) if _cell(row, 'High') else None,
                'display_text': _cell(row, 'DisplayText'),
                'population_label': _cell(row, 'Population'),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_intervals(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            ReferenceRange.objects.create(
                parameter_id=payload['parameter_id'],
                sex=payload['sex'],
                low=payload['low'],
                high=payload['high'],
                display_text=payload['display_text'],
                population_label=payload['population_label'],
                is_active=True,
            )
            saved += 1
    return {'created': saved}


def validate_bands(headers, rows, *, actor=None):
    missing = _check('lab_reference_bands', headers)
    report = ValidationReport('lab_reference_bands', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            parameter = _parameter(_cell(row, 'ParameterCode'))
            label = _cell(row, 'Label')
            if not label:
                raise ValueError('Label is required.')
            report.outcomes.append(RowOutcome(index, 'ready', '', {'Label': label}, {
                'parameter_id': parameter.pk, 'label': label,
                'low': str(_decimal(_cell(row, 'Low'))) if _cell(row, 'Low') else None,
                'high': str(_decimal(_cell(row, 'High'))) if _cell(row, 'High') else None,
                'display_text': _cell(row, 'PrintedText'),
                'flag': _cell(row, 'Flag').upper(),
                'sort_order': int(_cell(row, 'SortOrder') or '0'),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_bands(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            ReferenceBand.objects.update_or_create(
                parameter_id=payload['parameter_id'], label=payload['label'],
                defaults={
                    'low': payload['low'], 'high': payload['high'],
                    'display_text': payload['display_text'], 'flag': payload['flag'][:20],
                    'sort_order': payload['sort_order'], 'is_active': True,
                },
            )
            saved += 1
    return {'saved': saved}


def validate_calculations(headers, rows, *, actor=None):
    missing = _check('lab_calculations', headers)
    report = ValidationReport('lab_calculations', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            parameter = _parameter(_cell(row, 'ParameterCode'))
            expression = _cell(row, 'Expression')
            if not expression:
                raise ValueError('Expression is required.')
            report.outcomes.append(RowOutcome(index, 'update', '', {'ParameterCode': parameter.code}, {
                'parameter_id': parameter.pk, 'expression': expression[:255],
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_calculations(payloads, *, actor=None):
    updated = 0
    with transaction.atomic():
        for payload in payloads:
            TestParameter.objects.filter(pk=payload['parameter_id']).update(
                calculation=payload['expression'], result_type='CALCULATED',
            )
            updated += 1
    return {'updated': updated}


def validate_columns(headers, rows, *, actor=None):
    missing = _check('lab_format_columns', headers)
    report = ValidationReport('lab_format_columns', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            template = _format_by_code(_cell(row, 'FormatCode'))
            role = _cell(row, 'Role').upper()
            if role not in COLUMN_ROLES:
                raise ValueError(f'Role must be one of: {", ".join(COLUMN_ROLES)}.')
            report.outcomes.append(RowOutcome(index, 'ready', '', {'Role': role}, {
                'template_id': template.pk, 'order': int(_cell(row, 'Order') or '0'),
                'role': role, 'caption': _cell(row, 'Caption'),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_columns(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            ResultTemplateColumn.objects.update_or_create(
                template_id=payload['template_id'], display_order=payload['order'],
                defaults={'role': payload['role'], 'caption': payload['caption']},
            )
            saved += 1
    return {'saved': saved}


def validate_sections(headers, rows, *, actor=None):
    missing = _check('lab_format_sections', headers)
    report = ValidationReport('lab_format_sections', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            template = _format_by_code(_cell(row, 'FormatCode'))
            key = _cell(row, 'SectionKey')
            title = _cell(row, 'Title')
            if not key or not title:
                raise ValueError('SectionKey and Title are required.')
            report.outcomes.append(RowOutcome(index, 'ready', '', {'SectionKey': key}, {
                'template_id': template.pk, 'key': key[:40], 'title': title[:120],
                'body': _cell(row, 'Body'), 'order': int(_cell(row, 'Order') or '0'),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_sections(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            ResultTemplateSection.objects.update_or_create(
                template_id=payload['template_id'], key=payload['key'],
                defaults={'title': payload['title'], 'body': payload['body'], 'display_order': payload['order']},
            )
            saved += 1
    return {'saved': saved}


def validate_groups(headers, rows, *, actor=None):
    missing = _check('lab_kit_groups', headers)
    report = ValidationReport('lab_kit_groups', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            test = _test(_cell(row, 'TestCode'))
            group = _cell(row, 'GroupCode')
            field = _cell(row, 'FieldCode')
            if not group or not field:
                raise ValueError('GroupCode and FieldCode are required.')
            allowed = [part.strip() for part in _cell(row, 'AllowedValues').split('|') if part.strip()]
            report.outcomes.append(RowOutcome(index, 'ready', '', {'GroupCode': group}, {
                'test_id': test.pk, 'group_code': group[:40], 'group_name': _cell(row, 'GroupName') or group,
                'field_code': field[:40], 'field_name': _cell(row, 'FieldName') or field,
                'choices': allowed, 'order': int(_cell(row, 'Order') or '0'),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_groups(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            group, _created = ParameterGroup.objects.get_or_create(
                test_id=payload['test_id'], code=payload['group_code'],
                defaults={'name': payload['group_name']},
            )
            ParameterGroupField.objects.update_or_create(
                group=group, code=payload['field_code'],
                defaults={'name': payload['field_name'], 'choices': payload['choices'], 'display_order': payload['order']},
            )
            saved += 1
    return {'saved': saved}


def validate_catalogue(headers, rows, *, actor=None):
    missing = _check('lab_organisms_drugs', headers)
    report = ValidationReport('lab_organisms_drugs', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            kind = _cell(row, 'Kind').lower()
            if kind not in ('organism', 'drug', 'antibiotic'):
                raise ValueError('Kind must be organism or drug.')
            code = _cell(row, 'Code')
            name = _cell(row, 'Name')
            if not code or not name:
                raise ValueError('Code and Name are required.')
            report.outcomes.append(RowOutcome(index, 'ready', '', {'Code': code}, {
                'kind': 'organism' if kind == 'organism' else 'drug',
                'code': code[:40], 'name': name[:160], 'is_active': _bool(_cell(row, 'Active'), True),
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_catalogue(payloads, *, actor=None):
    saved = 0
    with transaction.atomic():
        for payload in payloads:
            model = Organism if payload['kind'] == 'organism' else Antibiotic
            model.objects.update_or_create(
                code=payload['code'], defaults={'name': payload['name'], 'is_active': payload['is_active']},
            )
            saved += 1
    return {'saved': saved}


def validate_formats(headers, rows, *, actor=None):
    missing = _check('lab_formats', headers)
    report = ValidationReport('lab_formats', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    for index, row in enumerate(rows, start=2):
        try:
            test = _test(_cell(row, 'TestCode'))
            name = _cell(row, 'FormatName') or 'Standard'
            profile = (_cell(row, 'Profile') or 'LEGACY').upper()
            if profile not in REPORT_PROFILES:
                raise ValueError(f'Profile must be one of: {", ".join(REPORT_PROFILES)}.')
            report.outcomes.append(RowOutcome(index, 'ready', 'Creates a draft. It is not published.', {'FormatName': name}, {
                'test_id': test.pk, 'name': name[:120], 'profile': profile,
                'report_title': _cell(row, 'ReportTitle') or test.name,
            }))
        except ValueError as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {}))
    return report.summarize()


def apply_formats(payloads, *, actor=None):
    created = 0
    with transaction.atomic():
        for payload in payloads:
            test = Test.objects.get(pk=payload['test_id'])
            latest = ResultTemplate.objects.filter(test=test, name=payload['name']).order_by('-version').first()
            ResultTemplate.objects.create(
                test=test,
                name=payload['name'],
                version=(latest.version + 1) if latest else 1,
                status='DRAFT',
                report_profile=payload['profile'],
                report_title=payload['report_title'],
            )
            created += 1
    return {'drafts_created': created}


def _register_one(key, label, description, columns, sample, validate, apply):
    register(Dataset(
        key=key, label=label, description=description, columns=columns,
        sample_rows=[sample], validate_rows=validate, apply_rows=apply,
    ))


_register_one(
    'lab_parameters', 'Laboratory parameters',
    'Create or update a parameter and map it onto a draft format for the test. Unknown test codes are rejected. Published formats are not edited.',
    [Column('TestCode', True), Column('ParameterCode', True), Column('Name', True), Column('ResultType', False),
     Column('Unit', False), Column('Method', False), Column('DisplayOrder', False), Column('Required', False), Column('ShowInReport', False)],
    {'TestCode': 'CBC', 'ParameterCode': 'HGB', 'Name': 'Haemoglobin', 'ResultType': 'NUMBER', 'Unit': 'g/dL', 'Method': '', 'DisplayOrder': '10', 'Required': 'yes', 'ShowInReport': 'yes'},
    validate_parameters, apply_parameters,
)
_register_one(
    'lab_help_values', 'Parameter help values',
    'Ordered codes, printed text, and the expected value. Does not change a parameter that is on a published format.',
    [Column('TestCode', True), Column('ParameterCode', True), Column('ValueCode', True), Column('PrintedText', True),
     Column('SortOrder', False), Column('Expected', False)],
    {'TestCode': 'HIV', 'ParameterCode': 'HIV_KIT', 'ValueCode': 'NR', 'PrintedText': 'Non-Reactive', 'SortOrder': '1', 'Expected': 'yes'},
    validate_help_values, apply_help_values,
)
_register_one(
    'lab_reference_intervals', 'Reference intervals',
    'Add an age/sex interval row. Does not replace rows already on a published parameter.',
    [Column('ParameterCode', True), Column('Sex', False), Column('Population', False), Column('Low', False), Column('High', False), Column('DisplayText', False)],
    {'ParameterCode': 'HGB', 'Sex': 'F', 'Population': 'Adult', 'Low': '11.5', 'High': '15.0', 'DisplayText': '11.5–15.0'},
    validate_intervals, apply_intervals,
)
_register_one(
    'lab_reference_bands', 'Reference bands',
    'Category bands such as eGFR G1–G5. Loaded beside the existing interval rows.',
    [Column('ParameterCode', True), Column('Label', True), Column('Low', False), Column('High', False), Column('PrintedText', False), Column('Flag', False), Column('SortOrder', False)],
    {'ParameterCode': 'EGFR', 'Label': 'G1', 'Low': '90', 'High': '', 'PrintedText': 'Normal or high', 'Flag': 'NORMAL', 'SortOrder': '1'},
    validate_bands, apply_bands,
)
_register_one(
    'lab_calculations', 'Parameter calculations',
    'Set the expression on a parameter that is not yet on a published format.',
    [Column('ParameterCode', True), Column('Expression', True)],
    {'ParameterCode': 'NEUT_ABS', 'Expression': 'WBC * NEUT_PCT / 100'},
    validate_calculations, apply_calculations,
)
_register_one(
    'lab_format_columns', 'Format columns',
    'Column role and caption on a draft format. Published format codes are rejected.',
    [Column('FormatCode', True), Column('Order', True), Column('Role', True), Column('Caption', False)],
    {'FormatCode': 'FMT0001', 'Order': '1', 'Role': 'NAME', 'Caption': 'Test'},
    validate_columns, apply_columns,
)
_register_one(
    'lab_format_sections', 'Format narrative sections',
    'Significance, limitations, gross, microscopy, diagnosis, or comment on a draft format.',
    [Column('FormatCode', True), Column('SectionKey', True), Column('Title', True), Column('Body', False), Column('Order', False)],
    {'FormatCode': 'FMT0001', 'SectionKey': 'significance', 'Title': 'Clinical significance', 'Body': '', 'Order': '1'},
    validate_sections, apply_sections,
)
_register_one(
    'lab_kit_groups', 'Kit groups',
    'Repeatable group fields and the allowed values, such as HIV kit brand and Reactive / Non-Reactive.',
    [Column('TestCode', True), Column('GroupCode', True), Column('GroupName', False), Column('FieldCode', True),
     Column('FieldName', False), Column('AllowedValues', False, 'Separate choices with |'), Column('Order', False)],
    {'TestCode': 'HIV', 'GroupCode': 'KIT', 'GroupName': 'HIV kit', 'FieldCode': 'RESULT', 'FieldName': 'Result', 'AllowedValues': 'Reactive|Non-Reactive', 'Order': '2'},
    validate_groups, apply_groups,
)
_register_one(
    'lab_organisms_drugs', 'Organisms and antibiotics',
    'Microbiology catalogue. Does not change existing results.',
    [Column('Kind', True, 'organism or drug'), Column('Code', True), Column('Name', True), Column('Active', False)],
    {'Kind': 'drug', 'Code': 'CIP', 'Name': 'Ciprofloxacin', 'Active': 'yes'},
    validate_catalogue, apply_catalogue,
)
_register_one(
    'lab_formats', 'Result formats',
    'Create a draft format and its profile. This sheet does not publish.',
    [Column('TestCode', True), Column('FormatName', True), Column('Profile', True), Column('ReportTitle', False)],
    {'TestCode': 'HIV', 'FormatName': 'HIV rapid', 'Profile': 'QUAL_GRID', 'ReportTitle': 'HIV RAPID TEST'},
    validate_formats, apply_formats,
)
