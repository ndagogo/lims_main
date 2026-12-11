"""Centre payment-receipt branding and thermal paper layout."""
from __future__ import annotations

from core.models import CentreReceiptFormat

ELEMENT_LABELS = {
    'logo': 'Centre logo',
    'org_name': 'Organisation name',
    'centre_name': 'Centre name',
    'address': 'Address',
    'contact': 'Phone & email',
}

ALIGN_CSS = {
    'LEFT': 'left',
    'CENTER': 'center',
    'RIGHT': 'right',
}


def get_receipt_format(centre) -> CentreReceiptFormat:
    defaults = {'header_order': list(CentreReceiptFormat.HEADER_ELEMENTS)}
    fmt, created = CentreReceiptFormat.objects.get_or_create(centre=centre, defaults=defaults)
    if not created and not fmt.header_order:
        fmt.header_order = list(CentreReceiptFormat.HEADER_ELEMENTS)
        fmt.save(update_fields=['header_order', 'updated_at'])
    return fmt


def paper_page_size_points(fmt: CentreReceiptFormat):
    """ReportLab pagesize for the receipt format."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm

    if fmt.paper_width == 'THERMAL_58':
        return (58 * mm, 200 * mm)
    if fmt.paper_width == 'THERMAL_80':
        return (80 * mm, 220 * mm)
    return A4


def receipt_branding_context(centre, *, fmt=None, org_legal_name=''):
    """Structured branding blocks for HTML/PDF receipts and the catalogue preview."""
    fmt = fmt or get_receipt_format(centre)
    show_name = bool(getattr(centre, 'show_centre_name_on_receipt', True))
    contact = centre.receipt_contact_line() if hasattr(centre, 'receipt_contact_line') else ''
    footer = (getattr(centre, 'receipt_footer', '') or '').strip()
    blocks = []
    for key in fmt.normalized_header_order():
        if key == 'logo':
            if not (fmt.show_logo and centre.logo):
                continue
            blocks.append({
                'key': 'logo',
                'align': fmt.logo_align,
                'align_css': ALIGN_CSS.get(fmt.logo_align, 'center'),
                'logo_url': centre.logo.url if centre.logo else '',
                'alt': f'{centre.name} logo',
            })
        elif key == 'org_name':
            if not (fmt.show_org_name and org_legal_name):
                continue
            blocks.append({
                'key': 'org_name',
                'align': fmt.org_align,
                'align_css': ALIGN_CSS.get(fmt.org_align, 'center'),
                'text': org_legal_name,
            })
        elif key == 'centre_name':
            if not show_name:
                continue
            blocks.append({
                'key': 'centre_name',
                'align': fmt.name_align,
                'align_css': ALIGN_CSS.get(fmt.name_align, 'center'),
                'text': centre.name,
            })
        elif key == 'address':
            address = (centre.address or '').strip()
            if not (fmt.show_address and address):
                continue
            blocks.append({
                'key': 'address',
                'align': fmt.address_align,
                'align_css': ALIGN_CSS.get(fmt.address_align, 'center'),
                'text': address,
            })
        elif key == 'contact':
            if not (fmt.show_contact and contact):
                continue
            blocks.append({
                'key': 'contact',
                'align': fmt.contact_align,
                'align_css': ALIGN_CSS.get(fmt.contact_align, 'center'),
                'text': contact,
            })
    return {
        'format': fmt,
        'blocks': blocks,
        'show_footer': bool(fmt.show_footer and footer),
        'footer_text': footer if fmt.show_footer else '',
        'footer_align': fmt.footer_align,
        'footer_align_css': ALIGN_CSS.get(fmt.footer_align, 'center'),
        'paper_width': fmt.paper_width,
        'paper_width_mm': fmt.paper_width_mm(),
        'is_thermal': fmt.is_thermal(),
        'body_font_size': fmt.body_font_size,
        'margin_mm': fmt.margin_mm,
        'compact_mode': fmt.compact_mode,
        'show_referral_doctor': bool(fmt.show_referral_doctor),
        'sheet_max_width': f'{fmt.paper_width_mm()}mm' if fmt.is_thermal() else '760px',
    }


def receipt_referring_doctor_name(visit, *, fmt=None) -> str:
    """Referring doctor chosen at registration, when this centre prints that name."""
    from django.core.exceptions import ObjectDoesNotExist

    fmt = fmt or get_receipt_format(visit.centre)
    if not fmt.show_referral_doctor:
        return ''
    try:
        doctor = visit.referral_attribution.doctor
    except ObjectDoesNotExist:
        return ''
    if getattr(doctor, 'is_default_placeholder', False):
        return ''
    return ' '.join(
        part for part in (doctor.title, doctor.first_name, doctor.last_name)
        if (part or '').strip()
    )


def order_editor_rows(fmt: CentreReceiptFormat):
    return [
        {'key': key, 'label': ELEMENT_LABELS.get(key, key)}
        for key in fmt.normalized_header_order()
    ]
