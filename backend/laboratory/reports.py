"""Printable laboratory report. Amended results stay marked as amended."""
import io
import os

from django.conf import settings


def build_result_pdf(result, *, letterhead=True, preview=False):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    sample = result.sample
    patient = sample.order.visit.patient
    from core.report_format import apply_format_and_signature, resolve_authenticator_for_report, signature_media_path

    snap = result.configuration_snapshot or {}
    if preview or not snap:
        from laboratory.templates_svc import build_configuration_snapshot
        snap = build_configuration_snapshot(result)
        snap = apply_format_and_signature(
            snap, centre=result.sample.centre, signer=None, kind='lab',
        )
    fmt = snap.get('format') or {}
    auth = {} if preview else resolve_authenticator_for_report(
        snap.get('authenticator') or {},
        getattr(result, 'authenticated_by', None),
    )
    margin = max(12, int(fmt.get('margin_mm') or 18)) * 2.834
    font = fmt.get('font_family') or 'Helvetica'
    size = int(fmt.get('body_font_size') or 10)
    title = fmt.get('title_lab') or 'Laboratory Report'
    layout = fmt.get('layout_style') or 'CLASSIC'

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    y = height - margin
    from core.organization import organization_short_name
    pdf.setTitle(f'{organization_short_name()} {sample.sample_id}')

    watermark = 'UNVERIFIED — PREVIEW' if preview else (fmt.get('watermark_text') or '').strip()
    if watermark:
        pdf.saveState()
        pdf.setFont(font, 40)
        pdf.setFillGray(0.9)
        pdf.translate(width / 2, height / 2)
        pdf.rotate(35)
        pdf.drawCentredString(0, 0, watermark)
        pdf.restoreState()

    from core.report_stationery import draw_fitted_image, image_file

    bold = _bold_font(font)
    mode = (fmt.get('header_mode') or '').upper()
    if not mode:
        mode = 'LETTERHEAD' if fmt.get('header_file') else 'COMPOSED'
    header_image = ''
    if letterhead and mode == 'LETTERHEAD':
        header_image = image_file(fmt, 'header_file')
        if header_image and draw_fitted_image(pdf, header_image, margin, y - 64, width - (2 * margin), 64):
            y -= 72
            pdf.setFillColorRGB(*_hex_rgb(fmt.get('primary_color') or '#102033'))
            pdf.setFont(bold, 12)
            pdf.drawCentredString(width / 2, y, title)
            y -= 16
        else:
            header_image = ''
    if letterhead and not header_image:
        if layout == 'MODERN':
            pdf.setFillColorRGB(*_hex_rgb(fmt.get('accent_color') or '#0f766e'))
            pdf.rect(0, height - 18, width, 18, fill=1, stroke=0)

        logo_path = fmt.get('logo_path') or ''
        if fmt.get('show_logo') and logo_path:
            abs_logo = os.path.join(settings.MEDIA_ROOT, logo_path)
            if os.path.isfile(abs_logo):
                try:
                    pdf.drawImage(
                        ImageReader(abs_logo),
                        _aligned_x(fmt.get('logo_align'), margin, width, 90),
                        y - 42, width=90, height=42, preserveAspectRatio=True, mask='auto',
                    )
                    y -= 48
                except Exception:
                    pass

        pdf.setFillColorRGB(*_hex_rgb(fmt.get('primary_color') or '#102033'))
        centre_name = fmt.get('centre_name') or sample.centre.name
        name_align = 'CENTER' if layout == 'CLASSIC' else 'LEFT'
        _draw_aligned(pdf, name_align, margin, width, y, centre_name, bold, 14 if layout == 'CLASSIC' else 13)
        y -= 16
        _draw_aligned(pdf, name_align, margin, width, y, title, font, size)
        y -= 14
        if fmt.get('header_text'):
            for chunk in _wrap(fmt['header_text'], 95):
                _draw_aligned(pdf, 'CENTER', margin, width, y, chunk, font, max(8, size - 1))
                y -= 11
        if fmt.get('centre_address'):
            for chunk in _wrap(fmt['centre_address'], 88):
                _draw_aligned(
                    pdf, fmt.get('address_align') or 'CENTER', margin, width, y,
                    chunk, font, max(8, size - 1),
                )
                y -= 13
        contact = ' · '.join(p for p in [fmt.get('centre_phone'), fmt.get('centre_email')] if p)
        if contact:
            for chunk in _wrap(contact, 88):
                _draw_aligned(
                    pdf, fmt.get('contact_align') or 'CENTER', margin, width, y,
                    chunk, font, max(8, size - 1),
                )
                y -= 13
    y -= 10
    header_clearance = _clearance_pt(fmt, 'header_clearance_mm')
    if header_clearance:
        body_start = height - margin - header_clearance
        # With a letter heading, only move the body down. Without one, the
        # saved space above is left blank for the centre's own paper.
        if not letterhead or y > body_start:
            y = min(y, body_start)
    footer_clearance = _clearance_pt(fmt, 'footer_clearance_mm')
    if footer_clearance:
        body_floor = margin + footer_clearance
    elif letterhead:
        body_floor = margin + 72
    else:
        body_floor = margin + 18

    pdf.setFillColorRGB(0, 0, 0)
    if result.status == 'AMENDED':
        pdf.setFont(bold, 11)
        pdf.drawString(margin, y, 'AMENDED — this copy is not the current released report.')
        y -= 18

    from django.utils import timezone
    from referrals.services import report_referring_name
    referred = report_referring_name(sample.order.visit)
    age = _patient_age_label(patient)
    sex = patient.get_sex_display() if getattr(patient, 'sex', None) else ''
    specimen = sample.specimen_type or sample.order.test.specimen or ''
    visit = sample.order.visit
    registered_at = getattr(visit, 'created_at', None)
    collected_at = getattr(sample, 'collected_at', None)
    reported_at = (
        getattr(result, 'authenticated_at', None)
        or getattr(result, 'reviewed_at', None)
        or getattr(result, 'entered_at', None)
    )
    printed_at = getattr(result, 'released_at', None) or timezone.now()
    # Two-column patient grid (matches catalog preview). Labels are bold.
    pdf.setStrokeColorRGB(*_hex_rgb(fmt.get('primary_color') or '#102033'))
    pdf.setLineWidth(0.7)
    pdf.line(margin, y + 4, width - margin, y + 4)
    y -= 16
    label_size = max(8, size - 1)
    left_col = [
        ('Name', f'{patient.first_name} {patient.last_name}'.strip()),
        ('UHID', patient.uhid or '—'),
        ('Sample type', specimen or '—'),
        ('Sample ID', sample.sample_id),
        ('Registered', _format_report_datetime(registered_at)),
        ('Reported', _format_report_datetime(reported_at)),
    ]
    right_col = [
        ('Age / Gender', f'{age or "—"}{" / " + sex if sex else ""}'),
        ('Visit', visit.visit_id),
        ('Ref. doctor', referred or '—'),
        ('Status', result.get_status_display() if hasattr(result, 'get_status_display') else result.status),
        ('Collected', _format_report_datetime(collected_at)),
        ('Printed / Dispatched', _format_report_datetime(printed_at)),
    ]
    mid = width / 2
    for left, right in zip(left_col, right_col):
        _draw_labeled_field(pdf, margin, y, left[0], left[1], bold=bold, font=font, size=label_size, max_chars=52)
        _draw_labeled_field(pdf, mid, y, right[0], right[1], bold=bold, font=font, size=label_size, max_chars=48)
        y -= 16
    pdf.line(margin, y + 6, width - margin, y + 6)
    y -= 22

    tpl = snap.get('template') if isinstance(snap.get('template'), dict) else {}
    if letterhead and tpl.get('report_header'):
        pdf.setFont(f'{font}-Oblique' if font == 'Helvetica' else font, max(8, size - 1))
        for chunk in _wrap(tpl['report_header'], 95):
            if y < body_floor:
                pdf.showPage()
                y = height - margin
            pdf.drawString(margin, y, chunk)
            y -= 12
        y -= 4
    report_title = (tpl.get('report_title') or sample.order.test.name or '').strip()
    accent = _hex_rgb(fmt.get('accent_color') or '#0f766e')
    if report_title:
        pdf.setFillColorRGB(*accent)
        pdf.setFont(bold, size + 1)
        pdf.drawString(margin, y, report_title.upper()[:90])
        pdf.setFillColorRGB(0, 0, 0)
        y -= 16
    y = _draw_result_body(
        pdf, result, snap, tpl,
        y=y, margin=margin, width=width, height=height,
        font=font, bold=bold, size=size, body_floor=body_floor, accent=accent,
    )
    from laboratory.interpretation import interpretation_html_for_result
    html_interpretation = interpretation_html_for_result(result)
    plain_interpretation = (tpl.get('interpretation') or '').strip()
    if html_interpretation:
        y = _draw_html_interpretation(
            pdf, html_interpretation,
            margin=margin, width=width, height=height, y=y, font=font, size=size, bold=bold,
            floor=body_floor,
        )
    elif plain_interpretation:
        y -= 16
        pdf.setFont(bold, max(8, size - 1))
        pdf.drawString(margin, y, 'Interpretation')
        y -= 16
        pdf.setFont(font, max(8, size - 1))
        for chunk in _wrap(plain_interpretation, 95):
            if y < body_floor:
                pdf.showPage()
                y = height - margin
            pdf.drawString(margin, y, chunk)
            y -= 12
    if result.narrative:
        y -= 10
        pdf.setFont(bold, max(8, size - 1))
        pdf.drawString(margin, y, 'Comments')
        y -= 12
        pdf.setFont(f'{font}-Oblique' if font == 'Helvetica' else font, size)
        for chunk in _wrap(result.narrative, 90):
            if y < body_floor:
                pdf.showPage()
                y = height - margin
            pdf.drawString(margin, y, chunk)
            y -= 13

    report_footer = (tpl.get('report_footer') or '').strip()
    if letterhead and report_footer:
        y -= 10
        pdf.setFont(font, max(8, size - 1))
        for chunk in _wrap(report_footer, 95):
            if y < body_floor:
                pdf.showPage()
                y = height - margin
            pdf.drawString(margin, y, chunk)
            y -= 12

    if auth and result.status in ('AUTHENTICATED', 'RELEASED', 'AMENDED') and fmt.get('show_authenticator_signature', True):
        if y < body_floor + 48:
            pdf.showPage()
            y = height - margin
        y -= 18
        sig_box_w = 180
        sig_x = width - margin - sig_box_w
        pdf.setFont(font, max(8, size - 1))
        pdf.drawCentredString(sig_x + sig_box_w / 2, y, fmt.get('signature_label') or 'Authenticated by')
        y -= 8
        abs_sig = signature_media_path(auth.get('signature_path') or '')
        if abs_sig and os.path.isfile(abs_sig):
            try:
                pdf.drawImage(
                    ImageReader(abs_sig), sig_x + 20, y - 48,
                    width=140, height=48, preserveAspectRatio=True, mask='auto',
                )
                y -= 52
            except Exception:
                y -= 4
        pdf.setStrokeColorRGB(0.11, 0.14, 0.19)
        pdf.setLineWidth(0.8)
        pdf.line(sig_x, y, sig_x + sig_box_w, y)
        y -= 12
        pdf.setFont(bold, size)
        pdf.drawCentredString(sig_x + sig_box_w / 2, y, auth.get('name') or '')
        y -= 12
        if auth.get('title'):
            pdf.setFont(font, max(8, size - 1))
            pdf.drawCentredString(sig_x + sig_box_w / 2, y, auth['title'])
            y -= 11
        if auth.get('qualifications'):
            pdf.setFont(font, max(8, size - 1))
            pdf.drawCentredString(sig_x + sig_box_w / 2, y, auth['qualifications'][:60])
            y -= 11
        if auth.get('license_number'):
            pdf.setFont(font, max(8, size - 1))
            pdf.drawCentredString(sig_x + sig_box_w / 2, y, f"Reg. No: {auth['license_number']}"[:60])

    if letterhead:
        footer = (fmt.get('footer_text') or '').strip() or 'Released copies are the copies authorised for clinical use. Analyzer import never releases a result.'
        footer_image = image_file(fmt, 'footer_file')
        text_y = 28
        if footer_image and draw_fitted_image(pdf, footer_image, margin, 22, width - (2 * margin), 36):
            text_y = 62
        pdf.setFont(font, 8)
        pdf.drawString(margin, text_y, footer[:120])
    pdf.save()
    raw = buffer.getvalue()
    if not letterhead:
        return raw
    from core.report_stationery import apply_pdf_stationery
    return apply_pdf_stationery(raw, fmt)


