import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from communications.crypto import decrypt_secret, encrypt_secret
from communications.delivery import to_msisdn
from communications.models import MessagingGateway, NotificationOutbox
from communications.services import dispatch_one
from core.models import Centre
from patients.models import Patient, Visit


class _Response:
    def __init__(self, payload, status=200):
        self.status = status
        self._payload = payload

    def read(self):
        if isinstance(self._payload, bytes):
            return self._payload
        return json.dumps(self._payload).encode('utf-8')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class MsisdnTests(TestCase):
    def test_nigerian_numbers_gain_the_country_code(self):
        self.assertEqual(to_msisdn('+2348012345678'), '2348012345678')
        self.assertEqual(to_msisdn('08012345678'), '2348012345678')
        self.assertEqual(to_msisdn('8012345678'), '2348012345678')


class SecretStorageTests(TestCase):
    def test_round_trip_does_not_store_the_raw_secret(self):
        cipher = encrypt_secret('super-secret-key')
        self.assertNotIn('super-secret-key', cipher)
        self.assertEqual(decrypt_secret(cipher), 'super-secret-key')


class MultitexterDeliveryTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='Nowas')
        self.other = Centre.objects.create(code='ABJ', name='Abuja')
        self.patient = Patient.objects.create(
            first_name='Ada', last_name='Okeke', phone_number='8012345678',
            date_of_birth=date(1990, 1, 2),
        )
        self.visit = Visit.objects.create(patient=self.patient, centre=self.centre)

    def _gateway(self, **kwargs):
        defaults = dict(
            channel='SMS', provider='multitexter', is_enabled=True, auth_mode='api_key',
            api_key_cipher=encrypt_secret('org-key'), sender_name='HFDN',
        )
        defaults.update(kwargs)
        return MessagingGateway.objects.create(**defaults)

    def _note(self, centre=None):
        return NotificationOutbox.objects.create(
            centre=centre or self.centre, channel='SMS', recipient='+2348012345678',
            body='Visit ready', status='QUEUED',
        )

    def test_api_key_request_uses_the_official_endpoint_and_hides_the_key(self):
        self._gateway()
        captured = {}

        def fake_urlopen(request, timeout=20):
            captured['url'] = request.full_url
            captured['auth'] = request.get_header('Authorization')
            captured['body'] = json.loads(request.data.decode('utf-8'))
            return _Response({'status': 1, 'msgid': 'msg_1', 'balance': '42.00', 'msg': 'ok'})

        with patch('communications.delivery.urllib.request.urlopen', fake_urlopen):
            note = dispatch_one(self._note())
        self.assertEqual(note.status, 'SENT')
        self.assertEqual(note.provider_message_id, 'msg_1')
        self.assertEqual(captured['url'], 'https://app.multitexter.com/v2/app/sendsms')
        self.assertEqual(captured['auth'], 'Bearer org-key')
        self.assertEqual(captured['body']['recipients'], '2348012345678')
        self.assertEqual(captured['body']['sender_name'], 'HFDN')
        self.assertNotIn('password', captured['body'])
        self.assertNotIn('org-key', note.last_error)

    def test_centre_credentials_are_used_when_the_organisation_account_was_never_saved(self):
        from communications.delivery import open_gateway
        row = self._gateway(
            centre=self.centre, use_organisation_account=True, sender_name='DIGIMG',
            api_key_cipher=encrypt_secret('centre-key'),
        )
        resolved = open_gateway(row)
        self.assertEqual(resolved.api_key, 'centre-key')
        self.assertEqual(resolved.sender_name, 'DIGIMG')

    def test_centre_can_keep_its_sender_name_on_the_organisation_account(self):
        self._gateway()
        self._gateway(centre=self.centre, use_organisation_account=True, sender_name='NOWAS', api_key_cipher='')
        captured = {}

        def fake_urlopen(request, timeout=20):
            captured['body'] = json.loads(request.data.decode('utf-8'))
            captured['auth'] = request.get_header('Authorization')
            return _Response({'status': 1, 'msgid': 'msg_2', 'msg': 'ok'})

        with patch('communications.delivery.urllib.request.urlopen', fake_urlopen):
            note = dispatch_one(self._note())
        self.assertEqual(note.status, 'SENT')
        self.assertEqual(captured['body']['sender_name'], 'NOWAS')
        self.assertEqual(captured['auth'], 'Bearer org-key')

    def test_another_centre_still_uses_the_organisation_sender(self):
        self._gateway()
        self._gateway(centre=self.centre, use_organisation_account=True, sender_name='NOWAS', api_key_cipher='')
        captured = {}

        def fake_urlopen(request, timeout=20):
            captured['sender'] = json.loads(request.data.decode('utf-8'))['sender_name']
            return _Response({'status': 1, 'msgid': 'msg_3', 'msg': 'ok'})

        with patch('communications.delivery.urllib.request.urlopen', fake_urlopen):
            dispatch_one(self._note(self.other))
        self.assertEqual(captured['sender'], 'HFDN')

    def test_rejected_sms_stays_queued_with_a_safe_reason(self):
        self._gateway(auth_mode='password', username='ops@hfdn.test', password_cipher=encrypt_secret('pw'), api_key_cipher='')
        captured = {}

        def fake_urlopen(request, timeout=20):
            captured['url'] = request.full_url
            captured['body'] = json.loads(request.data.decode('utf-8'))
            return _Response({'status': -7, 'msg': 'Insufficient unit'})

        with patch('communications.delivery.urllib.request.urlopen', fake_urlopen):
            note = dispatch_one(self._note())
        self.assertEqual(note.status, 'QUEUED')
        self.assertIn('Insufficient', note.last_error)
        self.assertNotIn('pw', note.last_error)
        self.assertEqual(captured['url'], 'https://app.multitexter.com/v2/app/sms')
        self.assertEqual(captured['body']['email'], 'ops@hfdn.test')


class MessagingScreenTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='Nowas')
        User = get_user_model()
        self.user = User.objects.create_user(username='admin', password='pass', is_staff=True, is_superuser=True)
        self.client = Client()
        self.client.force_login(self.user)

    def test_admin_can_save_a_key_without_it_coming_back_on_screen(self):
        response = self.client.post('/platform/messaging/', {
            'action': 'save',
            'sms_provider': 'multitexter',
            'sms_auth_mode': 'api_key',
            'sms_enabled': 'on',
            'sms_username': 'ops@hfdn.test',
            'sms_api_key': 'live-key-should-not-render',
            'sms_sender_name': 'HFDN',
            'sms_force_dnd': 'on',
            'email_provider': 'smtp',
            'whatsapp_provider': 'whatsapp_cloud',
            'email_smtp_port': '587',
            'email_use_tls': 'on',
        })
        self.assertEqual(response.status_code, 302)
        row = MessagingGateway.objects.get(centre__isnull=True, channel='SMS')
        self.assertNotIn('live-key-should-not-render', row.api_key_cipher)
        self.assertEqual(decrypt_secret(row.api_key_cipher), 'live-key-should-not-render')
        page = self.client.get('/platform/messaging/')
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'live-key-should-not-render')
        self.assertContains(page, 'API key is saved')

    def test_blank_key_keeps_the_saved_one(self):
        self.client.post('/platform/messaging/', {
            'action': 'save',
            'sms_provider': 'multitexter',
            'sms_auth_mode': 'api_key',
            'sms_enabled': 'on',
            'sms_api_key': 'first-key',
            'sms_sender_name': 'HFDN',
            'email_provider': 'smtp',
            'whatsapp_provider': 'whatsapp_cloud',
            'email_smtp_port': '587',
        })
        self.client.post('/platform/messaging/', {
            'action': 'save',
            'sms_provider': 'multitexter',
            'sms_auth_mode': 'api_key',
            'sms_enabled': 'on',
            'sms_api_key': '',
            'sms_sender_name': 'HFDN LAB',
            'email_provider': 'smtp',
            'whatsapp_provider': 'whatsapp_cloud',
            'email_smtp_port': '587',
        })
        row = MessagingGateway.objects.get(centre__isnull=True, channel='SMS')
        self.assertEqual(decrypt_secret(row.api_key_cipher), 'first-key')
        self.assertEqual(row.sender_name, 'HFDN LAB')

    def test_centre_credentials_become_the_organisation_account_when_that_account_is_empty(self):
        from communications.delivery import open_gateway
        response = self.client.post('/platform/messaging/', {
            'action': 'save',
            'centre': str(self.centre.pk),
            'sms_provider': 'multitexter',
            'sms_auth_mode': 'api_key',
            'sms_enabled': 'on',
            'sms_use_organisation': 'on',
            'sms_username': 'ops@hfdn.test',
            'sms_api_key': 'centre-wallet-key',
            'sms_sender_name': 'DIGIMG',
            'email_provider': 'smtp',
            'whatsapp_provider': 'whatsapp_cloud',
            'email_smtp_port': '587',
        })
        self.assertEqual(response.status_code, 302)
        organisation = MessagingGateway.objects.get(centre__isnull=True, channel='SMS')
        centre_row = MessagingGateway.objects.get(centre=self.centre, channel='SMS')
        self.assertTrue(organisation.is_enabled)
        self.assertEqual(decrypt_secret(organisation.api_key_cipher), 'centre-wallet-key')
        resolved = open_gateway(centre_row)
        self.assertEqual(resolved.api_key, 'centre-wallet-key')
        self.assertEqual(resolved.sender_name, 'DIGIMG')

    def test_http_endpoint_is_rejected(self):
        response = self.client.post('/platform/messaging/', {
            'action': 'save',
            'sms_provider': 'http',
            'sms_enabled': 'on',
            'sms_send_endpoint': 'http://example.test/sms',
            'sms_sender_name': 'HFDN',
            'email_provider': 'smtp',
            'whatsapp_provider': 'whatsapp_cloud',
            'email_smtp_port': '587',
        }, follow=True)
        self.assertContains(response, 'must start with https://')
        self.assertFalse(MessagingGateway.objects.filter(channel='SMS').exists())
