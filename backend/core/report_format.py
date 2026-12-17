"""Centre report formatting and authenticator signature snapshots."""
from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings

from core.models import CentreReportFormat


def get_report_format(centre) -> CentreReportFormat:
    fmt, _ = CentreReportFormat.objects.get_or_create(centre=centre)
    return fmt


def unverified_watermark_text(centre) -> str:
    """Watermark on signed (FINAL) copies awaiting approval."""
    text = (get_report_format(centre).watermark_text or '').strip()
    return text or 'UNVERIFIED'


def approved_watermark_text(centre=None) -> str:
    """Watermark on approved copies ready for (or used during) dispatch."""
    return 'APPROVED'


def status_watermark_text(status, centre) -> str:
    """Status watermark for finished PDFs. Released copies have no status mark."""
    if status == 'FINAL':
        return unverified_watermark_text(centre)
    if status == 'APPROVED':
        return approved_watermark_text(centre)
    return ''


def format_snapshot(centre) -> dict:
    fmt = get_report_format(centre)
    logo_path = ''
    if fmt.show_logo and centre.logo:
        logo_path = centre.logo.name
    return {
        'centre_code': centre.code,
        'centre_name': centre.name,
        'centre_address': centre.address if fmt.show_centre_address else '',
        'centre_phone': (
            ' · '.join(centre.receipt_phone_numbers()) or centre.phone
            if fmt.show_centre_contact else ''
        ),
        'centre_email': centre.email if fmt.show_centre_contact else '',
        'logo_path': logo_path,
        'title_lab': fmt.title_lab,
        'title_radiology': fmt.title_radiology,
        'header_text': fmt.header_text,
        'footer_text': fmt.footer_text,
        'header_file': fmt.header_file.name if fmt.header_file else '',
        'footer_file': fmt.footer_file.name if fmt.footer_file else '',
        'show_logo': fmt.show_logo,
        'header_mode': fmt.header_mode,
        'logo_align': fmt.logo_align,
        'address_align': fmt.address_align,
        'contact_align': fmt.contact_align,
        'layout_style': fmt.layout_style,
        'font_family': fmt.font_family,
        'body_font_size': fmt.body_font_size,
        'margin_mm': fmt.margin_mm,
        'header_clearance_mm': fmt.header_clearance_mm,
        'footer_clearance_mm': fmt.footer_clearance_mm,
        'primary_color': fmt.primary_color,
        'accent_color': fmt.accent_color,
        'show_authenticator_signature': fmt.show_authenticator_signature,
        'signature_label': fmt.signature_label,
        'watermark_text': fmt.watermark_text,
    }


def signature_snapshot(user) -> dict:
    if user is None:
        return {}
    path = ''
    if getattr(user, 'signature', None):
        try:
            path = user.signature.name or ''
        except ValueError:
            path = ''
    title = ''
    if hasattr(user, 'professional_title'):
        title = user.professional_title
    else:
        title = (getattr(user, 'job_title', None) or getattr(user, 'signature_title', None) or '').strip()
    return {
        'user_id': str(user.pk),
        'name': str(user),
        'title': title,
        'qualifications': (getattr(user, 'qualifications', None) or '').strip(),
        'license_number': (getattr(user, 'license_number', None) or '').strip(),
        'department': (getattr(user, 'department', None) or '').strip(),
        'specialty': (getattr(user, 'specialty', None) or '').strip(),
        'signature_path': path,
        'has_signature': bool(path),
    }


def signature_media_path(relative_path: str) -> str:
    """Absolute filesystem path for a media-relative signature/logo file."""
    rel = (relative_path or '').replace('\\', '/').lstrip('/')
    if not rel:
        return ''
    return str(Path(settings.MEDIA_ROOT) / Path(rel))


def signature_file_exists(relative_path: str) -> bool:
    abs_path = signature_media_path(relative_path)
    return bool(abs_path) and os.path.isfile(abs_path)


def resolve_authenticator_for_report(frozen_auth, signer=None) -> dict:
    """
    Authenticator block for PDF printing.

    Prefer the frozen snapshot from authentication. If that snapshot has no
    usable signature image (older authentications before the upload gate, or a
    missing media file), fall back to the live authenticator's uploaded signature
    so released reports still show the signer's mark.
    """
    auth = dict(frozen_auth or {})
    path = (auth.get('signature_path') or '').strip()
    if path and signature_file_exists(path):
        auth['has_signature'] = True
        return auth

    live = signature_snapshot(signer) if signer is not None else {}
    live_path = (live.get('signature_path') or '').strip()
    if live_path and signature_file_exists(live_path):
        merged = {**live, **{k: v for k, v in auth.items() if v not in (None, '', [], {})}}
        # Live signature wins when frozen path is missing/unreadable.
        merged['signature_path'] = live_path
        merged['has_signature'] = True
        if not merged.get('name') and live.get('name'):
            merged['name'] = live['name']
        if not merged.get('title') and live.get('title'):
            merged['title'] = live['title']
        if not merged.get('qualifications') and live.get('qualifications'):
            merged['qualifications'] = live['qualifications']
        if not merged.get('license_number') and live.get('license_number'):
            merged['license_number'] = live['license_number']
        return merged

    if not auth and live:
        return live
    if path:
        auth['has_signature'] = False
    return auth


def apply_format_and_signature(snapshot: dict, *, centre, signer=None, kind='lab') -> dict:
    """Mutate/return snapshot with frozen format + authenticator signature."""
    data = dict(snapshot or {})
    data['format'] = format_snapshot(centre)
    data['report_kind'] = kind
    if signer is not None:
        data['authenticator'] = signature_snapshot(signer)
    return data
