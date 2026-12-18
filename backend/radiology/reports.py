"""Printable radiology report using frozen centre format + radiologist signature."""
from __future__ import annotations

import os
import re
from html import escape, unescape

from django.conf import settings
from django.utils import timezone
from reportlab.platypus.flowables import Flowable


def build_radiology_report_pdf(report, *, watermark_text=None, letterhead=True):
    """Finished radiology result PDF (centre letterhead + frozen body + signature).

    watermark_text:
      - explicit string: use as-is (including '' to clear)
      - None: FINAL → UNVERIFIED, APPROVED → APPROVED, RELEASED/AMENDED → clean
    """
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        BaseDocTemplate, Frame, HRFlowable, KeepTogether, NextPageTemplate,
        PageTemplate, Paragraph, Spacer, Table, TableStyle,
    )
    import io

    from core.report_format import (
        format_snapshot, resolve_authenticator_for_report, signature_media_path, status_watermark_text,
    )

    snap = dict(report.configuration_snapshot or {})
    if not snap.get('format'):
        snap['format'] = format_snapshot(report.centre)
    fmt = dict(snap.get('format') or {})
    if watermark_text is not None:
        fmt['watermark_text'] = watermark_text
    else:
        fmt['watermark_text'] = status_watermark_text(report.status, report.centre)
    auth = resolve_authenticator_for_report(
        snap.get('authenticator') or {},
        getattr(report, 'finalized_by', None),
    )
    patient = report.exam.order.visit.patient
    visit = report.exam.order.visit
    centre = report.centre
    margin = max(12, int(fmt.get('margin_mm') or 16)) * mm
    font = fmt.get('font_family') or 'Helvetica'
    bold = _bold_font(font)
    size = int(fmt.get('body_font_size') or 10)
    accent = HexColor(fmt.get('accent_color') or '#0f766e')
    ink = HexColor(fmt.get('primary_color') or '#102033')
    mute = HexColor('#5c6570')
    rule = HexColor('#d9d3c7')
    paper = HexColor('#f6f4ef')

    from core.report_stationery import image_file

    identity = _identity_rows(report, snap)
    header_lines = _letterhead_lines(fmt, centre) if letterhead else []
    header_image = image_file(fmt, 'header_file') if letterhead else ''
    footer_image = image_file(fmt, 'footer_file') if letterhead else ''
    logo_extra = 6 * mm if (letterhead and fmt.get('show_logo') and fmt.get('logo_path') and not header_image) else 0
    page_width, page_height = A4
    top_reserve, bottom_reserve = _page_reserves(
        fmt, letterhead=letterhead, header_image=bool(header_image), footer_image=bool(footer_image),
        header_lines=header_lines, logo_extra=logo_extra,
    )
    plain_bottom = margin + 8 * mm
    first_top = margin + top_reserve
    first_bottom = margin + bottom_reserve
    # A clearance the centre types in must still leave a usable body on A4.
    if first_top + first_bottom > page_height - 40 * mm:
        first_top = max(margin, page_height - 40 * mm - first_bottom)

    buffer = io.BytesIO()
    frame_width = page_width - (2 * margin)

    def _frame(top, bottom):
        return Frame(
            margin, bottom, frame_width, page_height - top - bottom,
            leftPadding=6, rightPadding=6, topPadding=6, bottomPadding=6,
            showBoundary=0,
        )

    label_style = ParagraphStyle(
        'id-label', fontName=bold, fontSize=7.5, leading=9, textColor=ink,
    )
    value_style = ParagraphStyle(
        'id-value', fontName=font, fontSize=size, leading=size + 3, textColor=ink,
    )
    heading_style = ParagraphStyle(
        'sec-head', fontName=bold, fontSize=size + 0.5, leading=size + 3, textColor=accent,
        spaceBefore=2, spaceAfter=1,
    )
    body_style = ParagraphStyle(
        'sec-body', fontName=font, fontSize=size, leading=size + 5, textColor=ink,
        spaceBefore=2, spaceAfter=4,
    )
    banner_style = ParagraphStyle(
        'banner', fontName=bold, fontSize=size, leading=size + 3, textColor=HexColor('#9a3412'), alignment=TA_CENTER,
    )
    sign_label = ParagraphStyle(
        'sign-label', fontName=font, fontSize=8, leading=10, textColor=mute,
    )
    sign_name = ParagraphStyle(
        'sign-name', fontName=bold, fontSize=size + 1, leading=size + 3, textColor=ink,
    )
    sign_meta = ParagraphStyle(
        'sign-meta', fontName=font, fontSize=8, leading=10, textColor=ink,
    )

    story = []
    if report.status == 'AMENDED':
        story.append(Paragraph('AMENDED — this copy replaces the previously released report.', banner_style))
        story.append(Spacer(1, 6))

    # The frame pads 6pt each side. Patient name and UHID take the wider left
    # value column so a full name and a 20-character lab number stay on one line.
    inner = frame_width - 12
    left_label, left_value, right_label, right_value, id_size = _identity_columns(inner, font, bold, size)
    if id_size != size:
        value_style = ParagraphStyle(
            'id-value', fontName=font, fontSize=id_size, leading=id_size + 2, textColor=ink,
        )
    table_rows = []
    for left, right in identity:
        table_rows.append([
            Paragraph(escape(left[0]).upper(), label_style),
            Paragraph(_markup(left[1]) or '—', value_style),
            Paragraph(escape(right[0]).upper(), label_style),
            Paragraph(_markup(right[1]) or '—', value_style),
        ])
    identity_table = Table(table_rows, colWidths=[left_label, left_value, right_label, right_value])
    identity_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), paper),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ('BOX', (0, 0), (-1, -1), 0.6, accent),
        ('LINEBELOW', (0, 0), (-1, -2), 0.25, rule),
        ('LINEAFTER', (1, 0), (1, -1), 0.25, rule),
        ('BACKGROUND', (0, 0), (0, -1), white),
        ('BACKGROUND', (2, 0), (2, -1), white),
    ]))
    story.append(identity_table)
    story.append(Spacer(1, 14))

    header_note = (snap.get('template') or {}).get('report_header') or ''
    if letterhead and header_note.strip() and header_note.strip() not in (snap.get('findings') or report.findings or ''):
        story.append(Paragraph(_markup(header_note), body_style))
        story.append(Spacer(1, 8))

    section_rows = list(_report_sections(report, snap))
    for index, (heading, body) in enumerate(section_rows):
        # Paragraphs flow from the space under the patient details. Keeping a
        # whole free-text report together pushed it onto the next page and left
        # the signature on a page of its own.
        if heading:
            story.append(Paragraph(escape(heading).upper(), heading_style))
            story.append(HRFlowable(width='100%', thickness=0.7, color=accent, spaceBefore=2, spaceAfter=6))
        for chunk in _body_paragraphs(body):
            story.append(Paragraph(chunk, body_style))
        if index < len(section_rows) - 1:
            story.append(Spacer(1, 14))

    extras = _extra_rows(snap, report)
    if extras:
        extra_data = []
        for label, value in extras:
            extra_data.append([
                Paragraph(escape(label), label_style),
                Paragraph(_markup(value), value_style),
            ])
        extra_table = Table(extra_data, colWidths=[42 * mm, frame_width - 42 * mm])
        extra_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))
        story.append(Spacer(1, 6))
        story.append(extra_table)

    if auth:
        # The mark sits in its own row above the printed name. A flowing image
        # was landing under the name (and, with centred alignment, beside it).
        sign_rows = [[Paragraph(escape(fmt.get('signature_label') or 'Reported by'), sign_label)]]
        abs_sig = signature_media_path(auth.get('signature_path') or '')
        if abs_sig and _image_readable(abs_sig):
            sign_rows.append([_SignatureMark(_trimmed_signature(abs_sig), 48 * mm, 16 * mm)])
        if auth.get('name'):
            sign_rows.append([Paragraph(escape(auth['name']), sign_name)])
        for line in (auth.get('title'), auth.get('qualifications'), auth.get('specialty')):
            if line:
                sign_rows.append([Paragraph(escape(str(line)), sign_meta)])
        if auth.get('license_number'):
            sign_rows.append([Paragraph(escape(f"Reg. No: {auth['license_number']}"), sign_meta)])
        signed = _when(report.finalized_at)
        if signed:
            sign_rows.append([Paragraph(escape(f'Signed {signed}'), sign_meta)])
        released = _when(report.released_at)
        if released:
            sign_rows.append([Paragraph(escape(f'Dispatched {released}'), sign_meta)])
        sign_table = Table(sign_rows, colWidths=[70 * mm])
        sign_table.hAlign = 'LEFT'
        sign_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
        ]))
        sign_block = [
            Spacer(1, 8),
            HRFlowable(width='100%', thickness=0.4, color=rule, spaceBefore=2, spaceAfter=6),
            sign_table,
        ]
        # Keep a short closing paragraph with the signature so the mark is not
        # left alone on the next page. A long paragraph still flows and splits.
        tail = []
        while story and not isinstance(story[-1], Paragraph):
            tail.append(story.pop())
        if story and isinstance(story[-1], Paragraph):
            closing = story[-1]
            _width, closing_height = closing.wrap(frame_width - 12, 800)
            # A normal findings block is taller than a few lines. Leaving it
            # behind puts the signature alone on the next page.
            if closing_height <= 80 * mm:
                story.pop()
                prefix = []
                if story and isinstance(story[-1], HRFlowable):
                    prefix.append(story.pop())
                if story and isinstance(story[-1], Paragraph):
                    _hw, head_height = story[-1].wrap(frame_width - 12, 800)
                    if head_height <= 14 * mm:
                        prefix.append(story.pop())
                story.append(KeepTogether([*reversed(prefix), closing, *reversed(tail), *sign_block]))
            else:
                story.extend(reversed(tail))
                story.append(KeepTogether(sign_block))
        else:
            story.extend(reversed(tail))
            story.append(KeepTogether(sign_block))

    ctx = {
        'fmt': fmt, 'centre': centre, 'font': font, 'bold': bold, 'size': size,
        'accent': accent, 'ink': ink, 'mute': mute, 'header_lines': header_lines,
        'title': _study_title(report, fmt), 'margin': margin, 'visit_id': visit.visit_id,
        'header_image': header_image, 'footer_image': footer_image,
        'letterhead': letterhead,
        'content_top': first_top, 'content_bottom': first_bottom,
    }

    def _paint_first(pdf, document):
        _paint_page(pdf, document, ctx, headed=letterhead)

    def _paint_later(pdf, document):
        _paint_page(pdf, document, ctx, headed=False)

    doc = BaseDocTemplate(
        buffer, pagesize=A4,
        title=f'{centre.code} {visit.visit_id}',
        pageCompression=0,
        leftMargin=margin, rightMargin=margin,
        topMargin=first_top, bottomMargin=first_bottom,
    )
    doc.addPageTemplates([
        PageTemplate(id='letterhead', frames=[_frame(first_top, first_bottom)], onPage=_paint_first),
        PageTemplate(id='plain', frames=[_frame(margin, plain_bottom)], onPage=_paint_later),
    ])
    story.insert(0, NextPageTemplate('plain'))
    doc.build(story)
    raw = buffer.getvalue()
    if not letterhead:
        return raw
    from core.report_stationery import apply_pdf_stationery
    return apply_pdf_stationery(raw, fmt)