def _draw_result_body(pdf, result, snap, tpl, *, y, margin, width, height, font, bold, size, body_floor, accent):
    """LEGACY keeps four columns and prints the method beneath or beside the row.

    A non-legacy profile reads stored column roles. The Method column exists only then.
    """
    from laboratory.profiles import columns_for, profile_of
    from laboratory.services import plain_range_text

    profile = profile_of(tpl)
    columns = columns_for(tpl)
    usable = width - (2 * margin)

    def ensure(space):
        nonlocal y
        if y < body_floor + space:
            pdf.showPage()
            y = height - margin
            pdf.setFont(font, size)

    if columns and profile != 'KEY_VALUE':
        y = _draw_grid(
            pdf, result, snap, columns, profile,
            y=y, margin=margin, width=width, height=height, usable=usable,
            font=font, bold=bold, size=size, body_floor=body_floor, accent=accent,
        )
    elif profile == 'KEY_VALUE':
        y = _draw_key_values(
            pdf, result, snap, y=y, margin=margin, width=width, height=height,
            font=font, bold=bold, size=size, body_floor=body_floor,
        )

    if profile in ('QUAL_GRID', 'COMPOSITE', 'QUANT_GRID', 'LEGACY'):
        for kit in snap.get('kit_rows') or []:
            fields = kit.get('fields') or []
            if not fields:
                continue
            ensure(16)
            label = fields[0].get('value') or kit.get('group') or ''
            result_text = fields[1].get('value') if len(fields) > 1 else ''
            prefix = kit.get('group') or ''
            pdf.setFont(font, size)
            pdf.drawString(margin + 2, y, _fit(pdf, f'{prefix} {label}'.strip(), font, size, usable * 0.55))
            pdf.drawString(margin + usable * 0.58, y, _fit(pdf, str(result_text), font, size, usable * 0.4))
            y -= 16

    sections = (tpl or {}).get('sections') or []
    if profile != 'LEGACY':
        for section in sections:
            body = (section.get('body') or '').strip()
            title = (section.get('title') or '').strip()
            if not body and not title:
                continue
            ensure(28)
            pdf.setFont(bold, size)
            pdf.drawString(margin, y, title[:90])
            y -= 14
            pdf.setFont(font, max(8, size - 1))
            for chunk in _wrap(body, 95):
                ensure(14)
                pdf.drawString(margin, y, chunk)
                y -= 12
            y -= 6

    lines = snap.get('susceptibility_lines') or []
    if lines and profile in ('SUSCEPTIBILITY', 'COMPOSITE'):
        ensure(36)
        pdf.setFont(bold, max(8, size - 1))
        pdf.drawString(margin, y, 'DRUG NAME')
        pdf.drawString(margin + usable * 0.46, y, 'SUSCEPTIBILITY')
        pdf.drawString(margin + usable * 0.72, y, 'MIC')
        y -= 14
        pdf.setFont(font, size)
        for line in lines:
            ensure(16)
            drug = line.get('antibiotic') or ''
            call = {'S': 'S', 'I': 'I', 'R': 'R'}.get(line.get('interpretation') or '', line.get('interpretation') or '')
            organism = line.get('organism') or ''
            pdf.drawString(margin, y, _fit(pdf, drug, font, size, usable * 0.42))
            pdf.drawString(margin + usable * 0.46, y, call)
            pdf.drawString(margin + usable * 0.72, y, _fit(pdf, line.get('mic') or '', font, size, usable * 0.25))
            y -= 13
            if organism:
                pdf.setFont(font, max(8, size - 2))
                pdf.drawString(margin, y, _fit(pdf, organism, font, max(8, size - 2), usable * 0.8))
                pdf.setFont(font, size)
                y -= 12
        y -= 8
    return y


