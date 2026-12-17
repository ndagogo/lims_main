"""Department queues follow the registering centre's payment rule.

A row with no invoice stays visible so work started before billing can still be
finished. A billed row is hidden while that invoice is unpaid. A part-paid
invoice is visible only when the visit was registered at a centre that allows
part-paid processing. Work that has already started stays on the bench if that
switch is later turned off. Result release and dispatch are not decided here.
"""
from django.db.models import Exists, OuterRef, Q

from billing.models import InvoiceItem


def imaging_order_started_q():
    """An imaging order whose exam has already been started."""
    return (
        Q(exam__started_at__isnull=False)
        | Q(status__in=['IN_PROGRESS', 'COMPLETED'])
        | Q(exam__status__in=['IN_PROGRESS', 'ACQUIRED'])
    )


def imaging_exam_started_q():
    """A radiology exam that has already been started."""
    return Q(started_at__isnull=False) | Q(status__in=['IN_PROGRESS', 'ACQUIRED'])


def _order_prefix(field):
    if field == 'lab_order_id':
        return 'lab_order__'
    if field == 'imaging_order_id':
        return 'imaging_order__'
    raise ValueError(f'Unsupported invoice line link: {field}')


def _cleared_items(linked, prefix):
    """Invoice lines that are paid, or part-paid at a centre that allows it."""
    return linked.filter(
        Q(invoice__status='PAID')
        | Q(
            invoice__status='PART_PAID',
            **{f'{prefix}visit__centre__allow_part_paid_processing': True},
        )
    )


def settled(qs, field, outer='pk', *, started_q=None, retain_started=False):
    """Hide billed work that the registering centre has not cleared.

    retain_started is for rows that only exist after collection or reporting.
    Those stay listed even if the centre later requires full payment.
    started_q keeps individual rows that have already begun.
    """
    if retain_started:
        return qs
    prefix = _order_prefix(field)
    linked = InvoiceItem.objects.filter(**{field: OuterRef(outer)})
    cleared = _cleared_items(linked, prefix)
    qs = qs.annotate(_hfdn_billed=Exists(linked), _hfdn_cleared=Exists(cleared))
    hidden = Q(_hfdn_billed=True, _hfdn_cleared=False)
    if started_q is not None:
        return qs.exclude(hidden & ~started_q)
    return qs.exclude(hidden)


def _centre_allows_part_paid(centre):
    return bool(getattr(centre, 'allow_part_paid_processing', False))


def items_cleared_for_processing(items, centre):
    """True when a billed order may start, using the registering centre's rule."""
    if items.filter(invoice__status='PAID').exists():
        return True
    if _centre_allows_part_paid(centre) and items.filter(invoice__status='PART_PAID').exists():
        return True
    return False


def lab_collection_allowed(order):
    """Collection needs a cleared invoice line. An unbilled order cannot be collected."""
    items = InvoiceItem.objects.filter(lab_order=order)
    if not items.exists():
        return False
    return items_cleared_for_processing(items, order.visit.centre)


def lab_orders_blocked_for_processing(order_ids):
    """Billed lab orders the registering centre has not cleared for the bench."""
    if not order_ids:
        return set()
    blocked = set()
    cleared = set()
    items = InvoiceItem.objects.filter(lab_order_id__in=order_ids).select_related(
        'invoice', 'lab_order__visit__centre',
    )
    for item in items:
        if item.invoice.status == 'CANCELLED':
            continue
        blocked.add(item.lab_order_id)
        if item.invoice.status == 'PAID':
            cleared.add(item.lab_order_id)
        elif item.invoice.status == 'PART_PAID' and _centre_allows_part_paid(item.lab_order.visit.centre):
            cleared.add(item.lab_order_id)
    return blocked - cleared


def _exam_has_started(exam):
    if exam is None:
        return False
    if exam.started_at:
        return True
    return exam.status in ('IN_PROGRESS', 'ACQUIRED')


def imaging_payment_complete(*, order_id=None, exam_id=None, report_id=None):
    """True when radiology may work the study under the registering centre's rule.

    An exam that has already started stays actionable if the switch is later turned off.
    A study with no invoice stays actionable, matching orders created before billing.
    """
    from radiology.models import ImagingOrder, RadiologyExam, RadiologyReport

    order = None
    exam = None
    if order_id:
        order = ImagingOrder.objects.select_related('visit__centre').filter(pk=order_id).first()
        if order is not None:
            exam = getattr(order, 'exam', None)
    elif exam_id:
        exam = RadiologyExam.objects.select_related('order__visit__centre').filter(pk=exam_id).first()
        order = exam.order if exam is not None else None
    elif report_id:
        report = RadiologyReport.objects.select_related('exam__order__visit__centre').filter(pk=report_id).first()
        exam = report.exam if report is not None else None
        order = exam.order if exam is not None else None
    else:
        return False
    if order is None:
        return False
    if _exam_has_started(exam):
        return True
    items = InvoiceItem.objects.filter(imaging_order_id=order.pk)
    if not items.exists():
        return True
    return items_cleared_for_processing(items, order.visit.centre)
