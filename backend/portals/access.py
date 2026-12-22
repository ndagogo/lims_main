"""Patient portal passwords.

The UHID is the sign-in name. The password is generated when the patient is
registered, sent to the patient's phone and email, and stored only as a salted
hash. Staff do not see it and it is not printed. A lost password is replaced.
"""
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.core.cache import cache
from django.utils import timezone

from patients.registration import normalize_phone_digits

ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
CODE_MINUTES = 10
CODE_ATTEMPTS = 5
PUBLIC_BODY = 'Registration and portal sign-in details were sent. The password or code is not kept in this log.'
SLIP_KEY = 'portal_password_slip'
RESET_PATIENT = 'portal_reset_patient'
RESET_CODE = 'portal_reset_code'
RESET_PENDING = 'portal_reset_pending'
CHOOSE_KEY = 'portal_password_choose'
LOOKUP_MESSAGE = 'If those details match a record, a verification code is on its way to the mobile or email already on file.'
LOGIN_MESSAGE = 'The UHID or password is not correct.'
CODE_MESSAGE = 'That code is not correct or it has expired.'

_DUMMY_HASH = make_password('portal-password-timing-pad')


def generate_portal_password():
    """12 characters in three groups, without look-alike 0/O and 1/I."""
    raw = ''.join(secrets.choice(ALPHABET) for _ in range(12))
    return f'{raw[:4]}-{raw[4:8]}-{raw[8:]}'


def normalize_portal_password(value):
    return re.sub(r'[^A-Za-z0-9]', '', value or '').upper()


def end_portal_sessions(patient):
    """Close every patient portal sign-in. A password change must not leave the old one alive."""
    from portals.models import PortalAccessToken
    PortalAccessToken.objects.filter(patient=patient, portal='PATIENT', is_active=True).update(is_active=False)


def issue_portal_password(patient):
    """Replace any current password and return the new one in grouped form."""
    display = generate_portal_password()
    patient.portal_password = make_password(normalize_portal_password(display))
    patient.portal_password_must_change = True
    patient.save(update_fields=['portal_password', 'portal_password_must_change', 'updated_at'])
    end_portal_sessions(patient)
    return display


def set_chosen_portal_password(patient, raw):
    """Store a password the patient chose. The desk copy is no longer accepted as final."""
    patient.portal_password = make_password(raw)
    patient.portal_password_must_change = False
    patient.save(update_fields=['portal_password', 'portal_password_must_change', 'updated_at'])
    end_portal_sessions(patient)


def password_matches(patient, raw):
    """Check a password. A missing patient still does a hash compare.

    A centre-issued password is stored in normalized form, so hyphens and letter
    case do not matter. A password the patient chose is stored exactly.
    """
    raw = raw or ''
    if patient is not None and patient.portal_password:
        if check_password(raw, patient.portal_password):
            return True
        normalized = normalize_portal_password(raw)
        if normalized and normalized != raw:
            return check_password(normalized, patient.portal_password)
        return False
    check_password(normalize_portal_password(raw) or 'missing', _DUMMY_HASH)
    return False


def validate_chosen_portal_password(patient, password, confirm):
    """Rules for a password the patient types. The centre-issued one is already random."""
    from django.contrib.auth.password_validation import CommonPasswordValidator
    from django.core.exceptions import ValidationError

    errors = []
    password = password or ''
    if password != (confirm or ''):
        errors.append('Enter the same password in both fields.')
    if len(password) < 10:
        errors.append('Use at least 10 characters.')
    if len(password) > 128:
        errors.append('Use at most 128 characters.')
    if not errors or len(password) >= 10:
        try:
            CommonPasswordValidator().validate(password)
        except ValidationError as exc:
            errors.extend(exc.messages)
    folded = password.casefold()
    uhid = (patient.uhid or '').casefold()
    if uhid and uhid in folded:
        errors.append('Do not include the UHID.')
    phone = normalize_phone_digits(patient.phone_number or '')
    if len(phone) >= 6 and phone in re.sub(r'\D', '', password):
        errors.append('Do not include the mobile number.')
    dob = patient.date_of_birth
    if dob is not None:
        patterns = (
            dob.strftime('%Y%m%d'), dob.strftime('%d%m%Y'), dob.strftime('%Y-%m-%d'),
            dob.strftime('%d-%m-%Y'), dob.strftime('%d/%m/%Y'),
        )
        if any(pattern and pattern in password for pattern in patterns):
            errors.append('Do not include the date of birth.')
    return errors


