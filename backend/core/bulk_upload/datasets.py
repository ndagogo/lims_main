"""Bulk-upload datasets: lab tests, imaging, doctors, clients, tariffs, tariff prices."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from core.bulk_upload.base import Column, Dataset, RowOutcome, ValidationReport, get_dataset, register
from core.models import Centre
from laboratory.models import ServiceGroup, Tariff, Test, TestPrice
from laboratory.test_names import normalize_test_name
from patients.channel_seed import ensure_default_client_types
from patients.models import ClientType, OrganisationClient
from radiology.models import ImagingModality, ImagingPrice, ImagingProcedure
from referrals.models import ReferralDoctor, ReferralInstitution


def _cell(row, *keys):
    for key in keys:
        value = (row.get(key) or '').strip()
        if value:
            return value
    return ''


def _id(value):
    """Session-safe primary key (UUID/int → str)."""
    return None if value is None else str(value)


def _bool(value, default=True):
    raw = (value or '').strip().lower()
    if not raw:
        return default
    return raw in ('1', 'true', 'yes', 'y', 'active', 'on')


def _decimal(value, default=None):
    raw = (value or '').strip().replace(',', '')
    if not raw:
        return default
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        raise ValueError(f'Invalid number: {value}')


def _date(value):
    raw = (value or '').strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError as exc:
        raise ValueError(f'Invalid date (use YYYY-MM-DD): {value}') from exc


def _check_headers(dataset: Dataset, headers: list[str]) -> list[str]:
    present = {h for h in headers}
    return [h for h in dataset.required_headers if h not in present]


def _allocate_imaging_code(name: str) -> str:
    from core.models import SequenceCounter
    import re
    letters = re.sub(r'[^A-Za-z]', '', name or '').upper()[:3] or 'IMG'
    with transaction.atomic():
        counter, _ = SequenceCounter.objects.select_for_update().get_or_create(key=f'imaging-code-{letters}')
        counter.value += 1
        counter.save(update_fields=['value'])
        return f'{letters}{counter.value:05d}'


def _allocate_doctor_code(centre: Centre, first: str, last: str) -> str:
    from core.models import SequenceCounter
    import re
    prefix = re.sub(r'[^A-Za-z0-9]', '', f'{centre.code}{(first or "X")[:1]}{(last or "X")[:1]}').upper()[:8] or 'DOC'
    with transaction.atomic():
        counter, _ = SequenceCounter.objects.select_for_update().get_or_create(key=f'doctor-code-{prefix}')
        counter.value += 1
        counter.save(update_fields=['value'])
        return f'{prefix}{counter.value:04d}'


def _resolve_service_group(name: str, code: str = '') -> ServiceGroup:
    name = (name or '').strip()
    code = (code or '').strip()
    if not name and not code:
        raise ValueError('ServiceGroupName or ServiceGroupCode is required.')
    if name:
        existing = ServiceGroup.objects.filter(name__iexact=name).first()
        if existing:
            return existing
    if code and len(code) == 1 and code.isdigit():
        owner = ServiceGroup.objects.filter(code=code).first()
        if owner:
            if not name or owner.name.lower() == name.lower():
                return owner
            raise ValueError(
                f'Service group code {code} is already used by {owner.name}. Codes must be unique.'
            )
        if name:
            group = ServiceGroup(name=name, code=code, is_active=True)
            group.full_clean()
            group.save()
            return group
    # Allocate a free digit for a new named group.
    if not name:
        raise ValueError('ServiceGroupName is required to create a new group.')
    from laboratory.service_group_codes import next_free_service_group_digit
    digit = next_free_service_group_digit(ServiceGroup.objects.values_list('code', flat=True))
    if digit is None:
        raise ValueError('No free service-group digit left; create a service group manually first.')
    group = ServiceGroup(name=name, code=digit, is_active=True)
    group.full_clean()
    group.save()
    return group


# --- Lab tests -----------------------------------------------------------

def validate_lab_tests(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('lab_tests')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('lab_tests', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    seen_names = set()
    for index, row in enumerate(rows, start=2):
        try:
            name = normalize_test_name(_cell(row, 'TestName'))
            if not name:
                raise ValueError('TestName is required.')
            key = name.casefold()
            if key in seen_names:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate TestName in this file.', {'TestName': name}))
                continue
            seen_names.add(key)
            existing = Test.objects.filter(name__iexact=name).first()
            group_name = _cell(row, 'ServiceGroupName') or (existing.service_group.name if existing and existing.service_group_id else 'General')
            group_code = _cell(row, 'ServiceGroupCode')
            group = ServiceGroup.objects.filter(name__iexact=group_name).first() if group_name else None
            if group is None and group_code and len(group_code) == 1 and group_code.isdigit():
                owner = ServiceGroup.objects.filter(code=group_code).first()
                if owner and (not group_name or owner.name.lower() == group_name.lower()):
                    group = owner
                elif owner and group_name:
                    raise ValueError(
                        f'Service group code {group_code} is already used by {owner.name}. Codes must be unique.'
                    )
            department = _cell(row, 'Department') or (existing.department if existing else 'PATHOLOGY')
            dept_code = _cell(row, 'DepartmentCode') or (existing.department_code if existing else '1')
            if len(dept_code) != 1 or not dept_code.isdigit():
                raise ValueError('DepartmentCode must be a single digit.')
            price = _decimal(_cell(row, 'Price'), None)
            tariff_name = _cell(row, 'TariffName')
            if price is not None and price < 0:
                raise ValueError('Price cannot be negative.')
            if price is not None and not tariff_name:
                raise ValueError('TariffName is required when Price is provided.')
            tariff = None
            if tariff_name:
                tariff = Tariff.objects.filter(name__iexact=tariff_name).first()
                if tariff is None:
                    raise ValueError(f'Tariff "{tariff_name}" was not found. Create the tariff first or omit Price.')
            payload = {
                'mode': 'update' if existing else 'create',
                'existing_id': _id(existing.pk) if existing else None,
                'name': name,
                'service_group_id': _id(group.pk) if group else None,
                'service_group_name': group_name,
                'service_group_code': group_code,
                'department': department,
                'department_code': dept_code,
                'sample_volume': _cell(row, 'SampleVolume'),
                'collection_requirements': _cell(row, 'CollectionRequirements'),
                'handling_instructions': _cell(row, 'HandlingInstructions'),
                'is_outsourceable': _bool(_cell(row, 'IsOutsourceable'), False if not existing else existing.is_outsourceable),
                'comments_required': _bool(_cell(row, 'CommentsRequired'), False if not existing else existing.comments_required),
                'is_active': _bool(_cell(row, 'IsActive'), True if not existing else existing.is_active),
                'tariff_id': _id(tariff.pk) if tariff else None,
                'price': str(price) if price is not None else None,
                # Preserve blank sheet cells on update so we do not wipe catalogue text.
                'has_sample_volume': bool(_cell(row, 'SampleVolume')),
                'has_collection_requirements': bool(_cell(row, 'CollectionRequirements')),
                'has_handling_instructions': bool(_cell(row, 'HandlingInstructions')),
                'has_is_outsourceable': bool(_cell(row, 'IsOutsourceable')),
                'has_comments_required': bool(_cell(row, 'CommentsRequired')),
                'has_is_active': bool(_cell(row, 'IsActive')),
                'has_service_group': bool(_cell(row, 'ServiceGroupName') or _cell(row, 'ServiceGroupCode')),
                'has_department': bool(_cell(row, 'Department') or _cell(row, 'DepartmentCode')),
            }
            if existing:
                report.outcomes.append(RowOutcome(
                    index, 'update',
                    'Will update catalogue / tariff price. Existing orders, results, and invoices stay unchanged.',
                    {
                        'TestName': name,
                        'Code': existing.code,
                        'ServiceGroup': group.name if group else f'{group_name} (new)',
                        'Department': department,
                        'Price': payload['price'] or '—',
                        'Tariff': tariff_name or '—',
                    },
                    payload,
                ))
            else:
                report.outcomes.append(RowOutcome(
                    index, 'ready', 'Ready to create',
                    {
                        'TestName': name,
                        'ServiceGroup': group.name if group else f'{group_name} (new)',
                        'Department': department,
                        'Price': payload['price'] or '—', 'Tariff': tariff_name or '—',
                    },
                    payload,
                ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'TestName': _cell(row, 'TestName')}))
    return report.summarize()


def apply_lab_tests(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    priced = 0
    with transaction.atomic():
        for payload in payloads:
            group_id = payload.get('service_group_id')
            if payload.get('has_service_group') or not payload.get('existing_id'):
                if not group_id:
                    group = _resolve_service_group(
                        payload.get('service_group_name') or 'General',
                        payload.get('service_group_code') or '',
                    )
                    group_id = group.pk
            existing_id = payload.get('existing_id')
            if existing_id:
                test = Test.objects.select_for_update().get(pk=existing_id)
                # Identity fields stay frozen so historical orders/results keep the same test link.
                fields = []
                if payload.get('has_service_group') and group_id and test.service_group_id != group_id:
                    test.service_group_id = group_id
                    fields.append('service_group')
                if payload.get('has_department'):
                    if test.department != payload['department']:
                        test.department = payload['department']
                        fields.append('department')
                    if test.department_code != payload['department_code']:
                        test.department_code = payload['department_code']
                        fields.append('department_code')
                if payload.get('has_sample_volume') and test.sample_volume != (payload.get('sample_volume') or ''):
                    test.sample_volume = payload.get('sample_volume') or ''
                    fields.append('sample_volume')
                if payload.get('has_collection_requirements') and test.collection_requirements != (payload.get('collection_requirements') or ''):
                    test.collection_requirements = payload.get('collection_requirements') or ''
                    fields.append('collection_requirements')
                if payload.get('has_handling_instructions') and test.handling_instructions != (payload.get('handling_instructions') or ''):
                    test.handling_instructions = payload.get('handling_instructions') or ''
                    fields.append('handling_instructions')
                if payload.get('has_is_outsourceable') and test.is_outsourceable != bool(payload.get('is_outsourceable')):
                    test.is_outsourceable = bool(payload.get('is_outsourceable'))
                    fields.append('is_outsourceable')
                if payload.get('has_comments_required') and test.comments_required != bool(payload.get('comments_required')):
                    test.comments_required = bool(payload.get('comments_required'))
                    fields.append('comments_required')
                if payload.get('has_is_active') and test.is_active != bool(payload.get('is_active', True)):
                    test.is_active = bool(payload.get('is_active', True))
                    fields.append('is_active')
                if fields:
                    test.save()
                updated += 1
            else:
                if not group_id:
                    group = _resolve_service_group(
                        payload.get('service_group_name') or 'General',
                        payload.get('service_group_code') or '',
                    )
                    group_id = group.pk
                test = Test(
                    name=payload['name'],
                    department=payload['department'],
                    department_code=payload['department_code'],
                    service_group_id=group_id,
                    sample_volume=payload.get('sample_volume') or '',
                    collection_requirements=payload.get('collection_requirements') or '',
                    handling_instructions=payload.get('handling_instructions') or '',
                    is_outsourceable=bool(payload.get('is_outsourceable')),
                    comments_required=bool(payload.get('comments_required')),
                    is_active=bool(payload.get('is_active', True)),
                )
                test.save()
                created += 1
            if payload.get('tariff_id') and payload.get('price') is not None:
                TestPrice.objects.update_or_create(
                    tariff_id=payload['tariff_id'], test=test,
                    defaults={'price': Decimal(payload['price']), 'outsource_price': Decimal('0'), 'percentage': Decimal('0')},
                )
                priced += 1
    return {'created': created, 'updated': updated, 'priced': priced}


# --- Imaging procedures --------------------------------------------------

def validate_imaging(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('imaging_procedures')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('imaging_procedures', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    valid_modalities = {code for code, _ in ImagingModality.MODALITY_TYPES}
    seen = set()
    code_counts = {}
    for row in rows:
        code = _cell(row, 'Code').upper()
        if code:
            code_counts[code] = code_counts.get(code, 0) + 1
    for index, row in enumerate(rows, start=2):
        try:
            name = normalize_test_name(_cell(row, 'ProcedureName'))
            if not name:
                raise ValueError('ProcedureName is required.')
            modality = _cell(row, 'ModalityType').upper()
            if modality not in valid_modalities:
                raise ValueError(f'ModalityType must be one of: {", ".join(sorted(valid_modalities))}.')
            key = name.casefold()
            if key in seen:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate ProcedureName in this file.', {'ProcedureName': name}))
                continue
            seen.add(key)
            code = _cell(row, 'Code').upper()
            if code and code_counts.get(code, 0) > 1:
                raise ValueError(
                    f'Code {code} is repeated in this file. Each procedure needs its own code. '
                    'Leave Code blank and a unique code will be assigned.'
                )
            existing = ImagingProcedure.objects.filter(name__iexact=name).first()
            if existing is None and code:
                by_code = ImagingProcedure.objects.filter(code__iexact=code).first()
                if by_code:
                    raise ValueError(
                        f'Code {code} already belongs to "{by_code.name}". '
                        'Use that ProcedureName to update, or leave Code blank for a new procedure.'
                    )
            if existing and code and existing.code.upper() != code:
                raise ValueError(
                    f'Existing procedure keeps code {existing.code}. '
                    'Leave Code blank or match it — codes are never rewritten by bulk upload.'
                )
            if not existing and code and ImagingProcedure.objects.filter(code__iexact=code).exists():
                raise ValueError(f'Code {code} already exists.')
            price = _decimal(_cell(row, 'Price'), None)
            if price is not None and price < 0:
                raise ValueError('Price cannot be negative.')
            tariff_name = _cell(row, 'TariffName')
            tariff = None
            if price is not None and not tariff_name:
                raise ValueError('TariffName is required when Price is provided.')
            if tariff_name:
                tariff = Tariff.objects.filter(name__iexact=tariff_name).first()
                if tariff is None:
                    raise ValueError(f'Tariff "{tariff_name}" was not found.')
            has_is_active = bool(_cell(row, 'IsActive'))
            payload = {
                'mode': 'update' if existing else 'create',
                'existing_id': _id(existing.pk) if existing else None,
                'name': name,
                'code': existing.code if existing else code,
                'modality_type': modality,
                'is_active': _bool(_cell(row, 'IsActive'), True if not existing else existing.is_active),
                'has_is_active': has_is_active,
                'tariff_id': _id(tariff.pk) if tariff else None,
                'price': str(price) if price is not None else None,
            }
            if existing:
                report.outcomes.append(RowOutcome(
                    index, 'update',
                    'Will update catalogue / tariff price. Past exams, reports, and invoices stay unchanged.',
                    {
                        'ProcedureName': name,
                        'ModalityType': modality,
                        'Code': existing.code,
                        'Price': payload['price'] or '—',
                        'Tariff': tariff_name or '—',
                    },
                    payload,
                ))
            else:
                report.outcomes.append(RowOutcome(
                    index, 'ready', 'Ready to create',
                    {
                        'ProcedureName': name,
                        'ModalityType': modality,
                        'Code': code or '(auto)',
                        'Price': payload['price'] or '—',
                    },
                    payload,
                ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'ProcedureName': _cell(row, 'ProcedureName')}))
    return report.summarize()


def apply_imaging(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    priced = 0
    with transaction.atomic():
        for payload in payloads:
            existing_id = payload.get('existing_id')
            if existing_id:
                procedure = ImagingProcedure.objects.select_for_update().get(pk=existing_id)
                # Never rename or re-code: historical ImagingOrder FKs and live report labels stay intact.
                fields = []
                if procedure.modality_type != payload['modality_type']:
                    procedure.modality_type = payload['modality_type']
                    fields.append('modality_type')
                if payload.get('has_is_active') and procedure.is_active != bool(payload.get('is_active', True)):
                    procedure.is_active = bool(payload.get('is_active', True))
                    fields.append('is_active')
                if fields:
                    procedure.save(update_fields=[*fields, 'updated_at'])
                updated += 1
            else:
                code = payload.get('code') or _allocate_imaging_code(payload['name'])
                procedure = ImagingProcedure(
                    code=code, name=payload['name'], modality_type=payload['modality_type'],
                    is_active=bool(payload.get('is_active', True)),
                )
                procedure.save()
                created += 1
            if payload.get('tariff_id') and payload.get('price') is not None:
                ImagingPrice.objects.update_or_create(
                    tariff_id=payload['tariff_id'], procedure=procedure,
                    defaults={'price': Decimal(payload['price']), 'outsource_price': Decimal('0'), 'percentage': Decimal('0')},
                )
                priced += 1
    return {'created': created, 'updated': updated, 'priced': priced}


# --- Referring doctors ---------------------------------------------------

def validate_doctors(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('referral_doctors')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('referral_doctors', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    seen_codes = set()
    seen_names = set()
    for index, row in enumerate(rows, start=2):
        try:
            first = _cell(row, 'FirstName')
            last = _cell(row, 'LastName')
            centre_code = _cell(row, 'CentreCode').upper()
            if not first or not last:
                raise ValueError('FirstName and LastName are required.')
            if not centre_code:
                raise ValueError('CentreCode is required.')
            centre = Centre.objects.filter(code__iexact=centre_code, is_active=True).first()
            if centre is None:
                raise ValueError(f'Centre "{centre_code}" was not found.')
            doctor_code = _cell(row, 'DoctorCode').upper()
            name_key = f'{first.casefold()}|{last.casefold()}|{centre.pk}'
            if name_key in seen_names:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate doctor name for centre in this file.', {'FirstName': first, 'LastName': last}))
                continue
            seen_names.add(name_key)
            existing = None
            if doctor_code:
                if doctor_code in seen_codes:
                    report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate DoctorCode in this file.', {'DoctorCode': doctor_code}))
                    continue
                seen_codes.add(doctor_code)
                existing = ReferralDoctor.objects.filter(doctor_code__iexact=doctor_code).first()
                if existing and (
                    existing.centre_id != centre.pk
                    or existing.first_name.casefold() != first.casefold()
                    or existing.last_name.casefold() != last.casefold()
                ):
                    raise ValueError(
                        f'Doctor code {doctor_code} already belongs to '
                        f'{existing.first_name} {existing.last_name}. Codes are never reassigned.'
                    )
            if existing is None:
                existing = ReferralDoctor.objects.filter(
                    centre=centre, first_name__iexact=first, last_name__iexact=last, is_default_placeholder=False,
                ).first()
            commission_type = (_cell(row, 'CommissionType') or (existing.commission_type if existing else 'PERCENT')).upper()
            if commission_type not in ('PERCENT', 'FIXED'):
                raise ValueError('CommissionType must be PERCENT or FIXED.')
            commission_value = _decimal(
                _cell(row, 'CommissionValue'),
                existing.commission_value if existing else Decimal('0'),
            )
            if commission_value is None or commission_value < 0:
                raise ValueError('CommissionValue must be zero or greater.')
            institutions = [p.strip() for p in _cell(row, 'Institutions').split('|') if p.strip()]
            payload = {
                'mode': 'update' if existing else 'create',
                'existing_id': _id(existing.pk) if existing else None,
                'centre_id': _id(centre.pk),
                'doctor_code': existing.doctor_code if existing else doctor_code,
                'title': _cell(row, 'Title') or (existing.title if existing else ''),
                'first_name': first,
                'last_name': last,
                'facility_name': _cell(row, 'FacilityName') or (existing.facility_name if existing else ''),
                'phone': _cell(row, 'Phone') or (existing.phone if existing else ''),
                'email': _cell(row, 'Email') or (existing.email if existing else ''),
                'commission_type': commission_type,
                'commission_value': str(commission_value),
                'bank_name': _cell(row, 'BankName') or (existing.bank_name if existing else ''),
                'account_name': _cell(row, 'AccountName') or (existing.account_name if existing else ''),
                'account_number': _cell(row, 'AccountNumber') or (existing.account_number if existing else ''),
                'appear_on_reports': _bool(_cell(row, 'AppearOnReports'), True if not existing else existing.appear_on_reports),
                'is_active': _bool(_cell(row, 'IsActive'), True if not existing else existing.is_active),
                'institutions': institutions,
                'has_institutions': bool(_cell(row, 'Institutions')),
            }
            status = 'update' if existing else 'ready'
            message = (
                'Will update doctor profile. Historical referrals stay linked to this doctor.'
                if existing else 'Ready to create'
            )
            report.outcomes.append(RowOutcome(
                index, status, message,
                {
                    'DoctorCode': (existing.doctor_code if existing else doctor_code) or '(auto)',
                    'Name': f'{first} {last}',
                    'Centre': centre.code, 'Commission': f'{commission_value} {commission_type}',
                },
                payload,
            ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'FirstName': _cell(row, 'FirstName'), 'LastName': _cell(row, 'LastName')}))
    return report.summarize()


def apply_doctors(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    with transaction.atomic():
        for payload in payloads:
            centre = Centre.objects.get(pk=payload['centre_id'])
            existing_id = payload.get('existing_id')
            if existing_id:
                doctor = ReferralDoctor.objects.select_for_update().get(pk=existing_id)
                doctor.title = payload.get('title') or ''
                doctor.facility_name = payload.get('facility_name') or ''
                doctor.phone = payload.get('phone') or ''
                doctor.email = payload.get('email') or ''
                doctor.commission_type = payload['commission_type']
                doctor.commission_value = Decimal(payload['commission_value'])
                doctor.bank_name = payload.get('bank_name') or ''
                doctor.account_name = payload.get('account_name') or ''
                doctor.account_number = payload.get('account_number') or ''
                doctor.appear_on_reports = bool(payload.get('appear_on_reports', True))
                doctor.is_active = bool(payload.get('is_active', True))
                doctor.save()
                doctor.assign_centres([centre])
                updated += 1
            else:
                code = payload.get('doctor_code') or _allocate_doctor_code(centre, payload['first_name'], payload['last_name'])
                doctor = ReferralDoctor(
                    centre=centre,
                    doctor_code=code,
                    title=payload.get('title') or '',
                    first_name=payload['first_name'],
                    last_name=payload['last_name'],
                    facility_name=payload.get('facility_name') or '',
                    phone=payload.get('phone') or '',
                    email=payload.get('email') or '',
                    commission_type=payload['commission_type'],
                    commission_value=Decimal(payload['commission_value']),
                    bank_name=payload.get('bank_name') or '',
                    account_name=payload.get('account_name') or '',
                    account_number=payload.get('account_number') or '',
                    appear_on_reports=bool(payload.get('appear_on_reports', True)),
                    is_active=bool(payload.get('is_active', True)),
                    onboarded_by=actor if getattr(actor, 'is_authenticated', False) else None,
                )
                doctor.save()
                doctor.assign_centres([centre])
                created += 1
            if payload.get('has_institutions'):
                for name in payload.get('institutions') or []:
                    ReferralInstitution.objects.get_or_create(doctor=doctor, name=name, defaults={'is_active': True})
            elif not existing_id:
                for name in payload.get('institutions') or []:
                    ReferralInstitution.objects.get_or_create(doctor=doctor, name=name, defaults={'is_active': True})
    return {'created': created, 'updated': updated}


# --- Clients -------------------------------------------------------------

def validate_clients(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('clients')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('clients', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    ensure_default_client_types()
    seen = set()
    for index, row in enumerate(rows, start=2):
        try:
            name = _cell(row, 'ClientName')
            centre_code = _cell(row, 'CentreCode').upper()
            type_code = (_cell(row, 'ClientTypeCode') or 'CREDIT').upper()
            if not name:
                raise ValueError('ClientName is required.')
            if not centre_code:
                raise ValueError('CentreCode is required.')
            centre = Centre.objects.filter(code__iexact=centre_code, is_active=True).first()
            if centre is None:
                raise ValueError(f'Centre "{centre_code}" was not found.')
            client_type = ClientType.objects.filter(code__iexact=type_code, is_active=True).first()
            if client_type is None:
                raise ValueError(f'ClientTypeCode "{type_code}" was not found.')
            key = f'{centre.pk}|{type_code}|{name.casefold()}'
            if key in seen:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate client in this file.', {'ClientName': name}))
                continue
            seen.add(key)
            existing = OrganisationClient.objects.filter(
                centre=centre, client_type_code=type_code, name__iexact=name,
            ).first()
            tariff_name = _cell(row, 'TariffName')
            tariff = None
            if tariff_name:
                tariff = Tariff.objects.filter(name__iexact=tariff_name).first()
                if tariff is None:
                    raise ValueError(f'Tariff "{tariff_name}" was not found.')
            payload = {
                'mode': 'update' if existing else 'create',
                'existing_id': _id(existing.pk) if existing else None,
                'centre_id': _id(centre.pk),
                'client_type_id': _id(client_type.pk),
                'client_type_code': client_type.code,
                'name': name,
                'code': _cell(row, 'ClientCode') or (existing.code if existing else ''),
                'tariff_id': _id(tariff.pk) if tariff else None,
                'has_tariff': bool(tariff_name),
                'phone': _cell(row, 'Phone') or (existing.phone if existing else ''),
                'contact_person': _cell(row, 'ContactPerson') or (existing.contact_person if existing else ''),
                'report_email': _cell(row, 'Email') or (existing.report_email if existing else ''),
                'credit_limit': str(_decimal(
                    _cell(row, 'CreditLimit'),
                    existing.credit_limit if existing else Decimal('0'),
                )),
                'address_1': _cell(row, 'Address') or (existing.address_1 if existing else ''),
                'city': _cell(row, 'City') or (existing.city if existing else ''),
                'state': _cell(row, 'State') or (existing.state if existing else ''),
                'show_test_prices': _bool(
                    _cell(row, 'ShowTestPrices'),
                    client_type.show_test_prices_default if not existing else existing.show_test_prices,
                ),
                'is_active': _bool(_cell(row, 'IsActive'), True if not existing else existing.is_active),
            }
            status = 'update' if existing else 'ready'
            message = (
                'Will update client profile. Past visits and invoices stay linked to this client.'
                if existing else 'Ready to create'
            )
            report.outcomes.append(RowOutcome(
                index, status, message,
                {'ClientName': name, 'Centre': centre.code, 'Type': client_type.code, 'Tariff': tariff_name or '—'},
                payload,
            ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'ClientName': _cell(row, 'ClientName')}))
    return report.summarize()


def apply_clients(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    with transaction.atomic():
        for payload in payloads:
            existing_id = payload.get('existing_id')
            if existing_id:
                client = OrganisationClient.objects.select_for_update().get(pk=existing_id)
                client.client_type_id = payload['client_type_id']
                client.client_type_code = payload['client_type_code']
                if payload.get('code'):
                    client.code = payload.get('code') or ''
                if payload.get('has_tariff'):
                    client.tariff_id = payload.get('tariff_id')
                client.phone = payload.get('phone') or ''
                client.contact_person = payload.get('contact_person') or ''
                client.report_email = payload.get('report_email') or ''
                client.credit_limit = Decimal(payload.get('credit_limit') or '0')
                client.address_1 = payload.get('address_1') or ''
                client.city = payload.get('city') or ''
                client.state = payload.get('state') or ''
                client.show_test_prices = bool(payload.get('show_test_prices', True))
                client.is_active = bool(payload.get('is_active', True))
                client.sync_type_fields()
                client.save()
                updated += 1
            else:
                client = OrganisationClient(
                    centre_id=payload['centre_id'],
                    client_type_id=payload['client_type_id'],
                    client_type_code=payload['client_type_code'],
                    name=payload['name'],
                    code=payload.get('code') or '',
                    tariff_id=payload.get('tariff_id'),
                    phone=payload.get('phone') or '',
                    contact_person=payload.get('contact_person') or '',
                    report_email=payload.get('report_email') or '',
                    credit_limit=Decimal(payload.get('credit_limit') or '0'),
                    address_1=payload.get('address_1') or '',
                    city=payload.get('city') or '',
                    state=payload.get('state') or '',
                    show_test_prices=bool(payload.get('show_test_prices', True)),
                    is_active=bool(payload.get('is_active', True)),
                    created_by=actor if getattr(actor, 'is_authenticated', False) else None,
                    approval_status='APPROVED',
                )
                client.sync_type_fields()
                client.save()
                created += 1
    return {'created': created, 'updated': updated}


# --- Tariffs (master) ----------------------------------------------------

def validate_tariffs(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('tariffs')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('tariffs', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    seen = set()
    for index, row in enumerate(rows, start=2):
        try:
            name = _cell(row, 'TariffName')
            if not name:
                raise ValueError('TariffName is required.')
            key = name.casefold()
            if key in seen:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate TariffName in this file.', {'TariffName': name}))
                continue
            seen.add(key)
            existing = Tariff.objects.filter(name__iexact=name).first()
            centre = None
            centre_code = _cell(row, 'CentreCode').upper()
            if centre_code:
                centre = Centre.objects.filter(code__iexact=centre_code, is_active=True).first()
                if centre is None:
                    raise ValueError(f'Centre "{centre_code}" was not found.')
            status = (_cell(row, 'Status') or (existing.status if existing else 'DRAFT')).upper()
            if status not in ('DRAFT', 'APPROVAL', 'INACTIVE'):
                raise ValueError('Status must be DRAFT, APPROVAL, or INACTIVE.')
            effective_from = _date(_cell(row, 'EffectiveFrom'))
            effective_to = _date(_cell(row, 'EffectiveTo'))
            payload = {
                'mode': 'update' if existing else 'create',
                'existing_id': _id(existing.pk) if existing else None,
                'name': name,
                'centre_id': _id(centre.pk) if centre else None,
                'has_centre': bool(centre_code),
                'effective_from': effective_from.isoformat() if effective_from else None,
                'effective_to': effective_to.isoformat() if effective_to else None,
                'has_effective_from': bool(_cell(row, 'EffectiveFrom')),
                'has_effective_to': bool(_cell(row, 'EffectiveTo')),
                'status': status,
                'is_outsource_enabled': _bool(
                    _cell(row, 'IsOutsourceEnabled'),
                    False if not existing else existing.is_outsource_enabled,
                ),
                'is_active': _bool(
                    _cell(row, 'IsActive'),
                    (status != 'INACTIVE') if not existing else existing.is_active,
                ),
                'has_is_outsource_enabled': bool(_cell(row, 'IsOutsourceEnabled')),
                'has_is_active': bool(_cell(row, 'IsActive')),
                'has_status': bool(_cell(row, 'Status')),
            }
            row_status = 'update' if existing else 'ready'
            message = (
                'Will update tariff shell. Existing price lines and billed invoices stay intact.'
                if existing else 'Ready to create'
            )
            report.outcomes.append(RowOutcome(
                index, row_status, message,
                {'TariffName': name, 'Centre': centre_code or '—', 'Status': status},
                payload,
            ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'TariffName': _cell(row, 'TariffName')}))
    return report.summarize()


def apply_tariffs(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    with transaction.atomic():
        for payload in payloads:
            existing_id = payload.get('existing_id')
            actor_user = actor if getattr(actor, 'is_authenticated', False) else None
            if existing_id:
                tariff = Tariff.objects.select_for_update().get(pk=existing_id)
                if payload.get('has_centre'):
                    tariff.centre_id = payload.get('centre_id')
                if payload.get('has_effective_from') and payload.get('effective_from'):
                    tariff.effective_from = date.fromisoformat(payload['effective_from'])
                if payload.get('has_effective_to'):
                    tariff.effective_to = (
                        date.fromisoformat(payload['effective_to']) if payload.get('effective_to') else None
                    )
                if payload.get('has_status'):
                    tariff.status = payload.get('status') or tariff.status
                if payload.get('has_is_outsource_enabled'):
                    tariff.is_outsource_enabled = bool(payload.get('is_outsource_enabled'))
                if payload.get('has_is_active'):
                    tariff.is_active = bool(payload.get('is_active', True))
                tariff.modified_by = actor_user
                tariff.save()
                updated += 1
            else:
                tariff = Tariff(
                    name=payload['name'],
                    centre_id=payload.get('centre_id'),
                    effective_from=date.fromisoformat(payload['effective_from']) if payload.get('effective_from') else timezone.localdate(),
                    effective_to=date.fromisoformat(payload['effective_to']) if payload.get('effective_to') else None,
                    status=payload.get('status') or 'DRAFT',
                    is_outsource_enabled=bool(payload.get('is_outsource_enabled')),
                    is_active=bool(payload.get('is_active', True)),
                    created_by=actor_user,
                    modified_by=actor_user,
                )
                tariff.save()
                created += 1
    return {'created': created, 'updated': updated}


# --- Tariff prices (lab) -------------------------------------------------

def validate_tariff_prices(headers, rows, *, actor=None) -> ValidationReport:
    dataset = get_dataset('tariff_prices')
    missing = _check_headers(dataset, headers)
    report = ValidationReport('tariff_prices', headers_ok=not missing, missing_headers=missing, outcomes=[])
    if missing:
        return report.summarize()
    seen = set()
    for index, row in enumerate(rows, start=2):
        try:
            tariff_name = _cell(row, 'TariffName')
            test_name = normalize_test_name(_cell(row, 'TestName'))
            test_code = _cell(row, 'TestCode').upper()
            if not tariff_name:
                raise ValueError('TariffName is required.')
            if not test_name and not test_code:
                raise ValueError('TestName or TestCode is required.')
            tariff = Tariff.objects.filter(name__iexact=tariff_name).first()
            if tariff is None:
                raise ValueError(f'Tariff "{tariff_name}" was not found.')
            test = None
            if test_code:
                test = Test.objects.filter(code__iexact=test_code).first()
            if test is None and test_name:
                test = Test.objects.filter(name__iexact=test_name).first()
            if test is None:
                raise ValueError('Test was not found. Upload lab tests first, then prices.')
            price = _decimal(_cell(row, 'Price'))
            if price is None:
                raise ValueError('Price is required.')
            if price < 0:
                raise ValueError('Price cannot be negative.')
            key = f'{tariff.pk}|{test.pk}'
            if key in seen:
                report.outcomes.append(RowOutcome(index, 'duplicate', 'Duplicate tariff/test in this file.', {'TariffName': tariff_name, 'Test': test.code}))
                continue
            seen.add(key)
            outsource = _decimal(_cell(row, 'OutsourcePrice'), Decimal('0'))
            percentage = _decimal(_cell(row, 'Percentage'), Decimal('0'))
            existing = TestPrice.objects.filter(tariff=tariff, test=test).first()
            payload = {
                'mode': 'update' if existing else 'create',
                'tariff_id': _id(tariff.pk),
                'test_id': _id(test.pk),
                'price': str(price),
                'outsource_price': str(outsource or 0),
                'percentage': str(percentage or 0),
            }
            status = 'update' if existing else 'ready'
            msg = (
                'Will update tariff price. Already billed invoices keep their original unit price.'
                if existing else 'Ready to create price'
            )
            report.outcomes.append(RowOutcome(
                index, status, msg,
                {'Tariff': tariff.name, 'Test': test.code, 'TestName': test.name, 'Price': str(price)},
                payload,
            ))
        except Exception as exc:
            report.outcomes.append(RowOutcome(index, 'error', str(exc), {'TariffName': _cell(row, 'TariffName'), 'TestName': _cell(row, 'TestName')}))
    return report.summarize()


def apply_tariff_prices(payloads, *, actor=None) -> dict:
    created = 0
    updated = 0
    with transaction.atomic():
        for payload in payloads:
            _, was_created = TestPrice.objects.update_or_create(
                tariff_id=payload['tariff_id'], test_id=payload['test_id'],
                defaults={
                    'price': Decimal(payload['price']),
                    'outsource_price': Decimal(payload.get('outsource_price') or '0'),
                    'percentage': Decimal(payload.get('percentage') or '0'),
                },
            )
            if was_created:
                created += 1
            else:
                updated += 1
    return {'created': created, 'updated': updated}


# --- Registry ------------------------------------------------------------

register(Dataset(
    key='lab_tests',
    label='Laboratory tests',
    description='Create new tests or update existing ones by TestName. Codes stay fixed. Optional Price + TariffName upserts a tariff price without changing past orders/invoices.',
    columns=[
        Column('TestName', True, 'Required. Unique test name.'),
        Column('ServiceGroupName', False, 'Preferred. Created if missing.'),
        Column('ServiceGroupCode', False, 'Single digit 0-9 when creating a group.'),
        Column('Department', False, 'Defaults to PATHOLOGY.'),
        Column('DepartmentCode', False, 'Single digit. Defaults to 1.'),
        Column('SampleVolume', False),
        Column('CollectionRequirements', False),
        Column('HandlingInstructions', False),
        Column('IsOutsourceable', False, 'yes/no'),
        Column('CommentsRequired', False, 'yes/no'),
        Column('IsActive', False, 'yes/no — default yes'),
        Column('TariffName', False, 'Required only when Price is set.'),
        Column('Price', False, 'Optional lab price on the named tariff.'),
    ],
    sample_rows=[{
        'TestName': 'Full blood count', 'ServiceGroupName': 'Haematology', 'ServiceGroupCode': '1',
        'Department': 'HAEMATOLOGY', 'DepartmentCode': '1', 'SampleVolume': '3 mL',
        'IsActive': 'yes', 'TariffName': '', 'Price': '',
    }],
    validate_rows=validate_lab_tests,
    apply_rows=apply_lab_tests,
))

register(Dataset(
    key='imaging_procedures',
    label='Radiology procedures',
    description='Create new procedures or update existing ones by ProcedureName (pricelist-safe). Codes stay fixed. ModalityType required. Past exams/reports/invoices are never rewritten.',
    columns=[
        Column('ProcedureName', True),
        Column('ModalityType', True, 'XRAY, CT, MRI, US, MAMMO, ECG, or OTHER'),
        Column('Code', False, 'Unique. Leave blank to auto-assign. Do not reuse one code for many procedures.'),
        Column('IsActive', False),
        Column('TariffName', False),
        Column('Price', False),
    ],
    sample_rows=[{
        'ProcedureName': 'Chest X-ray PA', 'ModalityType': 'XRAY', 'Code': '', 'IsActive': 'yes',
        'TariffName': '', 'Price': '',
    }],
    validate_rows=validate_imaging,
    apply_rows=apply_imaging,
))

register(Dataset(
    key='referral_doctors',
    label='Referring doctors',
    description='Create or update referring physicians (match by DoctorCode or name+centre). DoctorCode auto-assigned when blank and never reassigned.',
    columns=[
        Column('FirstName', True),
        Column('LastName', True),
        Column('CentreCode', True, 'Existing centre code, e.g. NWS'),
        Column('DoctorCode', False, 'Leave blank to auto-assign.'),
        Column('Title', False),
        Column('FacilityName', False),
        Column('Phone', False),
        Column('Email', False),
        Column('CommissionType', False, 'PERCENT or FIXED — default PERCENT'),
        Column('CommissionValue', False, 'Default 0'),
        Column('BankName', False),
        Column('AccountName', False),
        Column('AccountNumber', False),
        Column('Institutions', False, 'Pipe-separated clinic names'),
        Column('AppearOnReports', False),
        Column('IsActive', False),
    ],
    sample_rows=[{
        'FirstName': 'Ada', 'LastName': 'Okoro', 'CentreCode': 'NWS', 'DoctorCode': '',
        'Title': 'Dr', 'FacilityName': 'City Clinic', 'CommissionType': 'PERCENT',
        'CommissionValue': '10', 'Institutions': 'City Clinic|General Hospital',
    }],
    validate_rows=validate_doctors,
    apply_rows=apply_doctors,
))

register(Dataset(
    key='clients',
    label='Organisation clients',
    description='Create or update Credit / On Payment / Default clients for a centre (match by name + type + centre). Past visits stay linked.',
    columns=[
        Column('ClientName', True),
        Column('CentreCode', True),
        Column('ClientTypeCode', True, 'CREDIT, ON_PAYMENT, or DEFAULT'),
        Column('ClientCode', False),
        Column('TariffName', False),
        Column('Phone', False),
        Column('ContactPerson', False),
        Column('Email', False),
        Column('CreditLimit', False),
        Column('Address', False),
        Column('City', False),
        Column('State', False),
        Column('ShowTestPrices', False),
        Column('IsActive', False),
    ],
    sample_rows=[{
        'ClientName': 'Acme Health Ltd', 'CentreCode': 'NWS', 'ClientTypeCode': 'CREDIT',
        'TariffName': '', 'CreditLimit': '500000', 'ShowTestPrices': 'no',
    }],
    validate_rows=validate_clients,
    apply_rows=apply_clients,
))

register(Dataset(
    key='tariffs',
    label='Tariffs (master)',
    description='Create or update tariff shells by TariffName. Use Tariff prices (or lab/imaging Price columns) for line prices. Billed invoices keep original amounts.',
    columns=[
        Column('TariffName', True),
        Column('CentreCode', False),
        Column('EffectiveFrom', False, 'YYYY-MM-DD'),
        Column('EffectiveTo', False, 'YYYY-MM-DD'),
        Column('Status', False, 'DRAFT, APPROVAL, or INACTIVE'),
        Column('IsOutsourceEnabled', False),
        Column('IsActive', False),
    ],
    sample_rows=[{
        'TariffName': 'Walk-in 2026', 'CentreCode': 'NWS', 'EffectiveFrom': '2026-01-01',
        'Status': 'APPROVAL', 'IsActive': 'yes',
    }],
    validate_rows=validate_tariffs,
    apply_rows=apply_tariffs,
))

register(Dataset(
    key='tariff_prices',
    label='Tariff prices (laboratory)',
    description='Create or update prices on existing tests/tariffs (by TestName or TestCode). Does not alter already billed invoice lines.',
    columns=[
        Column('TariffName', True),
        Column('TestName', False, 'Required if TestCode blank.'),
        Column('TestCode', False, 'Required if TestName blank.'),
        Column('Price', True),
        Column('OutsourcePrice', False),
        Column('Percentage', False),
    ],
    sample_rows=[{
        'TariffName': 'Walk-in 2026', 'TestName': 'Full blood count', 'TestCode': '', 'Price': '5500',
        'OutsourcePrice': '0', 'Percentage': '0',
    }],
    validate_rows=validate_tariff_prices,
    apply_rows=apply_tariff_prices,
))

# Parameter, format, kit, and microbiology sheets. Import registers them.
from laboratory import parameter_sheets as _parameter_sheets  # noqa: E402, F401
