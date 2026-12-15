"""Accountant financial reports: period aggregates and CSV / Excel / PDF export."""
import csv
import io
from datetime import datetime, time, timedelta
from decimal import Decimal
from html import escape

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse
from django.utils import timezone

from billing.models import DiscountRequest, Invoice, Payment, Refund
from core.models import Centre
from patients.models import Visit

PERIOD_CHOICES = (
    ('daily', 'Today'),
    ('weekly', 'This week'),
    ('monthly', 'This month'),
    ('annual', 'This year'),
    ('custom', 'Custom range'),
)
PAYMENT_METHOD_CHOICES = (
    ('CASH', 'Cash'),
    ('POS', 'POS'),
    ('TRANSFER', 'Transfer'),
    ('CARD', 'Card'),
    ('HMO', 'HMO'),
    ('CREDIT', 'Credit'),
)
DATASETS = (
    ('summary', 'Executive summary'),
    ('payments', 'Payments / collections'),
    ('invoices', 'Invoices'),
    ('discounts', 'Discounts'),
    ('visits', 'Visits'),
)


def resolve_period(period, start_raw=None, end_raw=None):
    """Return inclusive local-date window and a label for the selected period."""
    now = timezone.localtime()
    today = now.date()
    period = (period or 'daily').strip().lower()
    if period not in dict(PERIOD_CHOICES):
        period = 'daily'
    if period == 'custom':
        start_date = _parse_date(start_raw) or today
        end_date = _parse_date(end_raw) or start_date
        if end_date < start_date:
            start_date, end_date = end_date, start_date
        label = f'{start_date.isoformat()} to {end_date.isoformat()}'
    elif period == 'weekly':
        start_date = today - timedelta(days=today.weekday())
        end_date = today
        label = f'Week of {start_date.isoformat()}'
    elif period == 'monthly':
        start_date = today.replace(day=1)
        end_date = today
        label = start_date.strftime('%B %Y')
    elif period == 'annual':
        start_date = today.replace(month=1, day=1)
        end_date = today
        label = start_date.strftime('%Y')
    else:
        start_date = today
        end_date = today
        label = today.isoformat()
        period = 'daily'
    start_dt = timezone.make_aware(datetime.combine(start_date, time.min))
    end_dt = timezone.make_aware(datetime.combine(end_date, time.max))
    return period, start_dt, end_dt, label


def _parse_date(raw):
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _money(value):
    return Decimal(value or 0).quantize(Decimal('0.01'))


def referral_label(visit):
    """Referring doctor on a payment or visit row. Self-referrals stay SELF."""
    from django.core.exceptions import ObjectDoesNotExist

    if (getattr(visit, 'referral_source', '') or '').upper() == 'SELF':
        return 'SELF'
    doctor = None
    try:
        doctor = visit.referral_attribution.doctor
    except (ObjectDoesNotExist, AttributeError):
        doctor = None
    if doctor is not None and not getattr(doctor, 'is_default_placeholder', False):
        name = ' '.join(
            part for part in (doctor.title, doctor.first_name, doctor.last_name)
            if (part or '').strip()
        )
        if name:
            return name
    display = getattr(visit, 'get_referral_source_display', None)
    return display() if callable(display) else (getattr(visit, 'referral_source', '') or '')


def _centre_scope(user, centre_id=None):
    centres = Centre.objects.filter(is_active=True).order_by('name')
    if not user.is_superuser:
        centres = centres.filter(user_access__user=user, user_access__can_view=True).distinct()
    centre_ids = list(centres.values_list('pk', flat=True))
    selected = None
    if centre_id:
        selected = centres.filter(pk=centre_id).first()
        if selected:
            centre_ids = [selected.pk]
    return centres, centre_ids, selected


