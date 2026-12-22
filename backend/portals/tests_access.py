"""Patient portal passwords: issue once, sign in, and reset without revealing the secret early."""
import re
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from communications.models import AppNotification, NotificationOutbox
from core.models import AuditEvent, Centre, UserCentreAccess
from laboratory.models import ServiceGroup, Tariff, Test, TestPrice
from patients.models import Patient, Visit
from portals.access import (
    ALPHABET, generate_portal_password, normalize_portal_password, too_many_attempts,
)
from portals.models import PatientPortalCode

HASHERS = {'PASSWORD_HASHERS': ['django.contrib.auth.hashers.MD5PasswordHasher']}


class Sent:
    status = 'SENT'


class Failed:
    status = 'FAILED'


def _password_in(body):
    match = re.search(r'Password: ([A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4})', body or '')
    return match.group(1) if match else ''


@override_settings(**HASHERS)
class PortalPasswordTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.centre = Centre.objects.create(code='PWD', name='Password Centre')
        self.adult = Patient.objects.create(
            first_name='Ada', last_name='Okeke', phone_number='8012223333',
            date_of_birth=date(1990, 4, 4), email='ada.portal@example.test', notify_sms=True, notify_email=True,
        )
        self.visit = Visit.objects.create(patient=self.adult, centre=self.centre)
        self.minor = Patient.objects.create(
            first_name='Junior', last_name='Okeke', phone_number='8012224444',
            date_of_birth=date(2016, 6, 1),
            guardian_name='Ada Okeke', guardian_relationship='Mother', guardian_phone='8099999999',
            notify_sms=True,
        )
        Visit.objects.create(patient=self.minor, centre=self.centre)

    def test_generated_password_is_grouped_and_checked_without_the_hyphens(self):
        from portals.access import issue_portal_password
        for _ in range(20):
            display = generate_portal_password()
            raw = normalize_portal_password(display)
            self.assertEqual(len(raw), 12)
            self.assertTrue(set(raw).issubset(set(ALPHABET)))
            self.assertNotRegex(raw, r'[01OI]')
        display = issue_portal_password(self.adult)
        self.adult.refresh_from_db()
        self.assertNotEqual(self.adult.portal_password, display)
        self.assertNotIn(display, self.adult.portal_password)
        self.assertTrue(check_password(normalize_portal_password(display), self.adult.portal_password))
        self.assertTrue(check_password(normalize_portal_password(display.lower()), self.adult.portal_password))

    def test_login_accepts_the_password_and_rejects_the_old_date_of_birth_form(self):
        from portals.access import issue_portal_password
        display = issue_portal_password(self.adult)
        dob = self.client.post('/portals/patient/login/', {
            'uhid': self.adult.uhid, 'date_of_birth': '1990-04-04',
        })
        self.assertContains(dob, 'Enter the patient UHID and password.')
        self.assertNotIn('portal_token', self.client.session)
        wrong = self.client.post('/portals/patient/login/', {'uhid': self.adult.uhid, 'password': 'not-the-password'})
        unknown = self.client.post('/portals/patient/login/', {'uhid': 'NO-SUCH-UHID', 'password': 'not-the-password'})
        self.assertContains(wrong, 'The UHID or password is not correct.')
        self.assertContains(unknown, 'The UHID or password is not correct.')
        fresh = Patient.objects.create(
            first_name='New', last_name='Person', phone_number='8012225555', date_of_birth=date(1992, 1, 1),
        )
        empty = self.client.post('/portals/patient/login/', {'uhid': fresh.uhid, 'password': display})
        self.assertContains(empty, 'The UHID or password is not correct.')
        self.assertNotContains(empty, 'does not have a portal password')
        self.assertNotContains(wrong, 'does not have a portal password')
        self.assertNotContains(unknown, 'does not have a portal password')
        failed = AuditEvent.objects.filter(action='PATIENT_PORTAL_LOGIN_FAILED')
        self.assertTrue(failed.exists())
        self.assertNotIn(display, str(failed.first().detail))
        compact = self.client.post('/portals/patient/login/', {
            'uhid': self.adult.uhid, 'password': display.replace('-', '').lower(),
        })
        self.assertEqual(compact.status_code, 302)
        self.assertIn('/portals/patient/password/', compact['Location'])
        self.assertIn('portal_token', self.client.session)
        blocked = self.client.get('/portals/patient/')
        self.assertEqual(blocked.status_code, 302)
        self.assertIn('/portals/patient/password/', blocked['Location'])
        self.assertTrue(AuditEvent.objects.filter(action='PATIENT_PORTAL_LOGIN', patient_ref=self.adult.uhid).exists())
        chosen = 'River-Stone-4821'
        saved = self.client.post('/portals/patient/password/', {'password': chosen, 'confirm': chosen})
        self.assertEqual(saved.status_code, 302)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, self.adult.uhid)
        self.adult.refresh_from_db()
        self.assertFalse(self.adult.portal_password_must_change)
        self.assertTrue(AuditEvent.objects.filter(action='PATIENT_PORTAL_PASSWORD_CHANGED', patient_ref=self.adult.uhid).exists())

    def test_reset_code_lets_the_patient_choose_a_password_and_ends_old_sessions(self):
        from portals.models import PortalAccessToken
        old = PortalAccessToken.issue('PATIENT', patient=self.adult, hours=2)
        bodies = []

        def capture(**kwargs):
            bodies.append(kwargs['body'])
            return Sent()

        with patch('portals.access.deliver_secret', side_effect=capture):
            started = self.client.post('/portals/patient/reset/', {
                'uhid': self.adult.uhid, 'date_of_birth': '1990-04-04',
            })
            self.assertEqual(started.status_code, 302)
            code = re.search(r'\b(\d{6})\b', bodies[0]).group(1)
            accepted = self.client.post('/portals/patient/reset/code/', {'code': code})
        self.assertEqual(accepted.status_code, 302)
        self.assertIn('/portals/patient/reset/choose/', accepted['Location'])
        weak = self.client.post('/portals/patient/reset/choose/', {'password': 'password123', 'confirm': 'password123'})
        self.assertContains(weak, 'too common')
        chosen = 'River-Stone-4821'
        saved = self.client.post('/portals/patient/reset/choose/', {'password': chosen, 'confirm': chosen})
        self.assertEqual(saved.status_code, 302)
        self.assertIn('/portals/patient/', saved['Location'])
        self.adult.refresh_from_db()
        old.refresh_from_db()
        self.assertFalse(self.adult.portal_password_must_change)
        self.assertTrue(check_password(chosen, self.adult.portal_password))
        self.assertFalse(old.is_active)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, self.adult.uhid)
        for note in NotificationOutbox.objects.all():
            self.assertNotIn(chosen, note.body)
            self.assertNotIn(code, note.body)
        self.assertTrue(AuditEvent.objects.filter(action='PATIENT_PORTAL_RESET_COMPLETED', patient_ref=self.adult.uhid).exists())
        self.assertNotIn(chosen, str(AuditEvent.objects.get(action='PATIENT_PORTAL_RESET_COMPLETED').detail))

    def test_a_failed_lookup_looks_the_same_as_a_match(self):
        mismatch = self.client.post('/portals/patient/reset/', {
            'uhid': self.adult.uhid, 'date_of_birth': '1999-01-01',
        })
        other = Client()
        with patch('portals.access.deliver_secret', return_value=Sent()):
            matched = other.post('/portals/patient/reset/', {
                'uhid': self.adult.uhid, 'date_of_birth': '1990-04-04',
            })
        self.assertEqual(mismatch.status_code, 302)
        self.assertEqual(matched.status_code, 302)
        self.assertEqual(mismatch['Location'], matched['Location'])
        missed_page = self.client.get(mismatch['Location'])
        matched_page = other.get(matched['Location'])
        self.assertContains(missed_page, 'If the details matched')
        self.assertContains(matched_page, 'If the details matched')
        self.assertNotContains(missed_page, 'do not match')
        self.assertNotContains(matched_page, 'do not match')
        self.assertNotContains(missed_page, self.adult.uhid)
        self.assertNotContains(matched_page, self.adult.uhid)
        self.assertFalse(PatientPortalCode.objects.filter(used_at__isnull=True).exclude(patient=self.adult).exists())
        self.assertTrue(PatientPortalCode.objects.filter(patient=self.adult, used_at__isnull=True).exists())

    def test_minor_reset_needs_the_guardian_phone(self):
        missing = self.client.post('/portals/patient/reset/', {
            'uhid': self.minor.uhid, 'date_of_birth': '2016-06-01',
        })
        self.assertEqual(missing.status_code, 302)
        self.assertContains(self.client.get(missing['Location']), 'If the details matched')
        self.assertFalse(PatientPortalCode.objects.filter(patient=self.minor, used_at__isnull=True).exists())
        wrong = Client()
        wrong_post = wrong.post('/portals/patient/reset/', {
            'uhid': self.minor.uhid, 'date_of_birth': '2016-06-01', 'guardian_phone': '8000000000',
        })
        self.assertEqual(wrong_post['Location'], missing['Location'])
        self.assertFalse(PatientPortalCode.objects.filter(patient=self.minor, used_at__isnull=True).exists())
        self.minor.guardian_phone = ''
        self.minor.save(update_fields=['guardian_phone', 'updated_at'])
        blocked = Client()
        blocked.post('/portals/patient/reset/', {
            'uhid': self.minor.uhid, 'date_of_birth': '2016-06-01', 'guardian_phone': '8099999999',
        })
        self.assertFalse(PatientPortalCode.objects.filter(patient=self.minor, used_at__isnull=True).exists())

    def test_a_failed_or_unreachable_send_does_not_leave_a_usable_code(self):
        orphan = Patient.objects.create(
            first_name='No', last_name='Visit', phone_number='8012226666', date_of_birth=date(1985, 5, 5),
        )
        nowhere = self.client.post('/portals/patient/reset/', {
            'uhid': orphan.uhid, 'date_of_birth': '1985-05-05',
        })
        self.assertEqual(nowhere.status_code, 302)
        self.assertContains(self.client.get(nowhere['Location']), 'If the details matched')
        self.assertNotContains(self.client.get(nowhere['Location']), 'could not send')
        self.assertFalse(PatientPortalCode.objects.filter(patient=orphan, used_at__isnull=True).exists())

        with patch('portals.access.deliver_secret', return_value=Failed()):
            failed = Client().post('/portals/patient/reset/', {
                'uhid': self.adult.uhid, 'date_of_birth': '1990-04-04',
            })
        self.assertEqual(failed.status_code, 302)
        self.assertFalse(PatientPortalCode.objects.filter(patient=self.adult, used_at__isnull=True).exists())

    def test_five_wrong_codes_retire_the_reset(self):
        bodies = []

        def capture(**kwargs):
            bodies.append(kwargs['body'])
            return Sent()

        with patch('portals.access.deliver_secret', side_effect=capture):
            self.client.post('/portals/patient/reset/', {
                'uhid': self.adult.uhid, 'date_of_birth': '1990-04-04',
            })
            code = re.search(r'\b(\d{6})\b', bodies[0]).group(1)
            for _ in range(4):
                wrong = self.client.post('/portals/patient/reset/code/', {'code': '000000'})
                self.assertContains(wrong, 'not correct')
            locked = self.client.post('/portals/patient/reset/code/', {'code': '000000'})
            self.assertContains(locked, 'not correct')
            reused = self.client.post('/portals/patient/reset/code/', {'code': code})
        self.assertContains(reused, 'not correct')
        self.assertFalse(self.adult.portal_password)

    def test_secret_delivery_keeps_the_outbox_redacted(self):
        from portals.access import deliver_secret
        seen = {}

        def handoff(note):
            seen['body'] = note.body
            return 'log:1'

        with patch('communications.services._handoff', side_effect=handoff):
            deliver_secret(
                centre=self.centre, visit=self.visit, channel='SMS', recipient='+2348012223333',
                body='password K7MQ-P4XR-8C2N', subject='Portal password',
            )
        self.assertIn('K7MQ-P4XR-8C2N', seen['body'])
        stored = NotificationOutbox.objects.get()
        self.assertNotIn('K7MQ-P4XR-8C2N', stored.body)
        self.assertIn('not kept in this log', stored.body)

    def test_attempts_are_rate_limited(self):
        cache.clear()
        for _ in range(8):
            self.assertFalse(too_many_attempts('login:id:SAMPLE', 8, 900))
        self.assertTrue(too_many_attempts('login:id:SAMPLE', 8, 900))

    def test_registration_sends_the_password_and_does_not_show_or_print_it(self):
        User = get_user_model()
        staff = User.objects.create_superuser(username='reg.admin', email='reg.admin@example.test', password='A-long-unique-password-2026!')
        group = ServiceGroup.objects.create(name='Haematology', code='9')
        priced = Test.objects.create(code='CBC-PWD', name='Complete Blood Count', service_group=group)
        tariff = Tariff.objects.create(name='Standard')
        TestPrice.objects.create(tariff=tariff, test=priced, price=Decimal('1000.00'))
        screen = Client()
        screen.force_login(staff)
        seen = []

        def handoff(note):
            seen.append((note.channel, note.body))
            return 'log:1'

        with patch('communications.services._handoff', side_effect=handoff):
            registered = screen.post('/patients/register/', {
                'action': 'register', 'centre': str(self.centre.pk), 'first_name': 'Mark', 'last_name': 'Okeke',
                'phone_number': '8017776666', 'email': 'mark.okeke@example.test', 'date_of_birth': '1991-03-03',
                'referral_source': 'SELF', 'notify_sms': '1', 'tariff': str(tariff.pk), 'lab_tests': str(priced.pk),
            })
        self.assertEqual(registered.status_code, 302)
        self.assertIn('/patients/register/', registered['Location'])
        self.assertNotIn('portal-password', registered['Location'])
        passwords = {channel: _password_in(body) for channel, body in seen if _password_in(body)}
        self.assertEqual(set(passwords), {'SMS', 'WHATSAPP', 'EMAIL'})
        password = passwords['SMS']
        self.assertTrue(all(value == password for value in passwords.values()))
        page = screen.get(registered['Location'])
        self.assertNotContains(page, password)
        self.assertNotContains(page, 'Print')
        patient = Patient.objects.get(last_name='Okeke', first_name='Mark')
        self.assertTrue(check_password(normalize_portal_password(password), patient.portal_password))
        again = screen.get('/patients/portal-password/')
        self.assertNotContains(again, password)
        self.assertContains(again, 'not shown')
        for note in list(NotificationOutbox.objects.all()) + list(AppNotification.objects.all()):
            self.assertNotIn(password, f'{getattr(note, "title", "")} {note.body}')
        for event in AuditEvent.objects.filter(patient_ref=patient.uhid):
            self.assertNotIn(password, str(event.detail))
            self.assertNotIn(password, str(event.new_values))
        outsider = User.objects.create_user(username='outsider.pwd', email='outsider.pwd@example.test', password='A-long-unique-password-2026!')
        blocked = Client()
        blocked.force_login(outsider)
        denied = blocked.get(f'/patients/{patient.pk}/portal-password/')
        self.assertEqual(denied.status_code, 302)
        desk_user = User.objects.create_user(username='desk.pwd', email='desk.pwd@example.test', password='A-long-unique-password-2026!')
        desk_user.groups.add(Group.objects.get_or_create(name='Front Desk')[0])
        UserCentreAccess.objects.create(user=desk_user, centre=self.centre, can_view=True, can_register=True)
        desk = Client()
        desk.force_login(desk_user)
        confirm = desk.get(f'/patients/{patient.pk}/portal-password/')
        self.assertContains(confirm, 'replaces the password')
        self.assertNotContains(confirm, 'Print')
        replaced = []

        def handoff_replacement(note):
            replaced.append(note.body)
            return 'log:1'

        with patch('communications.services._handoff', side_effect=handoff_replacement):
            issued = desk.post(f'/patients/{patient.pk}/portal-password/')
        self.assertEqual(issued.status_code, 302)
        self.assertIn('/patients/register/', issued['Location'])
        replacement = next(_password_in(body) for body in replaced)
        self.assertNotEqual(replacement, password)
        audit = AuditEvent.objects.get(action='PATIENT_PORTAL_PASSWORD_ISSUED', object_id=str(patient.pk))
        self.assertNotIn(replacement, str(audit.detail))
        patient.refresh_from_db()
        self.assertTrue(patient.portal_password_must_change)
        self.assertTrue(check_password(normalize_portal_password(replacement), patient.portal_password))
        old_login = self.client.post('/portals/patient/login/', {'uhid': patient.uhid, 'password': password})
        self.assertContains(old_login, 'not correct')
