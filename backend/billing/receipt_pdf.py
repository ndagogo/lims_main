"""Patient-facing payment receipt PDF (thermal or A4 per centre layout)."""
import io
import os
from decimal import Decimal

from django.conf import settings
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def _money(value):
    amount = value if isinstance(value, Decimal) else Decimal(value or 0)
    return f'NGN {amount:,.2f}'


def _draw_aligned(pdf, text, y, *, align, left, right, font, size):
    pdf.setFont(font, size)
    if align == 'RIGHT':
        pdf.drawRightString(right, y, text)
    elif align == 'CENTER':
        pdf.drawCentredString((left + right) / 2, y, text)
    else:
        pdf.drawString(left, y, text)


def _wrap(text, max_chars):
    text = (text or '').replace('\n', ' ').strip()
    if not text:
        return []
    words = text.split()
    lines, current = [], ''
    for word in words:
        trial = f'{current} {word}'.strip()
        if len(trial) <= max_chars:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def build_receipt_pdf(payment):
    from billing.pricing import receipt_shows_line_prices
    from billing.receipt_layout import (
        get_receipt_format, paper_page_size_points, receipt_branding_context, receipt_referring_doctor_name,
    )
    from core.organization import organization_legal_name

    invoice = payment.invoice
    visit = invoice.visit
    patient = visit.patient
    centre = visit.centre
    fmt = get_receipt_format(centre)
    org_name = organization_legal_name() or ''
    branding = receipt_branding_context(centre, fmt=fmt, org_legal_name=org_name)
    pagesize = paper_page_size_points(fmt)
    width, height = pagesize
    margin = max(2, int(fmt.margin_mm or 4)) * mm
    left = margin
    right = width - margin
    content_w = max(40, right - left)
    chars = max(18, int(content_w / (2.2 if fmt.is_thermal() else 4.5)))
    font_size = int(fmt.body_font_size or 11)
    if fmt.is_thermal():
        font_size = min(font_size, 11)
    line_gap = font_size + (2 if fmt.compact_mode else 4)

    confirmed = invoice.payments.filter(status='CONFIRMED')
    paid = sum((row.amount for row in confirmed), Decimal('0'))
    balance = max(Decimal('0'), (invoice.total or Decimal('0')) - paid)
    show_prices = receipt_shows_line_prices(visit)

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=pagesize)
    pdf.setTitle(payment.receipt_number or 'Receipt')
    y = height - margin

    def ensure_space(needed=40):
        nonlocal y
        if y < margin + needed:
            pdf.showPage()
            y = height - margin

    for block in branding['blocks']:
        ensure_space(36)
        align = block.get('align') or 'CENTER'
        if block['key'] == 'logo':
            path = getattr(centre.logo, 'path', '') if centre.logo else ''
            if not path:
                abs_path = os.path.join(settings.MEDIA_ROOT, centre.logo.name) if centre.logo else ''
                path = abs_path if abs_path and os.path.isfile(abs_path) else ''
            if path and os.path.isfile(path):
                try:
                    img_h = 16 * mm if fmt.is_thermal() else 22 * mm
                    img_w = min(content_w * 0.7, 40 * mm)
                    x = left
                    if align == 'CENTER':
                        x = left + (content_w - img_w) / 2
                    elif align == 'RIGHT':
                        x = right - img_w
                    pdf.drawImage(
                        ImageReader(path), x, y - img_h,
                        width=img_w, height=img_h, preserveAspectRatio=True, mask='auto',
                    )
                    y -= img_h + 4
                except Exception:
                    pass
            continue
        text = block.get('text') or ''
        size = font_size + (2 if block['key'] == 'centre_name' else 0)
        bold = 'Helvetica-Bold' if block['key'] in ('centre_name', 'org_name') else 'Helvetica'
        for line in _wrap(text, chars) or [text]:
            ensure_space()
            _draw_aligned(pdf, line[:chars], y, align=align, left=left, right=right, font=bold, size=size)
            y -= line_gap
        y -= 1

    y -= 4
    pdf.setStrokeColorRGB(0.09, 0.09, 0.09)
    pdf.setLineWidth(0.8)
    pdf.line(left, y, right, y)
    y -= line_gap + 2

    ensure_space()
    pdf.setFont('Helvetica-Bold', font_size + 1)
    pdf.drawString(left, y, 'Payment receipt')
    if not fmt.is_thermal():
        pdf.drawRightString(right, y, payment.receipt_number or '')
        y -= line_gap
        pdf.setFont('Helvetica', font_size - 1)
        pdf.drawRightString(right, y, payment.created_at.strftime('%d %b %Y, %H:%M'))
    else:
        y -= line_gap
        pdf.setFont('Helvetica', font_size)
        pdf.drawString(left, y, payment.receipt_number or '')
        y -= line_gap
        pdf.setFont('Helvetica', font_size - 1)
        pdf.drawString(left, y, payment.created_at.strftime('%d %b %Y, %H:%M'))
    y -= line_gap + 2

    if payment.status == 'REVERSED':
        ensure_space()
        pdf.setFillColorRGB(0.6, 0.15, 0.15)
        pdf.setFont('Helvetica-Bold', font_size)
        pdf.drawString(left, y, 'VOID — PAYMENT REVERSED')
        pdf.setFillColorRGB(0, 0, 0)
        y -= line_gap + 2

    ensure_space(50)
    pdf.setFont('Helvetica-Bold', font_size)
    pdf.drawString(left, y, 'Received from')
    y -= line_gap
    pdf.setFont('Helvetica', font_size)
    pdf.drawString(left, y, f'{patient.first_name} {patient.last_name}'.strip()[:chars])
    y -= line_gap
    if patient.uhid:
        pdf.drawString(left, y, (patient.uhid or '')[:chars])
        y -= line_gap
    phone = ' '.join(
        part for part in (patient.phone_country_code, patient.phone_number) if (part or '').strip()
    )
    if phone:
        pdf.setFont('Helvetica', font_size)
        pdf.drawString(left, y, phone[:chars])
        y -= line_gap
    doctor_name = receipt_referring_doctor_name(visit, fmt=fmt)
    if doctor_name:
        label = 'Referred by'
        ensure_space()
        pdf.setFont('Helvetica-Bold', font_size)
        pdf.drawString(left, y, label)
        gap = pdf.stringWidth(label + ' ', 'Helvetica-Bold', font_size)
        pdf.setFont('Helvetica', font_size)
        name_width = max(12, content_w - gap)
        name_chars = max(6, int(chars * name_width / max(content_w, 1)))
        lines = _wrap(doctor_name, name_chars) or [doctor_name[:chars]]
        first = lines[0]
        if gap + pdf.stringWidth(first, 'Helvetica', font_size) <= content_w:
            pdf.drawString(left + gap, y, first)
            y -= line_gap
            rest = lines[1:]
        else:
            y -= line_gap
            rest = lines
        for line in rest:
            ensure_space()
            pdf.setFont('Helvetica', font_size)
            pdf.drawString(left, y, line[:chars])
            y -= line_gap
    pdf.setFont('Helvetica', font_size)
    pdf.drawString(left, y, f'{visit.visit_id} · {centre.code}'[:chars])
    y -= line_gap
    pdf.drawString(left, y, f'Invoice {invoice.invoice_number}'[:chars])
    y -= line_gap + 2

    pdf.setFont('Helvetica-Bold', font_size)
    pdf.drawString(left, y, 'Description')
    if show_prices:
        pdf.drawRightString(right, y, 'Amount')
    y -= 4
    pdf.line(left, y, right, y)
    y -= line_gap
    pdf.setFont('Helvetica', font_size)
    items = list(invoice.items.all())
    if not items:
        pdf.drawString(left, y, 'Payment received')
        y -= line_gap
    for item in items:
        ensure_space()
        label = (item.description or 'Item')[: max(12, chars - 10)]
        pdf.drawString(left, y, label)
        if show_prices:
            pdf.drawRightString(right, y, _money(item.line_total))
        y -= line_gap

    y -= 2
    pdf.line(left, y, right, y)
    y -= line_gap
    lines = [
        ('Subtotal', _money(invoice.subtotal)),
    ]
    if invoice.discount_amount:
        lines.append(('Discount', _money(invoice.discount_amount)))
    lines.extend([
        ('Invoice total', _money(invoice.total)),
        ('Amount paid', _money(payment.amount)),
        ('Method', payment.get_method_display()),
        ('Confirmed', _money(paid)),
        ('Balance', _money(balance)),
    ])
    for label, value in lines:
        ensure_space()
        bold = label in ('Amount paid', 'Invoice total', 'Balance')
        pdf.setFont('Helvetica-Bold' if bold else 'Helvetica', font_size)
        pdf.drawString(left, y, label)
        pdf.drawRightString(right, y, value)
        y -= line_gap

    footer = branding.get('footer_text') or ''
    if branding.get('show_footer') and footer:
        y -= 4
        align = branding.get('footer_align') or 'CENTER'
        pdf.setFont('Helvetica', max(8, font_size - 1))
        for line in footer.splitlines() or [footer]:
            for chunk in _wrap(line, chars) or [line]:
                ensure_space()
                _draw_aligned(
                    pdf, chunk[:chars], y, align=align, left=left, right=right,
                    font='Helvetica', size=max(8, font_size - 1),
                )
                y -= line_gap

    ensure_space()
    pdf.setFont('Helvetica-Oblique', max(7, font_size - 2))
    pdf.drawString(left, max(y, margin), 'Keep this receipt with your records.'[:chars])
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