def _draw_key_values(pdf, result, snap, *, y, margin, width, height, font, bold, size, body_floor):
    usable = width - (2 * margin)

    def ensure(space):
        nonlocal y
        if y < body_floor + space:
            pdf.showPage()
            y = height - margin
            pdf.setFont(font, size)

    for row_snap, row in _ordered_result_rows(result, snap):
        if row_snap.get('include_in_report') is False:
            continue
        if row is not None and row.show_on_report is False:
            continue
        name = row_snap.get('name') or (row.parameter.name if row else '')
        value = (row.value if row else row_snap.get('value')) or ''
        if not name and not value:
            continue
        if '<' in value:
            ensure(18)
            pdf.setFont(bold, size)
            pdf.drawString(margin, y, _fit(pdf, name, bold, size, usable * 0.4))
            y = _draw_rich_result(
                pdf, value, x=margin + usable * 0.42, y=y, width=usable * 0.55,
                font=font, size=size, height=height, margin=margin, body_floor=body_floor,
            )
            y -= 4
            continue
        plain = _plain_result_text(value)
        lines = _wrap_text(pdf, plain, font, size, usable * 0.55) or ['']
        ensure(8 + (len(lines) * (size + 2)))
        pdf.setFont(bold, size)
        pdf.drawString(margin, y, _fit(pdf, name, bold, size, usable * 0.4))
        pdf.setFont(font, size)
        for index, line in enumerate(lines):
            pdf.drawString(margin + usable * 0.42, y - (index * (size + 2)), line)
        y -= max(16, 4 + (len(lines) * (size + 2)))
    return y