def build_accountant_report(
    user,
    period='daily',
    centre_id=None,
    start=None,
    end=None,
    method=None,
    bank_name=None,
    bank_id=None,
):
    period, start_dt, end_dt, label = resolve_period(period, start, end)
    centres, centre_ids, selected_centre = _centre_scope(user, centre_id)

    method = (method or '').strip().upper()
    if method and method not in dict(PAYMENT_METHOD_CHOICES):
        method = ''
    bank_name = (bank_name or '').strip()
    bank_id = (bank_id or '').strip()

    from core.models import CentreBank
    bank_options = CentreBank.objects.filter(is_active=True).select_related('centre').order_by(
        'centre__code', 'bank_name', 'account_number',
    )
    if centre_ids is not None:
        bank_options = bank_options.filter(centre_id__in=centre_ids)
    bank_name_choices = sorted({
        (row.bank_name or '').strip()
        for row in bank_options
        if (row.bank_name or '').strip()
    })

    payments = Payment.objects.filter(
        status='CONFIRMED', created_at__gte=start_dt, created_at__lte=end_dt,
    ).select_related(
        'invoice__visit__patient', 'invoice__visit__centre', 'invoice__visit__referral_attribution__doctor',
        'received_by', 'centre_bank',
    )
    invoices = Invoice.objects.filter(
        created_at__gte=start_dt, created_at__lte=end_dt,
    ).select_related('visit__patient', 'visit__centre').prefetch_related('payments')
    discounts = DiscountRequest.objects.filter(
        created_at__gte=start_dt, created_at__lte=end_dt,
    ).select_related('invoice__visit__patient', 'invoice__visit__centre', 'requested_by', 'reviewed_by')
    visits = Visit.objects.filter(
        created_at__gte=start_dt, created_at__lte=end_dt,
    ).select_related('patient', 'centre', 'referral_attribution__doctor')
    outstanding = Invoice.objects.filter(status__in=['UNPAID', 'PART_PAID']).select_related(
        'visit__patient', 'visit__centre',
    ).prefetch_related('payments', 'refunds')
    refunds = Refund.objects.filter(
        status='COMPLETED', created_at__gte=start_dt, created_at__lte=end_dt,
    )

    if centre_ids is not None:
        payments = payments.filter(invoice__visit__centre_id__in=centre_ids)
        invoices = invoices.filter(visit__centre_id__in=centre_ids)
        discounts = discounts.filter(invoice__visit__centre_id__in=centre_ids)
        visits = visits.filter(centre_id__in=centre_ids)
        outstanding = outstanding.filter(visit__centre_id__in=centre_ids)
        refunds = refunds.filter(invoice__visit__centre_id__in=centre_ids)

    # Mode-of-payment / bank filters apply to revenue & transaction datasets.
    if method:
        payments = payments.filter(method=method)
        refunds = refunds.filter(payment__method=method)
    selected_bank = None
    if bank_id:
        selected_bank = bank_options.filter(pk=bank_id).first()
        if selected_bank:
            payments = payments.filter(centre_bank_id=selected_bank.pk)
            refunds = refunds.filter(payment__centre_bank_id=selected_bank.pk)
            bank_name = selected_bank.bank_name
    elif bank_name:
        payments = payments.filter(centre_bank__bank_name__iexact=bank_name)
        refunds = refunds.filter(payment__centre_bank__bank_name__iexact=bank_name)

    collections = _money(payments.aggregate(total=Sum('amount'))['total'])
    refunds_total = _money(refunds.aggregate(total=Sum('amount'))['total'])
    gross_charges = _money(invoices.exclude(status='CANCELLED').aggregate(total=Sum('subtotal'))['total'])
    invoice_billed = _money(invoices.exclude(status='CANCELLED').aggregate(total=Sum('total'))['total'])
    discount_applied = _money(
        discounts.filter(status='APPROVED').aggregate(total=Sum('applied_amount'))['total']
    )
    invoice_discounts = _money(
        invoices.exclude(status='CANCELLED').aggregate(total=Sum('discount_amount'))['total']
    )
    net_receipts = _money(collections - refunds_total)
    outstanding_total = Decimal('0')
    for invoice in outstanding:
        paid = sum((p.amount for p in invoice.payments.all() if p.status == 'CONFIRMED'), Decimal('0'))
        refunded = sum((r.amount for r in invoice.refunds.all() if r.status == 'COMPLETED'), Decimal('0'))
        net_paid = max(Decimal('0'), paid - refunded)
        outstanding_total += max(Decimal('0'), (invoice.total or Decimal('0')) - net_paid)
    outstanding_total = _money(outstanding_total)

    payments_by_method = [
        {'method': row['method'], 'count': row['count'], 'total': _money(row['total'])}
        for row in payments.values('method').annotate(count=Count('id'), total=Sum('amount')).order_by('method')
    ]
    payments_by_bank = [
        {
            'bank': row['centre_bank__bank_name'] or 'Unassigned',
            'account': row['centre_bank__account_number'] or '',
            'account_name': row['centre_bank__account_name'] or '',
            'count': row['count'],
            'total': _money(row['total']),
        }
        for row in payments.values(
            'centre_bank__bank_name', 'centre_bank__account_name', 'centre_bank__account_number',
        ).annotate(count=Count('id'), total=Sum('amount')).order_by(
            'centre_bank__bank_name', 'centre_bank__account_number',
        )
    ]
    payments_by_centre = [
        {
            'centre': row['invoice__visit__centre__code'],
            'name': row['invoice__visit__centre__name'],
            'count': row['count'],
            'total': _money(row['total']),
        }
        for row in payments.values(
            'invoice__visit__centre__code', 'invoice__visit__centre__name',
        ).annotate(count=Count('id'), total=Sum('amount')).order_by('invoice__visit__centre__code')
    ]
    invoices_by_status = [
        {'status': row['status'], 'count': row['count'], 'total': _money(row['total'])}
        for row in invoices.values('status').annotate(count=Count('id'), total=Sum('total')).order_by('status')
    ]
    discounts_by_status = [
        {'status': row['status'], 'count': row['count'], 'applied': _money(row['applied'])}
        for row in discounts.values('status').annotate(count=Count('id'), applied=Sum('applied_amount')).order_by('status')
    ]
    daily_collections = [
        {'date': row['day'].date() if hasattr(row['day'], 'date') else row['day'], 'total': _money(row['total']), 'count': row['count']}
        for row in payments.annotate(day=TruncDate('created_at')).values('day').annotate(
            count=Count('id'), total=Sum('amount'),
        ).order_by('day')
    ]

    payment_rows = [{
        'receipt': p.receipt_number,
        'invoice': p.invoice.invoice_number,
        'patient': f'{p.invoice.visit.patient.first_name} {p.invoice.visit.patient.last_name}',
        'centre': p.invoice.visit.centre.code,
        'referral': referral_label(p.invoice.visit),
        'method': p.method,
        'bank': p.centre_bank.display_label() if p.centre_bank_id else '',
        'amount': _money(p.amount),
        'reference': p.reference,
        'received_by': getattr(p.received_by, 'username', '') or '',
        'created_at': timezone.localtime(p.created_at).strftime('%Y-%m-%d %H:%M'),
    } for p in payments.order_by('-created_at')[:2000]]

    invoice_rows = [{
        'invoice': inv.invoice_number,
        'visit': inv.visit.visit_id,
        'patient': f'{inv.visit.patient.first_name} {inv.visit.patient.last_name}',
        'centre': inv.visit.centre.code,
        'subtotal': _money(inv.subtotal),
        'discount': _money(inv.discount_amount),
        'total': _money(inv.total),
        'status': inv.status,
        'created_at': timezone.localtime(inv.created_at).strftime('%Y-%m-%d %H:%M'),
    } for inv in invoices.order_by('-created_at')[:2000]]

    discount_rows = [{
        'invoice': d.invoice.invoice_number,
        'patient': f'{d.invoice.visit.patient.first_name} {d.invoice.visit.patient.last_name}',
        'centre': d.invoice.visit.centre.code,
        'type': d.discount_type,
        'requested': _money(d.requested_value),
        'applied': _money(d.applied_amount),
        'status': d.status,
        'reason': d.reason,
        'requested_by': getattr(d.requested_by, 'username', '') or '',
        'reviewed_by': getattr(d.reviewed_by, 'username', '') or '',
        'created_at': timezone.localtime(d.created_at).strftime('%Y-%m-%d %H:%M'),
    } for d in discounts.order_by('-created_at')[:2000]]

    visit_rows = [{
        'visit': v.visit_id,
        'patient': f'{v.patient.first_name} {v.patient.last_name}',
        'uhid': v.patient.uhid,
        'centre': v.centre.code,
        'channel': referral_label(v),
        'status': v.status,
        'created_at': timezone.localtime(v.created_at).strftime('%Y-%m-%d %H:%M'),
    } for v in visits.order_by('-created_at')[:2000]]

    filter_bits = []
    if method:
        filter_bits.append(dict(PAYMENT_METHOD_CHOICES).get(method, method))
    if selected_bank:
        filter_bits.append(selected_bank.display_label())
    elif bank_name:
        filter_bits.append(bank_name)
    filter_label = ' · '.join(filter_bits) if filter_bits else 'All payment modes / banks'

    return {
        'period': period,
        'period_label': label,
        'start': start_dt,
        'end': end_dt,
        'start_date': start_dt.date().isoformat(),
        'end_date': end_dt.date().isoformat(),
        'centres': centres,
        'selected_centre': selected_centre,
        'centre_id': str(selected_centre.pk) if selected_centre else '',
        'method': method,
        'bank_name': bank_name if not selected_bank else selected_bank.bank_name,
        'bank_id': str(selected_bank.pk) if selected_bank else '',
        'bank_options': list(bank_options),
        'bank_name_choices': bank_name_choices,
        'payment_method_choices': PAYMENT_METHOD_CHOICES,
        'filter_label': filter_label,
        'kpis': {
            'gross_charges': gross_charges,
            'collections': collections,
            'refunds': refunds_total,
            'net_receipts': net_receipts,
            'invoice_billed': invoice_billed,
            'discount_applied': discount_applied,
            'invoice_discounts': invoice_discounts,
            'outstanding': outstanding_total,
            'payment_count': payments.count(),
            'invoice_count': invoices.count(),
            'visit_count': visits.count(),
            'pending_discounts': discounts.filter(status='PENDING').count(),
            'approved_discounts': discounts.filter(status='APPROVED').count(),
            'rejected_discounts': discounts.filter(status='REJECTED').count(),
        },
        'payments_by_method': payments_by_method,
        'payments_by_bank': payments_by_bank,
        'payments_by_centre': payments_by_centre,
        'invoices_by_status': invoices_by_status,
        'discounts_by_status': discounts_by_status,
        'daily_collections': daily_collections,
        'payment_rows': payment_rows,
        'invoice_rows': invoice_rows,
        'discount_rows': discount_rows,
        'visit_rows': visit_rows,
        'period_choices': PERIOD_CHOICES,
        'datasets': DATASETS,
    }


