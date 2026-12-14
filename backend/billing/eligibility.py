"""Shared release-eligibility checks (documents, payment, workflow)."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q

from billing.models import InvoiceItem

PREVIEW_BLOCKED_MESSAGE = 'Contact the admin, there maybe pending issues. Thanks'
UNPAID_DISPATCH_MESSAGE = (
    'This bill is not fully paid. Results cannot be dispatched until payment is complete. '
    'Contact the admin, there maybe pending issues. Thanks'
)


class ReleaseBlocker:
    def __init__(self, code, message):
        self.code = code
        self.message = message

    def as_dict(self):
        return {'code': self.code, 'message': self.message}


def visit_invoices_fully_paid(visit):
    """True when every non-cancelled linked invoice is PAID with no outstanding balance."""
    from billing.adjustments import invoice_balance

    linked = InvoiceItem.objects.filter(
        Q(lab_order__visit=visit) | Q(imaging_order__visit=visit),
    ).select_related('invoice')
    invoices = {
        item.invoice_id: item.invoice
        for item in linked
        if item.invoice_id and item.invoice.status != 'CANCELLED'
    }
    if not invoices:
        return True
    for invoice in invoices.values():
        if invoice.status != 'PAID':
            return False
        if invoice_balance(invoice) > Decimal('0.01'):
            return False
    return True


def check_visit_release(visit, *, check_workflow=True, exclude_lab_order_id=None):
    from core.patient_forms import visit_patient_form_ok

    blockers = []
    if not visit_patient_form_ok(visit):
        blockers.append(ReleaseBlocker(
            'missing_document',
            'A referral or registration form must be uploaded before result release.',
        ))
    linked = InvoiceItem.objects.filter(Q(lab_order__visit=visit) | Q(imaging_order__visit=visit))
    if linked.exists() and not visit_invoices_fully_paid(visit):
        blockers.append(ReleaseBlocker('unpaid_invoice', UNPAID_DISPATCH_MESSAGE))
    if check_workflow:
        try:
            from workflows.services import workflow_release_blockers
            for reason in workflow_release_blockers(visit, exclude_lab_order_id=exclude_lab_order_id):
                blockers.append(ReleaseBlocker('workflow', reason))
        except ImportError:
            pass
    return blockers


def _raise_release_blocked(blockers):
    """Raise an API-safe validation error (DRF when available)."""
    if not blockers:
        return
    message = blockers[0].message
    if len(blockers) > 1:
        message = ' '.join(row.message for row in blockers)
    try:
        from rest_framework.exceptions import ValidationError as APIValidationError
        raise APIValidationError(message)
    except ImportError:
        raise ValidationError(message)


def sibling_workflow_release_blockers(result):
    """Soft blockers: other orders on the same visit that are not release-ready."""
    try:
        from workflows.services import workflow_release_blockers
    except ImportError:
        return []
    return workflow_release_blockers(
        result.sample.order.visit,
        exclude_lab_order_id=result.sample.order_id,
    )


def assert_lab_result_releasable(result, *, confirm_partial=False):
    """Hard blockers always apply. Sibling workflow waits ask for confirm_partial=True."""
    visit = result.sample.order.visit
    hard = check_visit_release(visit, check_workflow=False)
    _raise_release_blocked(hard)
    soft = sibling_workflow_release_blockers(result)
    if soft and not confirm_partial:
        joined = ' '.join(soft)
        message = (
            f'{joined} Confirm release of the ready result and leave unfinished test(s) for later.'
        )
        _raise_release_blocked([ReleaseBlocker('partial_release_confirm', message)])
    return True


def assert_radiology_report_releasable(report):
    """Imaging release follows the visit documents and payment. An open laboratory order does not hold it."""
    blockers = check_visit_release(report.exam.order.visit, check_workflow=False)
    _raise_release_blocked(blockers)
    return True


def release_eligibility_payload(visit):
    blockers = check_visit_release(visit)
    return {
        'eligible': not blockers,
        'blockers': [b.as_dict() for b in blockers],
    }