def _draw_grid(pdf, result, snap, columns, profile, *, y, margin, width, height, usable, font, bold, size, body_floor, accent):
    from laboratory.services import range_print_lines

    def ensure(space):
        nonlocal y
        if y < body_floor + space:
            pdf.showPage()
            y = height - margin
            pdf.setFont(font, size)

    weights = {
        'NAME': 0.24, 'RESULT': 0.14, 'UNIT': 0.12, 'REFERENCE': 0.28, 'METHOD': 0.22, 'COMMENT': 0.16,
    }
    if profile == 'LEGACY':
        weights = {'NAME': 0.32, 'RESULT': 0.16, 'UNIT': 0.14, 'REFERENCE': 0.38}
    total = sum(weights.get(column['role'], 0.12) for column in columns) or 1
    x = margin
    placed = []
    for column in columns:
        col_w = usable * (weights.get(column['role'], 0.12) / total)
        placed.append({**column, 'x': x, 'width': col_w})
        x += col_w
    header_size = max(7, size - 2)
    header_bits = [
        (column['x'] + 2, _wrap_header(pdf, column['caption'], bold, header_size, column['width'] - 6))
        for column in placed
    ]
    line_count = max((len(lines) for _x, lines in header_bits), default=1)
    line_gap = header_size + 2
    bar_h = 8 + (line_gap * line_count)
    pdf.setFillColorRGB(0.945, 0.953, 0.96)
    pdf.rect(margin, y - (bar_h - header_size), usable, bar_h, fill=1, stroke=0)
    pdf.setFillColorRGB(0.06, 0.13, 0.20)
    pdf.setFont(bold, header_size)
    for hx, lines in header_bits:
        for index, line in enumerate(lines):
            pdf.drawString(hx, y - (index * line_gap), line)
    pdf.setFillColorRGB(0, 0, 0)
    y -= bar_h + 4
    pdf.setFont(font, size)
    last_section = None
    by_role = {column['role']: column for column in placed}
    for row_snap, row in _ordered_result_rows(result, snap):
        if row_snap.get('include_in_report') is False:
            continue
        if row is not None and row.show_on_report is False:
            continue
        ensure(18)
        subtitle = (row_snap.get('section_label') or '').strip()
        if subtitle and subtitle != last_section:
            pdf.setFillColorRGB(*accent)
            pdf.setFont(bold, size)
            pdf.drawString(margin, y, subtitle.upper()[:80])
            pdf.setFillColorRGB(0, 0, 0)
            y -= 16
            last_section = subtitle
            pdf.setFont(font, size)
        name = row_snap.get('name') or (row.parameter.name if row else '')
        value = (row.value if row else row_snap.get('value')) or ''
        if subtitle and name and name.strip().lower() == subtitle.strip().lower() and not value.strip():
            continue
        result_type = (row_snap.get('result_type') or '').upper()
        if not result_type and row is not None:
            result_type = (getattr(row.parameter, 'result_type', '') or '').upper()
        if result_type in ('TEXT', 'COMMENT') and value.strip():
            name_column = by_role.get('NAME')
            result_column = by_role.get('RESULT')
            text_x = (result_column['x'] + 2) if result_column else margin
            text_width = max(40, (width - margin) - text_x)
            name_font = bold if row_snap.get('parameter_in_bold') else font
            name_lines = (
                _wrap_header(pdf, name, name_font, size, name_column['width'] - 6)
                if name_column and name else []
            )
            ensure(18)
            if name_lines:
                pdf.setFont(name_font, size)
                pdf.drawString(name_column['x'] + 2, y, name_lines[0])
            y = _draw_rich_result(
                pdf, value, x=text_x, y=y, width=text_width, font=font, size=size,
                height=height, margin=margin, body_floor=body_floor,
            )
            for extra in name_lines[1:]:
                ensure(size + 4)
                pdf.setFont(name_font, size)
                pdf.drawString(name_column['x'] + 2, y, extra)
                y -= size + 2
            y -= 8
            pdf.setStrokeColorRGB(0.90, 0.89, 0.86)
            pdf.setLineWidth(0.4)
            pdf.line(margin, y + 4, width - margin, y + 4)
            y -= 12
            continue
        flag = ((row.flag if row else row_snap.get('flag')) or '').upper()
        unit = row_snap.get('unit') or (row.parameter.unit if row else '')
        range_text = ''
        if row_snap.get('show_reference_range', True):
            range_text = (row.reference_display if row else '') or row_snap.get('matched_display') or ''
        method, position = _row_method(row_snap, row)
        comment = (row.comment if row else row_snap.get('comment')) or ''
        shown = value
        if flag in ('LOW', 'CRITICAL_LOW'):
            shown = f'{shown} L'.strip()
        elif flag in ('HIGH', 'CRITICAL_HIGH'):
            shown = f'{shown} H'.strip()
        cells = {
            'NAME': name,
            'RESULT': shown,
            'UNIT': unit or '',
            'REFERENCE': range_text,
            'METHOD': method if profile != 'LEGACY' else '',
            'COMMENT': comment,
        }
        name_font = bold if row_snap.get('parameter_in_bold') else font
        abnormal = flag in ('LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH')
        ref_column = by_role.get('REFERENCE')
        ref_size = max(8, size - 1)
        ref_lines = []
        if range_text and ref_column:
            for paragraph in range_print_lines(range_text) or ['']:
                ref_lines.extend(
                    _wrap_header(pdf, paragraph, font, ref_size, ref_column['width'] - 6) or ['']
                )
            ensure(8 + (len(ref_lines) * (ref_size + 2)))
        row_drop = 14
        for column in placed:
            text = cells.get(column['role'], '')
            if column['role'] == 'METHOD' and profile == 'LEGACY':
                continue
            cell_font = name_font if column['role'] == 'NAME' else (bold if abnormal and column['role'] == 'RESULT' else font)
            cell_size = size
            if column['role'] == 'METHOD':
                cell_size = max(7, size - 2)
                lines = _wrap_header(pdf, text, cell_font, cell_size, column['width'] - 4) if text else []
                if lines:
                    pdf.setFillColorRGB(0.35, 0.32, 0.29)
                    pdf.setFont(cell_font, cell_size)
                    for index, line in enumerate(lines[:3]):
                        pdf.drawString(column['x'] + 2, y - (index * (cell_size + 2)), line)
                    pdf.setFillColorRGB(0, 0, 0)
                    if len(lines) > 1:
                        row_drop = max(row_drop, 4 + (len(lines[:3]) * (cell_size + 2)))
                continue
            if column['role'] == 'NAME' and text:
                lines = _wrap_header(pdf, text, cell_font, cell_size, column['width'] - 6)
                for index, line in enumerate(lines):
                    pdf.setFont(cell_font, cell_size)
                    pdf.drawString(column['x'] + 2, y - (index * (cell_size + 2)), line)
                if len(lines) > 1:
                    row_drop = max(row_drop, 4 + (len(lines) * (cell_size + 2)))
                continue
            if column['role'] == 'REFERENCE' and ref_lines:
                leading = ref_size + 2
                pdf.setFont(font, ref_size)
                for index, line in enumerate(ref_lines):
                    pdf.drawString(column['x'] + 2, y - (index * leading), line)
                row_drop = max(row_drop, 4 + (len(ref_lines) * leading))
                continue
            if column['role'] == 'COMMENT' and text:
                cell_size = max(8, size - 1)
                leading = cell_size + 2
                lines = []
                for paragraph in range_print_lines(text) or ['']:
                    lines.extend(_wrap_header(pdf, paragraph, cell_font, cell_size, column['width'] - 6) or [''])
                pdf.setFont(cell_font, cell_size)
                for index, line in enumerate(lines):
                    pdf.drawString(column['x'] + 2, y - (index * leading), line)
                row_drop = max(row_drop, 4 + (len(lines) * leading))
                continue
            if column['role'] == 'RESULT' and abnormal:
                pdf.setFillColorRGB(0.71, 0.14, 0.09)
            pdf.setFont(cell_font, cell_size)
            pdf.drawString(column['x'] + 2, y, _fit(pdf, text, cell_font, cell_size, column['width'] - 6))
            pdf.setFillColorRGB(0, 0, 0)
        if profile == 'LEGACY' and method:
            method_size = max(7, size - 2)
            pdf.setFillColorRGB(0.35, 0.32, 0.29)
            pdf.setFont(font, method_size)
            if position == 'BESIDE' and by_role.get('REFERENCE'):
                ref = by_role['REFERENCE']
                pdf.drawRightString(
                    ref['x'] + ref['width'] - 2, y,
                    _fit(pdf, method, font, method_size, ref['width'] * 0.45),
                )
            else:
                wrapped = _wrap_header(pdf, f'Method: {method}', font, method_size, usable * 0.45)
                for index, line in enumerate(wrapped[:4]):
                    pdf.drawString(margin + 8, y - ((index + 1) * (method_size + 2)), line)
                row_drop = max(row_drop, 4 + ((len(wrapped[:4]) + 1) * (method_size + 2)))
            pdf.setFillColorRGB(0, 0, 0)
            pdf.setFont(font, size)
        y -= row_drop
        y -= 8
        pdf.setStrokeColorRGB(0.90, 0.89, 0.86)
        pdf.setLineWidth(0.4)
        pdf.line(margin, y + 4, width - margin, y + 4)
        y -= 12
    return y


