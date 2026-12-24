"""Modified approval and result dispatch, shared by radiology and laboratory."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from django.core.files.base import ContentFile

from core.models import ResultLedger, ResultVersionArchive, UserCentreAccess


REASON_LABEL = 'Reason For Modification'


def _in_group(user, *names):
    return user.groups.filter(name__in=names).exists()


def user_can_approve_radiology(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or _in_group(user, 'Platform Administrator'):
        return True
    return user.has_perm('radiology.approve_result') or user.has_perm('radiology.authenticate_result')


def user_can_dispatch_radiology(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or _in_group(user, 'Platform Administrator'):
        return True
    return user.has_perm('radiology.dispatch_result')


def user_can_modify_radiology(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or _in_group(user, 'Platform Administrator', 'Radiologist'):
        return True
    return user.has_perm('radiology.modify_result')


def user_can_dispatch_laboratory(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or _in_group(user, 'Platform Administrator', 'Lab Manager'):
        return True
    return user.has_perm('laboratory.release_labresult') or user.has_perm('laboratory.dispatch_lab_result')


def user_can_modify_laboratory(user):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or _in_group(user, 'Platform Administrator', 'Lab Manager'):
        return True
    return user.has_perm('laboratory.modify_lab_result')


def user_can_open_modify(user):
    return user_can_modify_radiology(user) or user_can_modify_laboratory(user)


def user_can_open_dispatch(user):
    return user_can_dispatch_radiology(user) or user_can_dispatch_laboratory(user)


def _sees_centre(user, centre):
    if user.is_superuser:
        return True
    return UserCentreAccess.objects.filter(
        user=user, centre=centre, centre__is_active=True, can_view=True,
    ).exists()


def _require_reason(reason):
    text = (reason or '').strip()
    if not text:
        raise ValidationError(f'{REASON_LABEL} is required.')
    return text


def _write(kind, service, visit, object_type, object_id, actor, summary='', reason='', request=None):
    row = ResultLedger.objects.create(
        kind=kind, service=service, visit=visit, object_type=object_type,
        object_id=str(object_id), summary=(summary or '')[:200], reason=reason or '', actor=actor,
    )
    from core.audit import record_audit
    record_audit(
        actor=actor, action=f'RESULT_{kind}', object_type=object_type, object_id=str(object_id),
        request=request, centre=getattr(visit, 'centre', None),
        visit_ref=getattr(visit, 'visit_id', '') or '', result_ref=str(object_id),
        reason=reason or '', new_values={'service': service, 'summary': summary, 'ledger_id': row.pk},
        category='CLINICAL',
    )
    return row


def record_dispatch(*, user, service, visit, object_type, object_id, summary, request=None):
    """Always append a dispatch row, including when the same result is dispatched again."""
    return _write('DISPATCH', service, visit, object_type, object_id, user, summary=summary, request=request)


def approve_radiology_report(user, report, request=None):
    if not user_can_approve_radiology(user):
        raise PermissionDenied('You do not have the right to approve a radiology result.')
    visit = report.exam.order.visit
    if not _sees_centre(user, visit.centre):
        raise PermissionDenied('You cannot approve a result outside your centre.')
    if report.author_id == user.id and not user.is_superuser:
        centre = report.exam.order.visit.centre
        if not centre.allow_same_user_radiology_approval:
            raise PermissionDenied('The reporting radiologist cannot approve their own result.')
    if report.status != 'FINAL':
        raise ValidationError('Only a reported result can be approved.')
    report.status = 'APPROVED'
    report.approved_at = timezone.now()
    report.approved_by = user
    report.save(update_fields=['status', 'approved_at', 'approved_by', 'updated_at'])
    _notify_radiology_approved(report, user)
    _write(
        'APPROVE', 'RADIOLOGY', visit, 'RadiologyReport', report.pk, user,
        summary=f'{visit.visit_id} approved for dispatch', request=request,
    )
    return report


def _notify_radiology_approved(report, user):
    """Same result-ready message the laboratory sends on release. Dispatch can send again later."""
    try:
        from communications.messaging import EVENT_RESULT_READY, notify_patient
        visit = report.exam.order.visit
        modality = getattr(report.exam.order, 'modality', None)
        notify_patient(
            event_key=EVENT_RESULT_READY,
            visit=visit,
            user=user,
            idempotency_key=f'result-ready:radiology:{report.pk}',
            extra={'test_name': modality.name if modality is not None else 'Radiology'},
        )
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Radiology approval notice failed')


def dispatch_radiology_report(user, report, request=None):
    if not user_can_dispatch_radiology(user):
        raise PermissionDenied('You do not have the right to dispatch a radiology result.')
    visit = report.exam.order.visit
    if not _sees_centre(user, visit.centre):
        raise PermissionDenied('You cannot dispatch a result outside your centre.')
    summary = f'{visit.visit_id} radiology result'
    if report.status in ('RELEASED', 'AMENDED'):
        record_dispatch(
            user=user, service='RADIOLOGY', visit=visit, object_type='RadiologyReport',
            object_id=report.pk, summary=summary, request=request,
        )
        return report
    if report.status != 'APPROVED':
        raise ValidationError('Approve the reported result before dispatch.')
    from billing.eligibility import assert_radiology_report_releasable
    assert_radiology_report_releasable(report)
    with transaction.atomic():
        report.status = 'RELEASED'
        report.released_at = timezone.now()
        report.released_by = user
        report.save(update_fields=['status', 'released_at', 'released_by', 'updated_at'])
        order = report.exam.order
        order.status = 'COMPLETED'
        order.save(update_fields=['status', 'updated_at'])
        record_dispatch(
            user=user, service='RADIOLOGY', visit=visit, object_type='RadiologyReport',
            object_id=report.pk, summary=summary, request=request,
        )
    from radiology.activity import record_exam_activity
    record_exam_activity(
        report.exam, action='REPORT_RELEASED', user=user,
        from_status=report.exam.status, to_status=report.exam.status, request=request,
    )
    return report


def _lab_snapshot(result):
    return {
        'status': result.status,
        'version': result.version,
        'narrative': result.narrative,
        'remarks': result.remarks,
        'configuration_snapshot': result.configuration_snapshot or {},
        'values': [
            {
                'parameter_id': str(row.parameter_id),
                'code': getattr(row.parameter, 'code', ''),
                'name': getattr(row.parameter, 'name', ''),
                'value': row.value,
                'flag': row.flag,
                'comment': row.comment,
                'reference_display': row.reference_display,
            }
            for row in result.values.select_related('parameter')
        ],
    }


def _radiology_snapshot(report):
    return {
        'status': report.status,
        'version': report.version,
        'indication': report.indication,
        'technique': report.technique,
        'findings': report.findings,
        'impression': report.impression,
        'recommendations': report.recommendations,
        'extra_values': dict(report.extra_values or {}),
        'addendum': report.addendum,
        'configuration_snapshot': report.configuration_snapshot or {},
    }


def _store_archive(*, ledger, service, visit, object_type, object_id, version, snapshot, pdf_bytes, actor):
    archive = ResultVersionArchive.objects.create(
        ledger=ledger,
        service=service,
        visit=visit,
        object_type=object_type,
        object_id=str(object_id),
        version=version,
        snapshot=snapshot or {},
        actor=actor,
    )
    if pdf_bytes:
        archive.pdf.save(
            f'{service.lower()}-{object_id}-v{version}.pdf',
            ContentFile(pdf_bytes),
            save=True,
        )
    return archive


def archive_laboratory_result(result, ledger, user, *, version=None):
    pdf_bytes = b''
    try:
        from laboratory.reports import build_result_pdf
        pdf_bytes = build_result_pdf(result, letterhead=True)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Could not freeze the laboratory PDF before modification')
    return _store_archive(
        ledger=ledger,
        service='LABORATORY',
        visit=result.sample.order.visit,
        object_type='LabResult',
        object_id=result.pk,
        version=result.version if version is None else version,
        snapshot=_lab_snapshot(result),
        pdf_bytes=pdf_bytes,
        actor=user,
    )


def archive_radiology_report(report, ledger, user):
    pdf_bytes = b''
    try:
        from radiology.reports import build_radiology_report_pdf
        pdf_bytes = build_radiology_report_pdf(report, letterhead=True)
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Could not freeze the radiology PDF before modification')
    return _store_archive(
        ledger=ledger,
        service='RADIOLOGY',
        visit=report.exam.order.visit,
        object_type='RadiologyReport',
        object_id=report.pk,
        version=report.version,
        snapshot=_radiology_snapshot(report),
        pdf_bytes=pdf_bytes,
        actor=user,
    )


def _workflow_step_for_result(result):
    return {
        'DRAFT': 'RESULT_ENTRY',
        'SUBMITTED': 'REVIEW',
        'REVIEWED': 'REVIEW',
        'AUTHENTICATED': 'AUTHENTICATED',
    }.get(result.status, 'RESULT_ENTRY')


def reopen_completed_workflow_for_modification(lab_order, user=None):
    """Reopen a completed order when its result is back in the modification lifecycle."""
    from laboratory.models import LabResult
    from workflows.services import reopen_lab_workflow

    result = LabResult.objects.filter(sample__order=lab_order).select_related('sample').first()
    if result is None or result.status in ('RELEASED', 'AMENDED'):
        return None
    returned = ResultLedger.objects.filter(
        kind='MODIFY', object_type='LabResult', object_id=str(result.pk),
    ).exists()
    if not returned and result.version <= 1:
        return None
    ensure_laboratory_archive(result, user)
    return reopen_lab_workflow(
        lab_order,
        step_code=_workflow_step_for_result(result),
        user=user,
        note='Reopened for modified approval',
    )


def ensure_laboratory_archive(result, user=None):
    """Keep a previous-version copy for a result already returned before archives existed."""
    if ResultVersionArchive.objects.filter(service='LABORATORY', object_id=str(result.pk)).exists():
        return None
    ledger = ResultLedger.objects.filter(
        kind='MODIFY', object_type='LabResult', object_id=str(result.pk),
    ).order_by('-created_at').first()
    if ledger is None:
        return None
    version = result.version
    if result.status not in ('AUTHENTICATED', 'RELEASED', 'AMENDED') and version > 1:
        version -= 1
    return archive_laboratory_result(result, ledger, user or ledger.actor, version=version)


def return_radiology_for_modification(user, report, reason, request=None):
    if not user_can_modify_radiology(user):
        raise PermissionDenied('You do not have the right to modify a radiology result.')
    visit = report.exam.order.visit
    if not _sees_centre(user, visit.centre):
        raise PermissionDenied('You cannot modify a result outside your centre.')
    text = _require_reason(reason)
    if report.status not in ('FINAL', 'APPROVED', 'RELEASED', 'AMENDED'):
        raise ValidationError('Only a reported result can be returned for modification.')
    previous = report.status
    with transaction.atomic():
        from radiology.models import RadiologyReportRevision
        RadiologyReportRevision.objects.get_or_create(
            report=report,
            version=report.version,
            defaults={
                'change_type': 'AMENDMENT',
                'snapshot': _radiology_snapshot(report),
                'changed_by': user,
                'reason': text,
            },
        )
        ledger = _write(
            'MODIFY', 'RADIOLOGY', visit, 'RadiologyReport', report.pk, user,
            summary=f'{visit.visit_id} returned from {previous}', reason=text, request=request,
        )
        archive_radiology_report(report, ledger, user)
        report.status = 'DRAFT'
        report.version += 1
        report.finalized_at = None
        report.finalized_by = None
        report.approved_at = None
        report.approved_by = None
        report.released_at = None
        report.released_by = None
        report.save(update_fields=[
            'status', 'version', 'finalized_at', 'finalized_by', 'approved_at', 'approved_by',
            'released_at', 'released_by', 'updated_at',
        ])
        order = report.exam.order
        if order.status == 'COMPLETED':
            order.status = 'IN_PROGRESS'
            order.save(update_fields=['status', 'updated_at'])
    return report


def dispatch_laboratory_result(user, result, request=None):
    if not user_can_dispatch_laboratory(user):
        raise PermissionDenied('You do not have the right to dispatch a laboratory result.')
    visit = result.sample.order.visit
    if not _sees_centre(user, visit.centre):
        raise PermissionDenied('You cannot dispatch a result outside your centre.')
    summary = f'{visit.visit_id} laboratory result'
    if result.status in ('RELEASED', 'AMENDED'):
        record_dispatch(
            user=user, service='LABORATORY', visit=visit, object_type='LabResult',
            object_id=result.pk, summary=summary, request=request,
        )
        return result
    if result.status != 'AUTHENTICATED':
        raise ValidationError('Only an authenticated laboratory result can be dispatched.')
    from core.staff_api import call_action, describe
    from laboratory.api import LabResultViewSet
    # The finished result goes out now. Tests still in progress on this visit are sent later.
    status, body = call_action(LabResultViewSet, 'release', user, result.pk, {
        'confirm_partial_release': '1',
    })
    if status >= 400:
        raise ValidationError(describe(body))
    result.refresh_from_db()
    return result


def return_laboratory_for_modification(user, result, reason, request=None):
    if not user_can_modify_laboratory(user):
        raise PermissionDenied('You do not have the right to modify a laboratory result.')
    visit = result.sample.order.visit
    if not _sees_centre(user, visit.centre):
        raise PermissionDenied('You cannot modify a result outside your centre.')
    text = _require_reason(reason)
    if result.status not in ('AUTHENTICATED', 'RELEASED', 'AMENDED'):
        raise ValidationError('Only a dispatched or authenticated laboratory result can be returned for modification.')
    from laboratory.models import ResultReview
    previous = result.status
    with transaction.atomic():
        ResultReview.objects.create(
            result=result, action='AMENDED', reviewer=user,
            note=f'{REASON_LABEL}: {text}',
            snapshot=_lab_snapshot(result),
        )
        ledger = _write(
            'MODIFY', 'LABORATORY', visit, 'LabResult', result.pk, user,
            summary=f'{visit.visit_id} returned from {previous}', reason=text, request=request,
        )
        archive_laboratory_result(result, ledger, user)
        result.status = 'DRAFT'
        result.version += 1
        result.released_at = None
        result.released_by = None
        result.authenticated_at = None
        result.authenticated_by = None
        result.reviewed_at = None
        result.reviewed_by = None
        result.save(update_fields=[
            'status', 'version', 'released_at', 'released_by',
            'authenticated_at', 'authenticated_by', 'reviewed_at', 'reviewed_by', 'updated_at',
        ])
        sample = result.sample
        if sample.status in ('AUTHENTICATED', 'RELEASED', 'UNDER_REVIEW'):
            sample.status = 'RESULT_ENTERED'
            sample.save(update_fields=['status', 'updated_at'])
        order = sample.order
        if order.status == 'COMPLETED':
            order.status = 'IN_PROGRESS'
            order.save(update_fields=['status', 'updated_at'])
        from workflows.services import reopen_lab_workflow
        reopen_lab_workflow(order, step_code='RESULT_ENTRY', user=user, note=text)
    return result


def visit_results(user, visit_id):
    from laboratory.models import LabResult
    from patients.models import Visit
    from radiology.models import RadiologyReport

    number = (visit_id or '').strip()
    visit = Visit.objects.filter(visit_id__iexact=number).select_related('patient', 'centre').first()
    if visit is None or not _sees_centre(user, visit.centre):
        return None, [], []
    returned_ids = set(
        ResultLedger.objects.filter(kind='MODIFY', visit=visit).values_list('object_id', flat=True)
    )
    reports = []
    if user_can_modify_radiology(user):
        reports = list(
            RadiologyReport.objects.select_related('exam__order__modality', 'exam__order__procedure', 'author')
            .filter(exam__order__visit=visit)
            .exclude(status='DRAFT')
            .order_by('-updated_at')
        )
        reports.extend(
            RadiologyReport.objects.select_related('exam__order__modality', 'exam__order__procedure', 'author')
            .filter(exam__order__visit=visit, status='DRAFT', pk__in=returned_ids)
            .order_by('-updated_at')
        )
    results = []
    if user_can_modify_laboratory(user):
        results = list(
            LabResult.objects.select_related('sample__order__test')
            .filter(sample__order__visit=visit)
            .exclude(status='DRAFT')
            .order_by('-updated_at')
        )
        results.extend(
            LabResult.objects.select_related('sample__order__test')
            .filter(sample__order__visit=visit, status='DRAFT', pk__in=returned_ids)
            .order_by('-updated_at')
        )
    return visit, reports, results