def too_many_attempts(bucket, limit, window):
    key = f'portal-auth:{bucket}'
    if cache.add(key, 1, window):
        return False
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, window)
        return False
    return count > limit


def stash_slip(request, patient, password, *, title):
    request.session[SLIP_KEY] = {
        'uhid': patient.uhid,
        'name': f'{patient.first_name} {patient.last_name}'.strip(),
        'password': password,
        'title': title,
    }


def pop_slip(request):
    slip = request.session.pop(SLIP_KEY, None)
    if slip is not None:
        request.session.modified = True
    return slip


def staff_can_issue_portal_password(user, patient):
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    from core.access import allowed_workspaces, can_modify_patient_data
    visible = patient.visits.filter(
        centre__is_active=True,
        centre__user_access__user=user,
        centre__user_access__can_view=True,
    )
    if not visible.exists():
        return False
    if can_modify_patient_data(user):
        return True
    if 'registration' not in allowed_workspaces(user):
        return False
    return patient.visits.filter(
        centre__is_active=True,
        centre__user_access__user=user,
        centre__user_access__can_register=True,
    ).exists()


def delivery_centre(patient):
    visit = patient.visits.select_related('centre').order_by('-created_at').first()
    if visit is None:
        return None, None
    return visit.centre, visit


def sms_recipient(patient):
    digits = normalize_phone_digits(patient.phone_number or '')
    if len(digits) != 10:
        return ''
    code = (patient.phone_country_code or '+234').strip()
    return f'{code}{digits}'


def mask_phone(value):
    digits = re.sub(r'\D', '', value or '')
    if len(digits) < 4:
        return 'mobile'
    return f'••••{digits[-4:]}'


def mask_email(value):
    name, _, domain = (value or '').strip().partition('@')
    if not domain:
        return 'email'
    return f'{name[:1]}***@{domain}'


def password_message(patient, display, visit=None):
    from core.organization import organization_short_name
    centre = ''
    visit_id = ''
    if visit is not None and getattr(visit, 'centre_id', None):
        centre = visit.centre.name
        visit_id = visit.visit_id
    place = centre or organization_short_name()
    visit_line = f' Visit {visit_id} is registered at {place}.' if visit_id else ''
    return (
        f'Hi {patient.first_name}, your portal sign-in name is {patient.uhid}.{visit_line} '
        f'Password: {display}. Keep it private. Choose your own at first sign-in. '
        f'{place} cannot look it up again.'
    )


def delivery_summary(notes):
    labels = {'SMS': 'SMS', 'WHATSAPP': 'WhatsApp', 'EMAIL': 'email'}
    sent = [labels.get(note.channel, note.channel) for note in notes if note is not None and note.status == 'SENT']
    failed = [labels.get(note.channel, note.channel) for note in notes if note is not None and note.status != 'SENT']
    parts = []
    if sent:
        parts.append('Sent by ' + ', '.join(sent) + '.')
    if failed:
        parts.append('Not accepted yet: ' + ', '.join(failed) + '.')
    if not notes:
        parts.append('No phone or email was on file, so nothing was sent.')
    return ' '.join(parts)


def code_message(code):
    from core.organization import organization_short_name
    return (
        f'{organization_short_name()}: portal code {code}. '
        f'It expires in {CODE_MINUTES} minutes and is not your password.'
    )


def deliver_secret(*, centre, visit, channel, recipient, body, subject, user=None):
    """Hand a secret to the provider and keep only a redacted row in the outbox."""
    from communications.models import NotificationOutbox
    from communications.services import _handoff

    note = NotificationOutbox.objects.create(
        centre=centre, visit=visit, channel=channel, recipient=str(recipient).strip()[:255],
        subject=(subject or '')[:200], body=PUBLIC_BODY, created_by=user, status='SENDING',
    )
    note.body = body
    try:
        provider_id = _handoff(note)
    except Exception as exc:
        note.body = PUBLIC_BODY
        note.status = 'FAILED'
        note.last_error = type(exc).__name__[:200]
        note.save(update_fields=['status', 'last_error', 'updated_at'])
        return note
    note.body = PUBLIC_BODY
    note.status = 'SENT'
    note.provider_message_id = str(provider_id)[:200]
    note.sent_at = timezone.now()
    note.last_error = ''
    note.save(update_fields=['status', 'provider_message_id', 'sent_at', 'last_error', 'updated_at'])
    return note