def result_table(result):
    """Column captions and ordered rows from the test format frozen on the result."""
    from laboratory.interpretation import interpretation_html_for_result
    from laboratory.services import plain_range_text

    snap = result.configuration_snapshot or {}
    tpl = snap.get('template') if isinstance(snap.get('template'), dict) else {}
    rows = []
    for item, row in _ordered_result_rows(result, snap):
        reference = ((row.reference_display if row else '') or item.get('matched_display') or '')
        rows.append({
            'subtitle': (item.get('section_label') or '').strip(),
            'name': item.get('name') or (row.parameter.name if row else ''),
            'method': (item.get('method_name') or (getattr(row.parameter, 'method_name', '') if row else '') or ''),
            'method_position': (
                (item.get('result_position') or '')
                or (getattr(row.parameter, 'result_position', '') if row else '')
                or 'BENEATH'
            ).upper(),
            'value': (row.value if row else item.get('value')) or '',
            'flag': (row.flag if row else item.get('flag')) or '',
            'unit': item.get('unit') or (row.parameter.unit if row else ''),
            'reference': reference,
            'reference_plain': plain_range_text(reference),
            'bold': bool(item.get('parameter_in_bold')),
        })
    from laboratory.profiles import columns_for

    test_name = result.sample.order.test.name
    html_interpretation = interpretation_html_for_result(result)
    plain_interpretation = '' if html_interpretation else (tpl.get('interpretation') or '')
    return {
        'title': (tpl.get('report_title') or '').strip() or test_name,
        'captions': [column['caption'] for column in columns_for(tpl)],
        'header': tpl.get('report_header') or '',
        'footer': tpl.get('report_footer') or '',
        'interpretation': plain_interpretation,
        'interpretation_html': html_interpretation,
        'rows': rows,
    }