def _dataset_table(report, dataset):
    if dataset == 'invoices':
        headers = ['Invoice', 'Visit', 'Patient', 'Centre', 'Subtotal', 'Discount', 'Total', 'Status', 'Created']
        rows = [[
            r['invoice'], r['visit'], r['patient'], r['centre'], r['subtotal'], r['discount'],
            r['total'], r['status'], r['created_at'],
        ] for r in report['invoice_rows']]
        title = 'Invoices'
    elif dataset == 'discounts':
        headers = ['Invoice', 'Patient', 'Centre', 'Type', 'Requested', 'Applied', 'Status', 'Reason', 'Requested by', 'Reviewed by', 'Created']
        rows = [[
            r['invoice'], r['patient'], r['centre'], r['type'], r['requested'], r['applied'],
            r['status'], r['reason'], r['requested_by'], r['reviewed_by'], r['created_at'],
        ] for r in report['discount_rows']]
        title = 'Discounts'
    elif dataset == 'visits':
        headers = ['Visit', 'Patient', 'UHID', 'Centre', 'Referral', 'Status', 'Created']
        rows = [[
            r['visit'], r['patient'], r['uhid'], r['centre'], r['channel'], r['status'], r['created_at'],
        ] for r in report['visit_rows']]
        title = 'Visits'
    elif dataset == 'summary':
        headers = ['Metric', 'Value']
        kpis = report['kpis']
        rows = [
            ['Period', report['period_label']],
            ['Payment filter', report.get('filter_label') or 'All payment modes / banks'],
            ['Gross charges (₦)', kpis.get('gross_charges', 0)],
            ['Invoice discounts (₦)', kpis.get('invoice_discounts', 0)],
            ['Invoice value / billed (₦)', kpis['invoice_billed']],
            ['Collections (₦)', kpis['collections']],
            ['Refunds (₦)', kpis.get('refunds', 0)],
            ['Net receipts (₦)', kpis.get('net_receipts', 0)],
            ['Approved discount requests (₦)', kpis['discount_applied']],
            ['Outstanding receivables (₦)', kpis['outstanding']],
            ['Payments', kpis['payment_count']],
            ['Invoices', kpis['invoice_count']],
            ['Visits', kpis['visit_count']],
            ['Pending discounts', kpis['pending_discounts']],
            ['Approved discounts', kpis['approved_discounts']],
            ['Rejected discounts', kpis['rejected_discounts']],
        ]
        for row in report['payments_by_method']:
            rows.append([f"Collections via {row['method']}", row['total']])
        for row in report.get('payments_by_bank') or []:
            label = row['bank'] if not row.get('account') else f"{row['bank']} ({row['account']})"
            rows.append([f'Collections via bank {label}', row['total']])
        for row in report['payments_by_centre']:
            rows.append([f"Collections at {row['centre']}", row['total']])
        title = 'Executive summary'
    else:
        headers = ['Receipt', 'Invoice', 'Patient', 'Centre', 'Referral', 'Method', 'Bank', 'Amount', 'Reference', 'Received by', 'Created']
        rows = [[
            r['receipt'], r['invoice'], r['patient'], r['centre'], r.get('referral', ''), r['method'], r.get('bank', ''),
            r['amount'], r['reference'], r['received_by'], r['created_at'],
        ] for r in report['payment_rows']]
        title = 'Payments'
        dataset = 'payments'
    return dataset, title, headers, rows