def send_portal_password(patient, visit, display, *, user=None):
    """Send the sign-in secret by SMS, WhatsApp, and email. It is not shown to staff."""
    from communications.messaging import patient_recipient

    centre = getattr(visit, 'centre', None)
    if centre is None:
        centre, visit = delivery_centre(patient)
    if centre is None:
        return []
    body = password_message(patient, display, visit)
    subject = 'Registration confirmed' if visit is not None else 'Portal sign-in'
    notes = []
    phone = patient_recipient(patient, 'SMS')
    for channel in ('SMS', 'WHATSAPP'):
        if not phone:
            continue
        notes.append(deliver_secret(
            centre=centre, visit=visit, channel=channel, recipient=phone, body=body,
            subject=subject, user=user,
        ))
    email = patient_recipient(patient, 'EMAIL')
    if email:
        notes.append(deliver_secret(
            centre=centre, visit=visit, channel='EMAIL', recipient=email, body=body,
            subject=subject, user=user,
        ))
    return notes


def issue_reset_code(patient):
    from portals.models import PatientPortalCode

    code = f'{secrets.randbelow(1000000):06d}'
    now = timezone.now()
    PatientPortalCode.objects.filter(patient=patient, used_at__isnull=True).update(used_at=now)
    row = PatientPortalCode.objects.create(
        patient=patient,
        code_hash=make_password(code),
        expires_at=now + timedelta(minutes=CODE_MINUTES),
    )
    return row, code


def send_reset_code(patient, code, *, user=None):
    centre, visit = delivery_centre(patient)
    if centre is None:
        return False, []
    body = code_message(code)
    masks = []
    sent = False
    phone = sms_recipient(patient)
    if phone:
        note = deliver_secret(
            centre=centre, visit=visit, channel='SMS', recipient=phone, body=body,
            subject='Portal code', user=user,
        )
        masks.append(mask_phone(phone))
        sent = sent or note.status == 'SENT'
    email = (patient.email or '').strip()
    if email:
        note = deliver_secret(
            centre=centre, visit=visit, channel='EMAIL', recipient=email, body=body,
            subject='Portal code', user=user,
        )
        masks.append(mask_email(email))
        sent = sent or note.status == 'SENT'
    return sent, masks


def code_is_open(row):
    return row.used_at is None and row.expires_at >= timezone.now() and row.attempts < CODE_ATTEMPTS


def code_matches(row, raw):
    digits = re.sub(r'\D', '', raw or '')
    if len(digits) != 6:
        return False
    return check_password(digits, row.code_hash)


def open_patient_session(request, patient):
    from portals.models import PortalAccessToken
    token = PortalAccessToken.issue('PATIENT', patient=patient, hours=2)
    request.session['portal_token'] = token.token
    return token


def audit_portal(request, action, patient=None, **detail):
    """Record a portal sign-in or reset. The password and the code are never included."""
    from core.audit import record_audit
    safe = {key: value for key, value in detail.items() if key not in ('password', 'code')}
    record_audit(
        request=request,
        actor=None,
        action=action,
        object_type='Patient',
        object_id=str(patient.pk) if patient is not None else '',
        patient_ref=(patient.uhid if patient is not None else safe.get('uhid') or '')[:80],
        category='AUTH',
        detail=safe,
    )


def notify_password_changed(patient):
    """Tell the patient the password changed, without repeating the password."""
    centre, visit = delivery_centre(patient)
    if centre is None:
        return
    from communications.services import queue_message
    from core.organization import organization_short_name
    body = (
        f'{organization_short_name()}: the patient portal password was changed. '
        'If this was not you, contact the centre.'
    )
    stamp = timezone.now().strftime('%Y%m%d%H%M%S')
    try:
        phone = sms_recipient(patient)
        if phone:
            queue_message(
                centre=centre, visit=visit, channel='SMS', recipient=phone, body=body,
                subject='Portal password changed', idempotency_key=f'portal-pw-changed:{patient.pk}:{stamp}:sms',
            )
        email = (patient.email or '').strip()
        if email:
            queue_message(
                centre=centre, visit=visit, channel='EMAIL', recipient=email, body=body,
                subject='Portal password changed', idempotency_key=f'portal-pw-changed:{patient.pk}:{stamp}:email',
            )
    except Exception:
        import logging
        logging.getLogger(__name__).exception('Portal password-change notice failed')
