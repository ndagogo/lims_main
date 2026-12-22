"""Portal password reset. Sign-in secrets are sent to the patient and are not printed."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_http_methods

from core.models import AuditEvent
from patients.models import Patient
from patients.registration import normalize_phone_digits, patient_is_minor
from portals.access import (
    CHOOSE_KEY, CODE_ATTEMPTS, CODE_MESSAGE, LOGIN_MESSAGE,
    RESET_CODE, RESET_PATIENT, RESET_PENDING,
    audit_portal, code_is_open, code_matches, issue_portal_password, issue_reset_code,
    notify_password_changed, open_patient_session, password_matches, pop_slip,
    send_portal_password, send_reset_code, set_chosen_portal_password,
    delivery_summary, staff_can_issue_portal_password, too_many_attempts,
    validate_chosen_portal_password,
)
from portals.models import PatientPortalCode


def _no_store(response):
    response['Cache-Control'] = 'no-store'
    return response


def _client_ip(request):
    return request.META.get('REMOTE_ADDR') or 'unknown'


def _reset_blocked(request, uhid):
    ip = _client_ip(request)
    ident = (uhid or '').strip().upper()[:32] or 'blank'
    return (
        too_many_attempts(f'reset:ip:{ip}', 20, 3600)
        or too_many_attempts(f'reset:id:{ident}', 5, 3600)
    )


@require_http_methods(['GET', 'POST'])
def patient_reset(request):
    """UHID and date of birth find a record. They never reveal whether one was found."""
    error = ''
    if request.method == 'POST':
        uhid = (request.POST.get('uhid') or '').strip()
        if _reset_blocked(request, uhid):
            error = 'Too many attempts. Wait a while and try again, or ask the centre to print a password.'
            audit_portal(request, 'PATIENT_PORTAL_RESET_REQUESTED', uhid=uhid[:32], result='throttled')
        else:
            _start_reset(request, uhid)
            return redirect('portal-patient-reset-code')
    return _no_store(render(request, 'portals/patient_reset.html', {'error': error}))


def _identity_ok(patient, post):
    if patient is None:
        password_matches(None, 'timing')
        return False
    if not patient_is_minor(patient.date_of_birth):
        return True
    registered = normalize_phone_digits(patient.guardian_phone)
    supplied = normalize_phone_digits(post.get('guardian_phone') or '')
    return bool(registered) and supplied == registered


def _start_reset(request, uhid):
    dob = parse_date(request.POST.get('date_of_birth') or '')
    patient = Patient.objects.filter(uhid__iexact=uhid, date_of_birth=dob).first() if uhid and dob else None
    sent = False
    if _identity_ok(patient, request.POST):
        row, code = issue_reset_code(patient)
        sent, _masks = send_reset_code(patient, code)
        if sent:
            request.session[RESET_PATIENT] = str(patient.pk)
            request.session[RESET_CODE] = str(row.pk)
        else:
            row.used_at = row.expires_at
            row.save(update_fields=['used_at', 'updated_at'])
            request.session.pop(RESET_PATIENT, None)
            request.session.pop(RESET_CODE, None)
    else:
        request.session.pop(RESET_PATIENT, None)
        request.session.pop(RESET_CODE, None)
    request.session[RESET_PENDING] = '1'
    audit_portal(
        request, 'PATIENT_PORTAL_RESET_REQUESTED', patient=patient if sent else None,
        uhid=(patient.uhid if patient is not None else uhid)[:32], result='sent' if sent else 'unsent',
    )


@require_http_methods(['GET', 'POST'])
def patient_reset_code(request):
    if request.session.get(RESET_PENDING) != '1':
        return redirect('portal-patient-reset')
    error = ''
    if request.method == 'POST':
        if too_many_attempts(f'reset-code:ip:{_client_ip(request)}', 10, 3600):
            error = 'Too many attempts. Wait a while and try again, or ask the centre to print a password.'
        else:
            error = _accept_code(request)
            if error is None:
                return redirect('portal-patient-reset-choose')
    return _no_store(render(request, 'portals/patient_reset_code.html', {'error': error}))


def _accept_code(request):
    patient_id = request.session.get(RESET_PATIENT)
    code_id = request.session.get(RESET_CODE)
    if not patient_id or not code_id:
        return CODE_MESSAGE
    with transaction.atomic():
        row = (
            PatientPortalCode.objects.select_for_update()
            .filter(pk=code_id, patient_id=patient_id)
            .first()
        )
        if row is None or not code_is_open(row):
            return CODE_MESSAGE
        if not code_matches(row, request.POST.get('code')):
            row.attempts += 1
            if row.attempts >= CODE_ATTEMPTS:
                row.used_at = row.expires_at
            row.save(update_fields=['attempts', 'used_at', 'updated_at'])
            return CODE_MESSAGE
        row.used_at = row.expires_at
        row.save(update_fields=['used_at', 'updated_at'])
        patient = row.patient
    _clear_reset(request)
    request.session[CHOOSE_KEY] = str(patient.pk)
    return None


def _clear_reset(request):
    for key in (RESET_PATIENT, RESET_CODE, RESET_PENDING):
        request.session.pop(key, None)


@require_http_methods(['GET', 'POST'])
def patient_reset_choose(request):
    """After the code, the patient chooses the password. Nothing is generated or texted."""
    patient = _patient_from_choose(request)
    if patient is None:
        return redirect('portal-patient-reset')
    errors = []
    if request.method == 'POST':
        password = request.POST.get('password') or ''
        errors = validate_chosen_portal_password(patient, password, request.POST.get('confirm') or '')
        if not errors:
            set_chosen_portal_password(patient, password)
            request.session.pop(CHOOSE_KEY, None)
            open_patient_session(request, patient)
            audit_portal(request, 'PATIENT_PORTAL_RESET_COMPLETED', patient=patient)
            notify_password_changed(patient)
            return redirect('portal-patient-home')
    return _no_store(render(request, 'portals/patient_choose_password.html', {
        'errors': errors,
        'intro': 'Choose the password you will use from now on. It replaces anything printed or sent earlier.',
    }))


def _patient_from_choose(request):
    patient_id = request.session.get(CHOOSE_KEY)
    if not patient_id:
        return None
    return Patient.objects.filter(pk=patient_id).first()


@require_http_methods(['GET', 'POST'])
def patient_password_change(request):
    """The centre-issued password opens this page only. Results stay closed until it is replaced."""
    from portals.models import PortalAccessToken
    raw = request.session.get('portal_token') or ''
    token = PortalAccessToken.objects.filter(token=raw, portal='PATIENT', is_active=True).select_related('patient').first()
    patient = token.patient if token and token.is_valid() and token.patient_id else None
    if patient is None:
        return redirect('portal-patient-login')
    if not patient.portal_password_must_change:
        return redirect('portal-patient-home')
    errors = []
    if request.method == 'POST':
        password = request.POST.get('password') or ''
        errors = validate_chosen_portal_password(patient, password, request.POST.get('confirm') or '')
        if not errors:
            set_chosen_portal_password(patient, password)
            open_patient_session(request, patient)
            audit_portal(request, 'PATIENT_PORTAL_PASSWORD_CHANGED', patient=patient)
            notify_password_changed(patient)
            return redirect('portal-patient-home')
    return _no_store(render(request, 'portals/patient_choose_password.html', {
        'errors': errors,
        'intro': 'The password from the centre is temporary. Choose your own before opening results.',
    }))


@require_http_methods(['GET'])
def patient_reset_issued(request):
    return _no_store(render(request, 'portals/patient_password_issued.html', {'slip': pop_slip(request)}))


@login_required
@require_http_methods(['GET', 'POST'])
def patient_portal_password(request, patient_id):
    patient = Patient.objects.filter(pk=patient_id).first()
    if patient is None or not staff_can_issue_portal_password(request.user, patient):
        messages.error(request, 'You cannot issue a portal password for that patient.')
        return redirect('patient-registration')
    if request.method == 'POST':
        display = issue_portal_password(patient)
        AuditEvent.objects.create(
            actor=request.user, action='PATIENT_PORTAL_PASSWORD_ISSUED',
            object_type='Patient', object_id=str(patient.pk),
            path=request.path, method=request.method, category='AUTH',
            patient_ref=patient.uhid, detail={'uhid': patient.uhid},
        )
        notes = send_portal_password(patient, None, display, user=request.user)
        messages.success(
            request,
            f'A new portal sign-in was sent to {patient.first_name}. It is not shown here. {delivery_summary(notes)}',
        )
        return redirect('patient-registration')
    return render(request, 'patients/portal_password.html', {
        'patient': patient,
        'has_password': bool(patient.portal_password),
    })


@login_required
@require_http_methods(['GET'])
def patient_portal_password_slip(request):
    pop_slip(request)
    return _no_store(render(request, 'patients/portal_password_slip.html', {'slip': None}))


def login_failure(request, uhid, raw):
    """Return an error string, or the patient when the password is accepted."""
    ip = _client_ip(request)
    ident = (uhid or '').strip().upper()[:32] or 'blank'
    if too_many_attempts(f'login:ip:{ip}', 20, 3600) or too_many_attempts(f'login:id:{ident}', 8, 900):
        password_matches(None, raw)
        audit_portal(request, 'PATIENT_PORTAL_LOGIN_FAILED', uhid=ident, result='throttled')
        return 'Too many attempts. Wait a few minutes and try again.'
    patient = Patient.objects.filter(uhid__iexact=uhid).first() if uhid else None
    if password_matches(patient, raw):
        audit_portal(request, 'PATIENT_PORTAL_LOGIN', patient=patient, result='accepted')
        return patient
    audit_portal(
        request, 'PATIENT_PORTAL_LOGIN_FAILED',
        patient=patient, uhid=ident, result='failed',
    )
    return LOGIN_MESSAGE