def _identity_columns(inner, font, bold, size):
    """Patient name and UHID take the spare width. Dates keep a fixed column."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    pad = 12
    id_size = float(size)
    while id_size >= 8:
        left_label = stringWidth('DATE OF BIRTH', bold, 7.5) + pad
        right_label = stringWidth('PRINTED / DISPATCHED', bold, 7.5) + pad
        right_value = stringWidth('17 Dec 2026, 13:56', font, id_size) + pad
        uhid_w = stringWidth('0' * 22, font, id_size) + pad
        left_value = inner - left_label - right_label - right_value
        if left_value >= uhid_w and right_value > pad:
            return left_label, left_value, right_label, right_value, id_size
        id_size -= 0.5
    left_label = min(stringWidth('DATE OF BIRTH', bold, 7.5) + pad, inner * 0.18)
    right_label = min(stringWidth('PRINTED / DISPATCHED', bold, 7.5) + pad, inner * 0.24)
    right_value = max(pad, inner * 0.22)
    left_value = max(pad, inner - left_label - right_label - right_value)
    return left_label, left_value, right_label, right_value, 8


def _identity_rows(report, snap):
    patient = report.exam.order.visit.patient
    visit = report.exam.order.visit
    order = report.exam.order
    exam = report.exam
    procedure = ''
    if order.procedure_id:
        procedure = order.procedure.name
    modality = order.modality.get_modality_type_display()
    room = order.modality.name
    study = procedure or room
    on_date = exam.ended_at or exam.started_at or report.finalized_at or report.created_at
    age = _age_label(patient.date_of_birth, on_date)
    sex = patient.get_sex_display() if patient.sex else ''
    age_sex = ' / '.join(part for part in (age, sex) if part)
    registered_at = getattr(visit, 'created_at', None)
    collected_at = getattr(exam, 'started_at', None) or on_date
    reported_at = getattr(report, 'finalized_at', None) or getattr(report, 'created_at', None)
    printed_at = getattr(report, 'released_at', None) or timezone.now()
    return [
        (('Patient', _patient_name(patient)), ('Age / Sex', age_sex)),
        (('UHID', patient.uhid), ('Visit', visit.visit_id)),
        (('Date of birth', _date(patient.date_of_birth)), ('Exam date', _when(on_date))),
        (('Referred by', _referring_doctor(visit)), ('Procedure', study)),
        (('Modality', modality), ('Status', report.get_status_display())),
        (('Registered', _when(registered_at)), ('Collected', _when(collected_at))),
        (('Reported', _when(reported_at)), ('Printed / Dispatched', _when(printed_at))),
    ]


def _report_sections(report, snap):
    """Ordered report body blocks for the PDF."""
    from radiology.report_sections import normalize_sections

    extras = snap.get('extra_values') if snap.get('extra_values') is not None else report.extra_values
    extras = extras or {}
    sequenced = normalize_sections(extras.get('report_sections'))
    if len(sequenced) == 1 and sequenced[0].get('key') == 'findings':
        from radiology.report_sections import _split_legacy_html
        split = normalize_sections(_split_legacy_html(sequenced[0].get('html') or ''))
        if len(split) >= 2:
            sequenced = split
    if sequenced:
        sections = []
        for row in sequenced:
            body = _strip_leading_section_label(row.get('html') or '', row.get('label') or '')
            if not (body or '').strip():
                continue
            if not _substantive(body):
                continue
            sections.append((row.get('label') or '', body))
        if sections:
            addendum = snap.get('addendum') or report.addendum or ''
            if _substantive(addendum):
                sections.append(('Addendum', addendum))
            return sections

    findings_raw = snap.get('findings') or report.findings or ''
    impression = snap.get('impression') or report.impression or ''
    recommendations = snap.get('recommendations') or report.recommendations or ''
    addendum = snap.get('addendum') or report.addendum or ''

    # Prefer splitting a composed rich document into labelled sections.
    split = _split_composed_sections(findings_raw)
    if split:
        sections = [(heading, body) for heading, body in split if _substantive(body)]
    elif _html_is_full_report(findings_raw):
        sections = [('', findings_raw)]
    else:
        sections = [
            ('Clinical Information', snap.get('indication') or report.indication),
            ('Technique', snap.get('technique') or report.technique),
            ('Findings', findings_raw),
        ]
        if _substantive(impression) and impression.strip() not in findings_raw:
            sections.append(('Impression', impression))
        if _substantive(recommendations) and recommendations.strip() not in findings_raw:
            sections.append(('Recommendations', recommendations))
    if _substantive(addendum):
        sections.append(('Addendum', addendum))
    return [
        (heading, body) for heading, body in sections
        if (body or '').strip() and (not heading or _substantive(body))
    ]


def report_can_be_signed(report):
    """A rich template stores the impression inside the report body, not a separate field."""
    findings = (report.findings or '').strip()
    impression = (report.impression or '').strip()
    if findings and impression:
        return True
    extras = report.extra_values or {}
    from radiology.report_sections import normalize_sections
    if any(_substantive(row.get('html')) for row in normalize_sections(extras.get('report_sections'))):
        return True
    return bool(findings) and _html_is_full_report(findings)


def _html_is_full_report(findings):
    if not _looks_like_html(findings):
        return False
    plain = re.sub(r'<[^>]+>', ' ', findings or '').upper()
    return 'FINDINGS' in plain and (
        'IMPRESSION' in plain or 'EXAM' in plain or 'CLINICAL INFORMATION' in plain
        or 'TECHNIQUE' in plain
    )


def _substantive(text):
    plain = re.sub(r'<[^>]+>', ' ', text or '')
    plain = unescape(re.sub(r'\s+', ' ', plain)).strip().rstrip(':').strip()
    if not plain:
        return False
    labels = {
        'clinical indication', 'clinical information', 'technique', 'findings',
        'impression', 'recommendations', 'exam', 'comparison', 'report',
        'conclusion', 'follow-up', 'follow up',
    }
    return plain.lower() not in labels


_INTERNAL_EXTRA_KEYS = frozenset({
    'report_sections', 'sections', 'template_sections', 'body_html',
})


def _extra_rows(snap, report):
    values = snap.get('extra_values') if snap.get('extra_values') is not None else report.extra_values
    values = values or {}
    fields = ((snap.get('template') or {}).get('extra_fields') or [])
    labels = {}
    for field in fields:
        if isinstance(field, dict) and field.get('code'):
            labels[field['code']] = field.get('label') or field['code']
    rows = []
    seen = set()
    for field in fields:
        if not isinstance(field, dict):
            continue
        code = field.get('code')
        if not code or code in seen or code in _INTERNAL_EXTRA_KEYS:
            continue
        seen.add(code)
        raw = values.get(code)
        if raw in (None, '', [], {}) or isinstance(raw, (list, dict)):
            continue
        rows.append((labels.get(code, code), _plain(raw)))
    for code, raw in values.items():
        if code in seen or code in _INTERNAL_EXTRA_KEYS or raw in (None, '', [], {}):
            continue
        # Structured editor payloads must never dump into the printable extras table.
        if isinstance(raw, (list, dict)):
            continue
        rows.append((labels.get(code, str(code).replace('_', ' ')), _plain(raw)))
    return rows


def _split_composed_sections(html):
    """Split heading-labelled rich HTML into (label, body) pairs for nicer PDF spacing."""
    from radiology.report_sections import normalize_sections
    # Reuse the parser via a tiny shim: sections_from_report needs a report object.
    # Inline the same heading split used when loading drafts.
    from radiology import report_sections as rs
    rows = rs._split_legacy_html(html or '')
    return [(row['label'], row['html']) for row in normalize_sections(rows)]


def _strip_leading_section_label(html, label):
    """Remove a duplicated section title the radiologist typed into the editor."""
    body = (html or '').strip()
    if not body or not label:
        return body
    aliases = {
        'clinical information': ['clinical information', 'clinical indication', 'indication'],
        'follow-up': ['follow-up', 'follow up', 'recommendations', 'recommendation'],
        'findings': ['findings', 'exam'],
    }
    names = aliases.get(label.strip().lower(), [label.strip()])
    if label.strip().lower() not in [n.lower() for n in names]:
        names = [label.strip()] + names
    for name in names:
        label_re = re.escape(name).replace(r'\ ', r'\s+')
        patterns = [
            rf'(?is)^\s*<p[^>]*>\s*<strong>\s*{label_re}\s*:?\s*</strong>\s*</p>\s*',
            rf'(?is)^\s*<p[^>]*>\s*<strong>\s*{label_re}\s*:?\s*</strong>\s*',
            rf'(?is)^\s*<strong>\s*{label_re}\s*:?\s*</strong>\s*',
            rf'(?is)^\s*{label_re}\s*:\s*',
        ]
        for pattern in patterns:
            updated = re.sub(pattern, '', body, count=1)
            if updated != body:
                return updated.strip()
    return body


def _body_paragraphs(text):
    """Turn section HTML/text into one or more ReportLab-safe paragraph strings."""
    marked = _markup(text)
    if not marked:
        return []
    # Prefer natural paragraph breaks from the rich editor.
    parts = re.split(r'(?:<br\s*/?>\s*){2,}', marked, flags=re.I)
    cleaned = []
    for part in parts:
        chunk = part.strip()
        if not chunk:
            continue
        # Single line-breaks inside a paragraph stay as <br/>.
        # A bold heading split from its closing tag must not reach ReportLab open.
        cleaned.append(_balance_inline(chunk))
    return cleaned or [_balance_inline(marked)]


def _patient_name(patient):
    surname = (patient.last_name or '').strip().upper()
    given = ' '.join(part for part in (patient.first_name, patient.other_names) if (part or '').strip())
    name = ', '.join(part for part in (surname, given) if part)
    title = (patient.title or '').strip()
    if title and title != '—':
        return f'{title} {name}'.strip()
    return name


def _referring_doctor(visit):
    from referrals.services import report_referring_name
    return report_referring_name(visit)


def _study_title(report, fmt):
    """Header title for the PDF letterhead — never the procedure name."""
    custom = (fmt.get('title_radiology') or '').strip()
    if custom:
        return custom
    modality = report.exam.order.modality.get_modality_type_display()
    return f'{modality} report'


def _letterhead_lines(fmt, centre):
    lines = []
    address = (fmt.get('centre_address') or '').replace('\r', '').strip()
    if address:
        lines.extend(part.strip() for part in address.split('\n') if part.strip())
    contact = '  ·  '.join(part for part in (fmt.get('centre_phone'), fmt.get('centre_email')) if part)
    if contact:
        lines.append(contact)
    header = (fmt.get('header_text') or '').strip()
    if header:
        lines.append(header)
    return lines[:5]


def _paint_page(pdf, doc, ctx, *, headed):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader

    fmt = ctx['fmt']
    font = ctx['font']
    bold = ctx['bold']
    margin = ctx['margin']
    width, height = A4
    pdf.saveState()
    watermark = (fmt.get('watermark_text') or '').strip()
    if watermark:
        pdf.setFont(font, 48)
        pdf.setFillGray(0.88)
        pdf.translate(width / 2, height / 2)
        pdf.rotate(32)
        pdf.drawCentredString(0, 0, watermark[:80])
        pdf.restoreState()
        pdf.saveState()

    if not headed:
        pdf.setFillColor(ctx['mute'])
        pdf.setFont(font, 7.5)
        pdf.drawRightString(width - margin, margin * 0.45, f'{ctx["visit_id"]}  ·  Page {doc.page}')
        pdf.restoreState()
        return

    content_top = ctx.get('content_top') or (margin + 28)
    if (fmt.get('layout_style') or '') == 'MODERN':
        pdf.setFillColor(ctx['accent'])
        pdf.rect(0, height - 8, width, 8, fill=1, stroke=0)

    y = height - margin - 2
    header_image = ctx.get('header_image') or ''
    if header_image:
        from core.report_stationery import draw_fitted_image
        band_bottom = height - content_top + 10
        band_height = max(12, y - band_bottom)
        draw_fitted_image(pdf, header_image, margin, band_bottom, width - (2 * margin), band_height)
    else:
        logo_path = fmt.get('logo_path') or ''
        text_left = margin
        if fmt.get('show_logo') and logo_path:
            abs_logo = os.path.join(settings.MEDIA_ROOT, logo_path)
            if os.path.isfile(abs_logo):
                try:
                    pdf.drawImage(
                        ImageReader(abs_logo), margin, y - 16 * 2.834, width=22 * 2.834, height=16 * 2.834,
                        preserveAspectRatio=True, mask='auto', anchor='w',
                    )
                    text_left = margin + 26 * 2.834
                except Exception:
                    text_left = margin
        pdf.setFillColor(ctx['ink'])
        pdf.setFont(bold, 13)
        centre_name = fmt.get('centre_name') or ctx['centre'].name
        pdf.drawString(text_left, y - 12, centre_name[:70])
        pdf.setFillColor(ctx['accent'])
        pdf.setFont(bold, 11)
        pdf.drawRightString(width - margin, y - 12, ctx['title'][:42])
        y -= 28
        pdf.setFillColor(ctx['mute'])
        pdf.setFont(font, 8)
        for line in ctx['header_lines']:
            pdf.drawString(text_left, y, line[:110])
            y -= 11
    rule_y = height - content_top + 8
    pdf.setStrokeColor(ctx['accent'])
    pdf.setLineWidth(1.2)
    pdf.line(margin, rule_y, width - margin, rule_y)

    footer = (fmt.get('footer_text') or 'Released copies are authorised for clinical use.').strip()
    footer_image = ctx.get('footer_image') or ''
    content_bottom = ctx.get('content_bottom') or (margin + 10)
    footer_y = margin * 0.45
    if footer_image:
        from core.report_stationery import draw_fitted_image
        image_height = max(16, content_bottom - footer_y - 10)
        draw_fitted_image(pdf, footer_image, margin, footer_y + 8, width - (2 * margin), image_height)
        footer_y = min(content_bottom - 12, footer_y + image_height + 6)
    pdf.setFillColor(ctx['mute'])
    pdf.setFont(font, 7.5)
    pdf.drawString(margin, footer_y, footer[:110])
    pdf.drawRightString(width - margin, footer_y, f'{ctx["visit_id"]}  ·  Page {doc.page}')
    pdf.restoreState()


def _page_reserves(fmt, *, letterhead, header_image, footer_image, header_lines, logo_extra):
    """Top and bottom bands reserved on page 1 so the body clears the stationery.

    A copy without the letter heading still keeps the saved blank spaces, so the
    result sits inside pre-printed paper. Page 2 uses a separate plain frame.
    """
    from reportlab.lib.units import mm

    header_set = _clearance_mm(fmt, 'header_clearance_mm')
    footer_set = _clearance_mm(fmt, 'footer_clearance_mm')
    if not letterhead:
        return header_set * mm, (footer_set * mm if footer_set else 8 * mm)
    if header_image:
        auto_top = 22 * mm
    else:
        auto_top = 12 * mm + logo_extra + (4 * mm * len(header_lines))
    auto_bottom = 16 * mm if footer_image else 8 * mm
    top = (header_set * mm) if header_set else auto_top
    bottom = (footer_set * mm) if footer_set else auto_bottom
    return top, bottom


def _clearance_mm(fmt, key):
    try:
        value = int((fmt or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0
    if value < 0:
        return 0
    return min(value, 70)


class _SignatureMark(Flowable):
    """Signature image, ink resting on the bottom edge so it sits above the name."""

    def __init__(self, source, width, height):
        super().__init__()
        self.source = source
        self.box_width = width
        self.box_height = height

    def wrap(self, availWidth, availHeight):
        self.drawWidth = min(self.box_width, availWidth)
        self.drawHeight = self.box_height
        return self.drawWidth, self.drawHeight

    def draw(self):
        from reportlab.lib.utils import ImageReader
        if hasattr(self.source, 'seek'):
            self.source.seek(0)
        self.canv.drawImage(
            ImageReader(self.source),
            0, 0, width=self.drawWidth, height=self.drawHeight,
            preserveAspectRatio=True, mask='auto', anchor='sw',
        )


def _trimmed_signature(path):
    """Drop blank edges so a scanned mark is not floating above its own whitespace."""
    try:
        from io import BytesIO
        from PIL import Image as PilImage
        image = PilImage.open(path).convert('RGBA')
        mask_pixels = []
        for red, green, blue, alpha in image.getdata():
            blank = alpha < 16 or (red > 245 and green > 245 and blue > 245)
            mask_pixels.append(0 if blank else 255)
        mask = PilImage.new('L', image.size)
        mask.putdata(mask_pixels)
        box = mask.getbbox()
        if not box:
            return path
        cropped = image.crop(box)
        buffer = BytesIO()
        cropped.save(buffer, format='PNG')
        buffer.seek(0)
        return buffer
    except Exception:
        return path


def _bold_font(font):
    return {
        'Helvetica': 'Helvetica-Bold',
        'Times-Roman': 'Times-Bold',
        'Courier': 'Courier-Bold',
    }.get(font, 'Helvetica-Bold')


def _age_label(dob, on_date):
    if not dob or not on_date:
        return ''
    on_day = on_date.date() if hasattr(on_date, 'date') else on_date
    years = on_day.year - dob.year - ((on_day.month, on_day.day) < (dob.month, dob.day))
    if years >= 2:
        return f'{years} yrs'
    months = (on_day.year - dob.year) * 12 + on_day.month - dob.month
    if on_day.day < dob.day:
        months -= 1
    if months >= 1:
        return f'{months} mo'
    days = (on_day - dob).days
    return f'{max(days, 0)} days'


def _when(value):
    if not value:
        return ''
    if hasattr(value, 'tzinfo') and timezone.is_aware(value):
        value = timezone.localtime(value)
    if hasattr(value, 'strftime') and hasattr(value, 'hour'):
        return value.strftime('%d %b %Y, %H:%M')
    return _date(value)


def _date(value):
    if not value:
        return ''
    return value.strftime('%d %b %Y')


def _plain(value):
    if isinstance(value, (list, tuple)):
        return ', '.join(str(item) for item in value if item not in (None, ''))
    if isinstance(value, dict):
        return ', '.join(f'{key}: {item}' for key, item in value.items())
    return str(value)


def _image_readable(path):
    if not path or not os.path.isfile(path):
        return False
    try:
        from PIL import Image as PilImage
        with PilImage.open(path) as image:
            image.load()
        return True
    except Exception:
        return False


def _looks_like_html(text):
    # Include closing tags so leftovers like "</p>" after section splits are stripped.
    return bool(re.search(r'</?[a-zA-Z][^>]*>', text or ''))


def _decode_entities(text):
    """Expand HTML entities so &nbsp; never prints literally in the PDF."""
    raw = text or ''
    for _ in range(3):
        next_raw = unescape(raw)
        if next_raw == raw:
            break
        raw = next_raw
    return raw.replace('\xa0', ' ').replace('\u00a0', ' ')


def _markup(text):
    """Turn stored rich text into the small HTML subset ReportLab paragraphs accept."""
    raw = _decode_entities(text or '')
    if not _looks_like_html(raw):
        return escape(raw).replace('\n', '<br/>')
    raw = re.sub(r'(?i)<br\s*/?>', '\n', raw)
    raw = re.sub(r'(?i)</p>\s*', '\n\n', raw)
    raw = re.sub(r'(?i)</div>\s*', '\n', raw)
    raw = re.sub(r'(?i)</tr>\s*', '\n', raw)
    raw = re.sub(r'(?i)</h[1-6]>\s*', '\n', raw)
    raw = re.sub(r'(?i)<li[^>]*>', '• ', raw)
    raw = re.sub(r'(?i)</li>', '\n', raw)
    raw = re.sub(r'(?i)<(strong|b)[^>]*>', '[[B]]', raw)
    raw = re.sub(r'(?i)</(strong|b)>', '[[/B]]', raw)
    raw = re.sub(r'(?i)<(em|i)[^>]*>', '[[I]]', raw)
    raw = re.sub(r'(?i)</(em|i)>', '[[/I]]', raw)
    raw = re.sub(r'(?i)<u[^>]*>', '[[U]]', raw)
    raw = re.sub(r'(?i)</u>', '[[/U]]', raw)
    raw = re.sub(r'<[^>]+>', '', raw)
    raw = escape(raw)
    raw = (
        raw.replace('[[B]]', '<b>').replace('[[/B]]', '</b>')
        .replace('[[I]]', '<i>').replace('[[/I]]', '</i>')
        .replace('[[U]]', '<u>').replace('[[/U]]', '</u>')
    )
    raw = re.sub(r'\n{3,}', '\n\n', raw).strip()
    return _balance_inline(raw.replace('\n', '<br/>'))


def _balance_inline(html):
    """Close bold, italic, and underline tags inside one ReportLab paragraph."""
    token = re.compile(r'<(/?)(b|i|u)\s*>', re.IGNORECASE)
    stack = []
    out = []
    pos = 0
    for match in token.finditer(html or ''):
        out.append(html[pos:match.start()])
        closing = bool(match.group(1))
        tag = match.group(2).lower()
        if not closing:
            stack.append(tag)
            out.append(f'<{tag}>')
        elif tag in stack:
            while stack and stack[-1] != tag:
                out.append(f'</{stack.pop()}>')
            stack.pop()
            out.append(f'</{tag}>')
        pos = match.end()
    out.append((html or '')[pos:])
    while stack:
        out.append(f'</{stack.pop()}>')
    return ''.join(out)