def _ordered_result_rows(result, snap):
    """Print in the mapped format sequence. Values outside that format follow."""
    values = {row.parameter_id: row for row in result.values.select_related('parameter')}
    ordered = []
    seen = set()
    for item in snap.get('parameters') or []:
        parameter_id = item.get('parameter_id')
        seen.add(parameter_id)
        if item.get('include_in_report') is False:
            continue
        ordered.append((item, values.get(parameter_id)))
    for row in result.values.select_related('parameter'):
        if row.parameter_id not in seen:
            ordered.append(({}, row))
    return ordered


def _aligned_x(align, margin, width, block_width):
    if (align or '').upper() == 'RIGHT':
        return width - margin - block_width
    if (align or '').upper() == 'CENTER':
        return max(margin, (width - block_width) / 2)
    return margin


def _draw_aligned(pdf, align, margin, width, y, text, font_name, size):
    pdf.setFont(font_name, size)
    shown = (text or '')[:110]
    align = (align or 'LEFT').upper()
    if align == 'CENTER':
        pdf.drawCentredString(width / 2, y, shown)
    elif align == 'RIGHT':
        pdf.drawRightString(width - margin, y, shown)
    else:
        pdf.drawString(margin, y, shown)


def _format_report_datetime(value):
    if not value:
        return '—'
    from django.utils import timezone
    if hasattr(value, 'tzinfo') and timezone.is_aware(value):
        value = timezone.localtime(value)
    if hasattr(value, 'strftime') and hasattr(value, 'hour'):
        return value.strftime('%d %b %Y, %H:%M')
    if hasattr(value, 'strftime'):
        return value.strftime('%d %b %Y')
    return str(value)