def export_report(report, fmt='csv', dataset='payments'):
    dataset, title, headers, rows = _dataset_table(report, dataset)
    fmt = (fmt or 'csv').lower()
    stamp = report['start_date'].replace('-', '')
    basename = f'hfdn-{dataset}-{report["period"]}-{stamp}'
    if fmt == 'pdf':
        return _pdf_response(report, title, headers, rows, basename)
    if fmt in ('xlsx', 'excel'):
        return _xlsx_response(title, headers, rows, basename)
    return _csv_response(headers, rows, basename)


def _csv_response(headers, rows, basename):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    response = HttpResponse(buffer.getvalue(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{basename}.csv"'
    return response


def _xlsx_response(title, headers, rows, basename):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = title[:31] or 'Report'
    sheet.append(headers)
    for row in rows:
        sheet.append([float(cell) if isinstance(cell, Decimal) else cell for cell in row])
    buffer = io.BytesIO()
    book.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{basename}.xlsx"'
    return response


_PDF_COLUMN_WEIGHTS = {
    'Receipt': 108, 'Invoice': 108, 'Visit': 72, 'Patient': 88, 'UHID': 88,
    'Centre': 40, 'Referral': 96, 'Method': 48, 'Bank': 78, 'Amount': 58,
    'Reference': 58, 'Received by': 68, 'Created': 64, 'Subtotal': 58,
    'Discount': 58, 'Total': 58, 'Status': 56, 'Type': 52, 'Requested': 58,
    'Applied': 58, 'Reason': 100, 'Requested by': 68, 'Reviewed by': 68,
    'Metric': 320, 'Value': 140,
}
_PDF_MONEY_HEADERS = {'Amount', 'Subtotal', 'Discount', 'Total', 'Requested', 'Applied'}
_PDF_CODE_HEADERS = {'Receipt', 'Invoice', 'Visit', 'UHID'}


def _pdf_column_widths(headers, usable):
    weights = [_PDF_COLUMN_WEIGHTS.get(header, 70) for header in headers]
    scale = usable / sum(weights)
    return [weight * scale for weight in weights]


def _pdf_cell(value, header, style, money_style):
    from reportlab.platypus import Paragraph

    if isinstance(value, Decimal):
        from core.money import format_naira
        text = format_naira(value).replace('₦', '', 1)
        return Paragraph(text, money_style if header in _PDF_MONEY_HEADERS else style)
    raw = '' if value is None else str(value)
    if header in _PDF_CODE_HEADERS and '-' in raw:
        head, tail = raw.split('-', 1)
        text = f'{escape(head)}-<br/>{escape(tail)}'
    else:
        text = escape(raw).replace('\n', '<br/>') or '—'
    return Paragraph(text, money_style if header in _PDF_MONEY_HEADERS else style)


def _pdf_response(report, title, headers, rows, basename):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from core.organization import organization_legal_name, organization_short_name

    buffer = io.BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(
        buffer, pagesize=page, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=32,
        title=f'{organization_short_name()} {title}',
    )
    usable = page[0] - doc.leftMargin - doc.rightMargin
    header_style = ParagraphStyle(
        'acct-head', fontName='Helvetica-Bold', fontSize=7.5, leading=9, textColor=colors.white,
    )
    cell_style = ParagraphStyle(
        'acct-cell', fontName='Helvetica', fontSize=7.5, leading=9.5, textColor=colors.HexColor('#1f2937'),
    )
    money_style = ParagraphStyle(
        'acct-money', parent=cell_style, alignment=TA_RIGHT, fontName='Helvetica',
    )
    title_style = ParagraphStyle(
        'acct-title', fontName='Helvetica-Bold', fontSize=13, leading=16, textColor=colors.HexColor('#102033'),
    )
    sub_style = ParagraphStyle(
        'acct-sub', fontName='Helvetica', fontSize=9, leading=12, textColor=colors.HexColor('#334155'),
    )
    period = report.get('period_label') or f'{report["start_date"]} to {report["end_date"]}'
    extra = report.get('filter_label') or ''
    subtitle = f'{title} · {period}'
    if extra and extra not in subtitle:
        subtitle = f'{subtitle} · {extra}'
    subtitle = f'{subtitle} · {len(rows)} row{"s" if len(rows) != 1 else ""}'
    story = [
        Paragraph(escape(f'{organization_legal_name()} — Accountant report'), title_style),
        Spacer(1, 4),
        Paragraph(escape(subtitle), sub_style),
        Spacer(1, 10),
    ]
    data = [[Paragraph(escape(header), header_style) for header in headers]]
    for row in rows:
        data.append([
            _pdf_cell(cell, header, cell_style, money_style)
            for header, cell in zip(headers, row)
        ])
    if len(data) == 1:
        data.append([Paragraph('No rows in this period.', cell_style)] + [Paragraph('', cell_style) for _ in headers[1:]])
    table = Table(data, repeatRows=1, colWidths=_pdf_column_widths(headers, usable))
    style_commands = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#102033')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 7.5),
        ('BACKGROUND', (0, 1), (-1, -1), colors.white),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f4f7fb')]),
        ('LINEBELOW', (0, 0), (-1, 0), 0, colors.HexColor('#102033')),
        ('LINEBELOW', (0, 1), (-1, -2), 0.2, colors.HexColor('#e2e8f0')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]
    for index, header in enumerate(headers):
        if header in _PDF_MONEY_HEADERS:
            style_commands.append(('ALIGN', (index, 0), (index, -1), 'RIGHT'))
    table.setStyle(TableStyle(style_commands))
    story.append(table)

    def _paint_page(canvas, document):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor('#e2e8f0'))
        canvas.line(document.leftMargin, 22, page[0] - document.rightMargin, 22)
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#64748b'))
        canvas.drawString(document.leftMargin, 12, organization_short_name())
        canvas.drawRightString(page[0] - document.rightMargin, 12, f'Page {document.page}')
        canvas.restoreState()

    doc.build(story, onFirstPage=_paint_page, onLaterPages=_paint_page)
    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{basename}.pdf"'
    return response