def _draw_labeled_field(pdf, x, y, label, value, *, bold, font, size, max_chars=52):
    """Draw a bold field label and a regular-weight value on one line."""
    label_text = f'{label}: '
    value_text = str(value or '—')
    pdf.setFont(bold, size)
    pdf.drawString(x, y, label_text)
    label_w = pdf.stringWidth(label_text, bold, size)
    remaining = max(8, max_chars - len(label_text))
    pdf.setFont(font, size)
    pdf.drawString(x + label_w, y, value_text[:remaining])


def _row_method(row_snap, row):
    method = (row_snap.get('method_name') or '').strip()
    if not method and row is not None:
        method = (getattr(row.parameter, 'method_name', '') or '').strip()
    position = (row_snap.get('result_position') or '').upper()
    if not position and row is not None:
        position = (getattr(row.parameter, 'result_position', '') or '').upper()
    return method, position or 'BENEATH'


def _plain_result_text(text):
    """Turn a stored result into the wording that should print, including every line."""
    from laboratory.services import range_print_lines

    return '\n'.join(range_print_lines(text)).strip()


def _draw_rich_result(pdf, html, *, x, y, width, font, size, height, margin, body_floor):
    """Print a text or comment result, keeping superscripts, subscripts, and line breaks."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph
    from laboratory.interpretation import to_reportlab_markup

    def ensure(space):
        nonlocal y
        if y < body_floor + space:
            pdf.showPage()
            y = height - margin
            pdf.setFont(font, size)

    markup = to_reportlab_markup(html)
    if not markup:
        plain = _plain_result_text(html)
        if not plain:
            return y
        markup = plain.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br/>')
    style = ParagraphStyle(
        'lab-rich-result',
        fontName=font,
        fontSize=size,
        leading=size + 2,
    )
    for chunk in markup.split('<br/>'):
        text = chunk.strip()
        if not text:
            ensure(8)
            y -= 8
            continue
        para = Paragraph(text, style)
        _used, block_h = para.wrap(max(40, width), 2000)
        ensure(block_h + 2)
        para.drawOn(pdf, x, y - block_h + size - 2)
        y -= block_h + 1
    return y


def _wrap_text(pdf, text, font_name, font_size, max_width):
    """Wrap result wording onto whole words. A word wider than the line is split, not cut with an ellipsis."""
    lines = []
    for paragraph in (text or '').split('\n'):
        words = [word for word in paragraph.split() if word]
        if not words:
            if lines:
                lines.append('')
            continue
        current = ''
        for word in words:
            pieces = [word]
            if max_width > 0 and pdf.stringWidth(word, font_name, font_size) > max_width:
                pieces = []
                chunk = ''
                for char in word:
                    trial = chunk + char
                    if chunk and pdf.stringWidth(trial, font_name, font_size) > max_width:
                        pieces.append(chunk)
                        chunk = char
                    else:
                        chunk = trial
                if chunk:
                    pieces.append(chunk)
            for piece in pieces:
                trial = f'{current} {piece}'.strip()
                if not current or pdf.stringWidth(trial, font_name, font_size) <= max_width:
                    current = trial
                else:
                    lines.append(current)
                    current = piece
        if current:
            lines.append(current)
    return lines


def _wrap_header(pdf, text, font_name, font_size, max_width):
    """Wrap a column caption onto whole words. Never cut it with an ellipsis."""
    words = [word for word in (text or '').split() if word]
    if not words:
        return []
    lines = []
    current = ''
    for word in words:
        if pdf.stringWidth(word, font_name, font_size) > max_width:
            if current:
                lines.append(current)
            lines.append(_fit(pdf, word, font_name, font_size, max_width))
            current = ''
            continue
        trial = f'{current} {word}'.strip()
        if not current or pdf.stringWidth(trial, font_name, font_size) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _fit(pdf, text, font_name, font_size, max_width):
    """Keep text inside its column instead of running into the next one."""
    shown = (text or '').replace('\n', ' ').strip()
    if max_width <= 0 or pdf.stringWidth(shown, font_name, font_size) <= max_width:
        return shown
    ellipsis = '…'
    while shown and pdf.stringWidth(shown + ellipsis, font_name, font_size) > max_width:
        shown = shown[:-1]
    return f'{shown}{ellipsis}' if shown else ''


def _bold_font(font):
    return {
        'Helvetica': 'Helvetica-Bold',
        'Times-Roman': 'Times-Bold',
        'Courier': 'Courier-Bold',
    }.get(font, 'Helvetica-Bold')


def _hex_rgb(value):
    raw = (value or '#102033').lstrip('#')
    if len(raw) != 6:
        raw = '102033'
    return tuple(int(raw[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _clearance_pt(fmt, key):
    try:
        millimetres = int((fmt or {}).get(key) or 0)
    except (TypeError, ValueError):
        return 0
    if millimetres <= 0:
        return 0
    return min(millimetres, 70) * 2.834


def _draw_html_interpretation(pdf, html, *, margin, width, height, y, font, size, bold, floor=None):
    """Print a centre's rich-text interpretation under the result rows."""
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph
    from laboratory.interpretation import to_reportlab_markup

    markup = to_reportlab_markup(html)
    if not markup:
        return y
    limit = floor if floor is not None else margin + 72
    y -= 10
    if y < limit:
        pdf.showPage()
        y = height - margin
    pdf.setFillColorRGB(0, 0, 0)
    pdf.setFont(bold, max(8, size - 1))
    pdf.drawString(margin, y, 'Interpretation')
    y -= 14
    style = ParagraphStyle(
        'lab-interpretation',
        fontName=font,
        fontSize=max(8, size - 1),
        leading=max(11, size + 2),
    )
    avail = width - (2 * margin)
    for chunk in markup.split('<br/>'):
        text = chunk.strip()
        if not text:
            y -= 8
            continue
        para = Paragraph(text, style)
        _used, block_h = para.wrap(avail, 2000)
        if y - block_h < (floor if floor is not None else margin + 48):
            pdf.showPage()
            y = height - margin
        para.drawOn(pdf, margin, y - block_h)
        y -= block_h + 2
    return y


def _wrap(text, size):
    words = (text or '').split()
    line = ''
    for word in words:
        trial = f'{line} {word}'.strip()
        if len(trial) > size:
            if line:
                yield line
            line = word
        else:
            line = trial
    if line:
        yield line


def _patient_age_label(patient):
    dob = getattr(patient, 'date_of_birth', None)
    if not dob:
        return ''
    from django.utils import timezone
    today = timezone.localdate()
    years = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    if years < 1:
        months = (today.year - dob.year) * 12 + today.month - dob.month
        if today.day < dob.day:
            months -= 1
        return f'{max(months, 0)} Month(s)'
    return f'{years} Years'
